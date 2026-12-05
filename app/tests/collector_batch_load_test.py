
# FILE: app/tests/collector_batch_load_test.py
# VERSION: 1.0.0

import argparse
import asyncio
import importlib
import math
import random
import time

from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.database import database

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollResult
)

from app.collector.batch_storage import (
    CollectorBatchStorage
)


VERSION = "1.0.0"


class TestTransactions:

    def __init__(self, connection):

        self.connection = connection

    @asynccontextmanager
    async def transaction(self):

        async with self.connection.transaction():

            await self.connection.execute(
                "SET LOCAL search_path TO pg_temp, pg_catalog"
            )

            yield

    async def execute(self, query, *args):

        return await self.connection.execute(
            query, *args
        )

    async def fetch(self, query, *args):

        return await self.connection.fetch(
            query, *args
        )

    async def fetchrow(self, query, *args):

        return await self.connection.fetchrow(
            query, *args
        )

    async def fetchval(self, query, *args):

        return await self.connection.fetchval(
            query, *args
        )


def percentile(values, percent):

    if not values:

        return 0.0

    ordered = sorted(values)

    index = max(
        0,
        math.ceil(
            len(ordered) * percent / 100
        ) - 1
    )

    return round(ordered[index], 3)


def make_values(index, revision):

    load = 200 + index % 300 + revision % 100

    solar = 100 + revision % 200

    return {
        "operating_mode": "Off-Grid Mode",
        "grid_voltage": 230.0,
        "grid_frequency": 50.0,
        "grid_power": 0,
        "output_voltage": 230.0,
        "output_frequency": 50.0,
        "load_power": load,
        "load_percent": 10,
        "battery_voltage": 25.8,
        "battery_current": -8.0,
        "battery_power": solar - load,
        "battery_charge_power": max(
            0, solar - load
        ),
        "battery_discharge_power": max(
            0, load - solar
        ),
        "solar_voltage": 80.0,
        "solar_current": 2.0,
        "solar_power": solar,
        "dc_temperature": 35.0,
        "inverter_temperature": 40.0
    }


class BatchLoadTest:

    def __init__(self, args, connection):

        self.args = args

        self.connection = connection

        self.transactions = TestTransactions(
            connection
        )

        self.storage = CollectorBatchStorage(
            policy=PollPolicy(),
            max_confirmation_gap=32.0,
            max_batch_size=args.batch
        )

        self.keys = [
            DeviceKey(
                user_id=f"batch_user_{i}",
                device_id=f"batch_device_{i}"
            )
            for i in range(args.devices)
        ]

        self.revisions = [
            0 for _ in self.keys
        ]

        self.expected = {}

        self.expected_counts = Counter()

        self.counters = Counter()

        self.errors = Counter()

        self.random = random.Random(42)

        self.queue = asyncio.Queue(
            maxsize=args.devices * 2
        )

        self.batch_latencies = []

        self.queue_latencies = []

        self.batch_sizes = []

        self.max_queue = 0

        self.started_at = None

        self.base_timestamp = None

        self.producer_done = False

        self.pending_at_deadline = 0

        self.completed_at_deadline = 0

        self.tables = [
            "collector_measurements",
            "registered_devices",
            "users"
        ]

    async def setup(self):

        conn = self.connection

        await conn.execute(
            """
            CREATE TEMP TABLE users (
                id TEXT PRIMARY KEY,
                is_active BOOLEAN NOT NULL
            )
            """
        )

        await conn.execute(
            """
            CREATE TEMP TABLE registered_devices (
                user_id TEXT NOT NULL
                    REFERENCES pg_temp.users(id),
                device_id TEXT NOT NULL,
                enabled BOOLEAN NOT NULL,
                PRIMARY KEY (user_id, device_id)
            )
            """
        )

        await conn.execute(
            """
            CREATE TEMP TABLE collector_measurements (
                id BIGSERIAL PRIMARY KEY,
                user_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                measured_at TIMESTAMPTZ NOT NULL,
                last_confirmed_at TIMESTAMPTZ NOT NULL,
                values_json JSONB NOT NULL,
                response_ms DOUBLE PRECISION,
                record_type TEXT NOT NULL,
                confirmation_count INTEGER
                    NOT NULL DEFAULT 1,
                gap_before BOOLEAN
                    NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ
                    NOT NULL DEFAULT NOW(),

                UNIQUE (
                    user_id,
                    device_id,
                    measured_at
                ),

                CHECK (
                    last_confirmed_at >= measured_at
                ),

                CHECK (
                    confirmation_count >= 1
                ),

                CHECK (
                    record_type IN (
                        'initial',
                        'changed',
                        'heartbeat',
                        'recovered',
                        'sample'
                    )
                )
            )
            """
        )

        await conn.execute(
            """
            CREATE INDEX
                batch_measurements_time_idx
            ON pg_temp.collector_measurements (
                user_id,
                device_id,
                measured_at DESC
            )
            """
        )

        for table in self.tables:

            valid = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_class
                    WHERE relname = $1
                        AND relnamespace =
                            pg_my_temp_schema()
                        AND relpersistence = 't'
                )
                """,
                table
            )

            if not valid:

                raise RuntimeError(
                    "Temporary table isolation failed"
                )

        await conn.executemany(
            """
            INSERT INTO pg_temp.users (
                id,
                is_active
            )
            VALUES ($1, TRUE)
            """,
            [
                (key.user_id,)
                for key in self.keys
            ]
        )

        await conn.executemany(
            """
            INSERT INTO pg_temp.registered_devices (
                user_id,
                device_id,
                enabled
            )
            VALUES ($1, $2, TRUE)
            """,
            [
                (
                    key.user_id,
                    key.device_id
                )
                for key in self.keys
            ]
        )

        # Tables already created and verified.
        # Do not initialize production tables.

        self.storage._initialized = True

        print("TEMP TABLE ISOLATION: OK")

    def make_result(
        self,
        index,
        timestamp
    ):

        return PollResult(
            key=self.keys[index],
            success=True,
            measured_at=timestamp,
            values=make_values(
                index,
                self.revisions[index]
            ),
            response_ms=2000.0
        )

    def remember(self, result):

        key = (
            result.key.user_id,
            result.key.device_id
        )

        self.expected[key] = (
            result.measured_at,
            result.values
        )

        self.expected_counts[key] += 1

    async def seed(self):

        timestamp = (
            datetime.now(timezone.utc)
            - timedelta(seconds=10)
        )

        results = [
            self.make_result(i, timestamp)
            for i in range(self.args.devices)
        ]

        for start in range(
            0,
            len(results),
            self.args.batch
        ):

            batch = results[
                start:start + self.args.batch
            ]

            response = await self.storage.save_batch(
                batch
            )

            if response["saved"] != len(batch):

                raise RuntimeError(
                    "Initial batch failed"
                )

            for result in batch:

                self.remember(result)

        print(
            f"INITIAL DATA: {len(results)}",
            flush=True
        )

    async def producer(self):

        active_count = round(
            self.args.devices
            * self.args.active / 100
        )

        intervals = [
            10.0 if i < active_count else 30.0
            for i in range(self.args.devices)
        ]

        next_due = [
            self.started_at
            + self.random.uniform(0, interval)
            for interval in intervals
        ]

        deadline = (
            self.started_at
            + self.args.duration
        )

        try:

            while time.monotonic() < deadline:

                now = time.monotonic()

                for index, due in enumerate(next_due):

                    if due > now or due >= deadline:

                        continue

                    next_due[index] += intervals[index]

                    self.counters["scheduled"] += 1

                    if (
                        self.random.random() * 100
                        < self.args.change
                    ):

                        self.revisions[index] += 1

                    timestamp = (
                        self.base_timestamp
                        + timedelta(
                            seconds=(
                                due - self.started_at
                            )
                        )
                    )

                    result = self.make_result(
                        index,
                        timestamp
                    )

                    self.remember(result)

                    try:

                        self.queue.put_nowait(
                            (due, result)
                        )

                    except asyncio.QueueFull:

                        self.counters["dropped"] += 1

                    self.max_queue = max(
                        self.max_queue,
                        self.queue.qsize()
                    )

                await asyncio.sleep(0.01)

        finally:

            self.completed_at_deadline = (
                self.counters["completed"]
            )

            self.pending_at_deadline = (
                self.counters["scheduled"]
                - self.counters["completed"]
                - self.counters["failed"]
                - self.counters["dropped"]
            )

            self.producer_done = True

    async def write_batch(self, jobs):

        started = time.monotonic()

        self.batch_sizes.append(len(jobs))

        for due, result in jobs:

            self.queue_latencies.append(
                (started - due) * 1000
            )

        try:

            response = await self.storage.save_batch(
                [
                    result
                    for due, result in jobs
                ]
            )

            if response["total"] != len(jobs):

                raise RuntimeError(
                    "Invalid batch response"
                )

            self.counters["completed"] += len(jobs)

            self.counters["batches"] += 1

            self.counters["saved"] += (
                response["saved"]
            )

            self.counters["unchanged"] += (
                response["unchanged"]
            )

            self.counters["inserted_rows"] += (
                response["inserted_rows"]
            )

            self.counters["updated_rows"] += (
                response["updated_rows"]
            )

        except Exception as error:

            self.counters["failed"] += len(jobs)

            self.errors[
                type(error).__name__
            ] += 1

        finally:

            self.batch_latencies.append(
                (
                    time.monotonic() - started
                ) * 1000
            )

            for job in jobs:

                self.queue.task_done()

    async def consumer(self):

        while True:

            if (
                self.producer_done
                and self.queue.empty()
            ):

                return

            try:

                first = await asyncio.wait_for(
                    self.queue.get(),
                    timeout=0.1
                )

            except asyncio.TimeoutError:

                continue

            jobs = [first]

            deadline = (
                time.monotonic()
                + self.args.flush
            )

            while len(jobs) < self.args.batch:

                if (
                    self.producer_done
                    and self.queue.empty()
                ):

                    break

                remaining = (
                    deadline - time.monotonic()
                )

                if remaining <= 0:

                    break

                try:

                    job = await asyncio.wait_for(
                        self.queue.get(),
                        timeout=remaining
                    )

                    jobs.append(job)

                except asyncio.TimeoutError:

                    break

            await self.write_batch(jobs)

    async def reporter(self):

        while not self.producer_done:

            await asyncio.sleep(10)

            elapsed = (
                time.monotonic()
                - self.started_at
            )

            completed = self.counters[
                "completed"
            ]

            print(
                f"TIME: {elapsed:.1f}s | "
                f"DONE: {completed} | "
                f"RATE: {completed / elapsed:.2f}/s | "
                f"QUEUE: {self.queue.qsize()} | "
                f"FAILED: {self.counters['failed']} | "
                f"DROPPED: {self.counters['dropped']}",
                flush=True
            )

    async def verify(self):

        rows = await self.connection.fetch(
            """
            SELECT DISTINCT ON (
                user_id,
                device_id
            )
                user_id,
                device_id,
                last_confirmed_at,
                values_json

            FROM pg_temp.collector_measurements

            ORDER BY
                user_id,
                device_id,
                measured_at DESC
            """
        )

        errors = 0

        seen = set()

        for row in rows:

            key = (
                row["user_id"],
                row["device_id"]
            )

            seen.add(key)

            expected = self.expected.get(key)

            if expected is None:

                errors += 1

                continue

            timestamp, values = expected

            actual = self.storage._decode_values(
                row["values_json"]
            )

            if (
                row["last_confirmed_at"] != timestamp
                or actual != values
            ):

                errors += 1

        errors += len(
            set(self.expected) - seen
        )

        counts = await self.connection.fetch(
            """
            SELECT
                user_id,
                device_id,
                SUM(confirmation_count)
                    AS confirmations

            FROM pg_temp.collector_measurements

            GROUP BY
                user_id,
                device_id
            """
        )

        for row in counts:

            key = (
                row["user_id"],
                row["device_id"]
            )

            if (
                row["confirmations"]
                != self.expected_counts[key]
            ):

                errors += 1

        invalid = await self.connection.fetchval(
            """
            SELECT COUNT(*)
            FROM (
                SELECT
                    measured_at,
                    LAG(last_confirmed_at) OVER (
                        PARTITION BY
                            user_id,
                            device_id
                        ORDER BY measured_at
                    ) AS previous_end

                FROM pg_temp.collector_measurements
            ) AS history

            WHERE previous_end >= measured_at
            """
        )

        errors += invalid

        row_count = await self.connection.fetchval(
            """
            SELECT COUNT(*)
            FROM pg_temp.collector_measurements
            """
        )

        return {
            "devices_verified": len(seen),
            "integrity_errors": errors,
            "rows": row_count
        }

    async def cleanup(self):

        for table in self.tables:

            await self.connection.execute(
                f'DROP TABLE IF EXISTS pg_temp."{table}"'
            )

        print("TEST TABLES REMOVED: YES")

    async def run(self):

        await self.setup()

        await self.seed()

        self.started_at = time.monotonic()

        self.base_timestamp = datetime.now(
            timezone.utc
        )

        reporter = asyncio.create_task(
            self.reporter()
        )

        try:

            await asyncio.gather(
                self.producer(),
                self.consumer()
            )

        finally:

            reporter.cancel()

            await asyncio.gather(
                reporter,
                return_exceptions=True
            )

        elapsed = (
            time.monotonic()
            - self.started_at
        )

        integrity = await self.verify()

        expected_rate = (
            self.args.devices
            * self.args.active / 100 / 10
            +
            self.args.devices
            * (100 - self.args.active) / 100 / 30
        )

        completed = self.counters["completed"]

        passed = (
            self.counters["failed"] == 0
            and self.counters["dropped"] == 0
            and completed == self.counters["scheduled"]
            and integrity["integrity_errors"] == 0
            and integrity["devices_verified"]
                == self.args.devices
            and self.pending_at_deadline
                <= self.args.batch
            and self.max_queue
                <= self.args.batch * 2
            and self.completed_at_deadline
                / self.args.duration
                >= expected_rate * 0.98
        )

        print()
        print("=" * 48)
        print("BATCH LOAD SUMMARY")
        print("=" * 48)

        print(f"DEVICES: {self.args.devices}")
        print(f"BATCH SIZE: {self.args.batch}")
        print(f"FLUSH SECONDS: {self.args.flush}")
        print(f"EXPECTED RATE: {expected_rate:.3f}/s")

        print(
            f"DEADLINE RATE: "
            f"{self.completed_at_deadline / self.args.duration:.3f}/s"
        )

        print(
            f"TOTAL RATE: "
            f"{completed / elapsed:.3f}/s"
        )

        print(
            f"SCHEDULED: "
            f"{self.counters['scheduled']}"
        )

        print(f"COMPLETED: {completed}")

        print(
            f"FAILED: "
            f"{self.counters['failed']}"
        )

        print(
            f"DROPPED: "
            f"{self.counters['dropped']}"
        )

        print(
            f"PENDING AT DEADLINE: "
            f"{self.pending_at_deadline}"
        )

        print(f"MAX QUEUE: {self.max_queue}")

        print(
            f"BATCHES: "
            f"{self.counters['batches']}"
        )

        average_size = (
            sum(self.batch_sizes)
            / max(1, len(self.batch_sizes))
        )

        print(
            f"AVERAGE BATCH: "
            f"{average_size:.2f}"
        )

        print(
            f"BATCH P95 MS: "
            f"{percentile(self.batch_latencies, 95)}"
        )

        print(
            f"BATCH P99 MS: "
            f"{percentile(self.batch_latencies, 99)}"
        )

        print(
            f"QUEUE P95 MS: "
            f"{percentile(self.queue_latencies, 95)}"
        )

        print(
            f"DB ROWS: "
            f"{integrity['rows']}"
        )

        print(
            f"VERIFIED DEVICES: "
            f"{integrity['devices_verified']}"
        )

        print(
            f"INTEGRITY ERRORS: "
            f"{integrity['integrity_errors']}"
        )

        print(f"ERROR TYPES: {dict(self.errors)}")

        print(
            "RESULT: "
            + ("PASS" if passed else "FAIL")
        )

        print("=" * 48)

        return passed


def parse_args():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--devices",
        type=int,
        default=1000
    )

    parser.add_argument(
        "--batch",
        type=int,
        default=25
    )

    parser.add_argument(
        "--duration",
        type=int,
        default=90
    )

    parser.add_argument(
        "--active",
        type=int,
        default=100
    )

    parser.add_argument(
        "--change",
        type=int,
        default=50
    )

    parser.add_argument(
        "--flush",
        type=float,
        default=1.0
    )

    args = parser.parse_args()

    if not 1 <= args.devices <= 1000:

        parser.error(
            "Devices must be 1-1000"
        )

    if not 1 <= args.batch <= 100:

        parser.error(
            "Batch must be 1-100"
        )

    if not 10 <= args.duration <= 600:

        parser.error(
            "Duration must be 10-600"
        )

    if not 0 <= args.active <= 100:

        parser.error(
            "Active must be 0-100"
        )

    if not 0 <= args.change <= 100:

        parser.error(
            "Change must be 0-100"
        )

    if not 0.1 <= args.flush <= 1.0:

        parser.error(
            "Flush must be 0.1-1.0"
        )

    return args


async def main():

    args = parse_args()

    print("COLLECTOR BATCH LOAD TEST")
    print(f"VERSION: {VERSION}")
    print(f"DEVICES: {args.devices}")
    print(f"BATCH: {args.batch}")
    print(f"DURATION: {args.duration}")
    print(f"ACTIVE: {args.active}%")
    print(f"CHANGE: {args.change}%")

    batch_module = importlib.import_module(
        "app.collector.batch_storage"
    )

    storage_module = importlib.import_module(
        "app.collector.storage"
    )

    passed = False

    try:

        await database.connect()

        async with database.pool.acquire() as conn:

            test = BatchLoadTest(
                args,
                conn
            )

            try:

                with patch.object(
                    batch_module,
                    "transactions",
                    test.transactions
                ), patch.object(
                    storage_module,
                    "transactions",
                    test.transactions
                ):

                    passed = await test.run()

            finally:

                await test.cleanup()

    finally:

        await database.close()

        print("DATABASE CLOSED: YES")

        print(
            "LEGACY TABLES TARGETED BY BENCHMARK: NO"
        )

    if not passed:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
