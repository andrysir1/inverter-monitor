# FILE: app/tests/collector_database_load_test.py
# VERSION: 1.0.1
# PURPOSE: PostgreSQL collector load test

import argparse
import asyncio
import importlib
import math
import random
import re
import time
import uuid

from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from app.database import database
from app.core.transactions import transactions

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollResult,
)

from app.collector.storage import CollectorStorage


VERSION = "1.0.1"


class IsolatedTransactions:
    """Route benchmark SQL exclusively to uniquely named test tables."""

    def __init__(self, prefix):
        self.prefix = prefix
        self.schema = None
        self.names = {
            name: prefix + suffix
            for name, suffix in {
                "users": "_users",
                "registered_devices": "_devices",
                "collector_measurements": "_measurements",
                "collector_measurements_time_idx": "_time_idx",
            }.items()
        }

    def qualified(self, name):
        schema = self.schema.replace('"', '""')
        return f'"{schema}"."{self.names[name]}"'

    def rewrite(self, sql):
        if self.schema is None:
            raise RuntimeError("Test schema not configured")
        def replace(match):
            name = match.group(0)
            if name == "collector_measurements_time_idx":
                return f'"{self.names[name]}"'
            return self.qualified(name)
        return re.sub(
            r"\b(?:collector_measurements_time_idx|collector_measurements|registered_devices|users)\b",
            replace, sql,
        )

    @asynccontextmanager
    async def transaction(self):
        async with transactions.transaction():
            await transactions.execute("SET LOCAL search_path TO pg_catalog")
            yield

    async def execute(self, sql, *args, **kwargs):
        return await transactions.execute(self.rewrite(sql), *args, **kwargs)

    async def executemany(self, sql, *args, **kwargs):
        return await transactions.executemany(self.rewrite(sql), *args, **kwargs)

    async def fetchrow(self, sql, *args, **kwargs):
        return await transactions.fetchrow(self.rewrite(sql), *args, **kwargs)

    async def fetchval(self, sql, *args, **kwargs):
        return await transactions.fetchval(self.rewrite(sql), *args, **kwargs)

    async def fetch(self, sql, *args, **kwargs):
        return await transactions.fetch(self.rewrite(sql), *args, **kwargs)


def percentile(values, percent):

    if not values:
        return 0.0

    ordered = sorted(values)

    index = max(
        0,
        math.ceil(len(ordered) * percent / 100) - 1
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
        "battery_charge_power": 0,
        "battery_discharge_power": max(
            0, load - solar
        ),
        "solar_voltage": 80.0,
        "solar_current": 2.0,
        "solar_power": solar,
        "dc_temperature": 35.0,
        "inverter_temperature": 40.0,
    }


class DatabaseLoadTest:

    def __init__(self, args):

        self.args = args

        self.schema = (
            "collector_bench_"
            + uuid.uuid4().hex
        )

        self.storage = CollectorStorage(
            policy=PollPolicy(),
            max_confirmation_gap=32.0,
        )

        self.isolated = IsolatedTransactions(
            self.schema
        )

        self.queue = asyncio.Queue(
            maxsize=args.workers * 10
        )

        self.counters = Counter()
        self.errors = Counter()

        self.latencies = []
        self.queue_delays = []

        self.random = random.Random(42)

        self.keys = [
            DeviceKey(
                user_id=f"test_user_{i}",
                device_id=f"test_device_{i}",
            )
            for i in range(args.devices)
        ]

        self.revisions = [
            0 for _ in self.keys
        ]

        self.started_at = None
        self.base_timestamp = None
        self.max_queue = 0
        self.tables_created = False

    async def setup(self):

        await database.connect()

        self.isolated.schema = await transactions.fetchval(
            "SELECT current_schema()"
        )
        if not self.isolated.schema:
            raise RuntimeError("No writable schema selected")
        if not await transactions.fetchval(
            "SELECT has_schema_privilege(current_user, $1, 'CREATE')",
            self.isolated.schema,
        ):
            raise RuntimeError("No CREATE privilege in existing schema")
        for name in self.isolated.names:
            if await transactions.fetchval(
                "SELECT to_regclass($1) IS NOT NULL",
                self.isolated.qualified(name),
            ):
                raise RuntimeError("Test relation name collision")

        async with self.isolated.transaction():

            await self.isolated.execute(
                """
                CREATE TABLE users (
                    id TEXT PRIMARY KEY,
                    is_active BOOLEAN NOT NULL
                )
                """
            )

            await self.isolated.execute(
                """
                CREATE TABLE registered_devices (
                    user_id TEXT NOT NULL
                        REFERENCES users(id),
                    device_id TEXT NOT NULL,
                    enabled BOOLEAN NOT NULL,
                    PRIMARY KEY (
                        user_id,
                        device_id
                    )
                )
                """
            )

            await self.isolated.executemany(
                """
                INSERT INTO users (
                    id,
                    is_active
                )
                VALUES ($1, TRUE)
                """,
                [
                    (key.user_id,)
                    for key in self.keys
                ],
            )

            await self.isolated.executemany(
                """
                INSERT INTO registered_devices (
                    user_id,
                    device_id,
                    enabled
                )
                VALUES ($1, $2, TRUE)
                """,
                [
                    (
                        key.user_id,
                        key.device_id,
                    )
                    for key in self.keys
                ],
            )

        self.tables_created = True
        await self.storage.initialize()

        async with self.isolated.transaction():
            for name in ("users", "registered_devices", "collector_measurements"):
                if not await transactions.fetchval(
                    "SELECT to_regclass($1) IS NOT NULL",
                    self.isolated.qualified(name),
                ):
                    raise RuntimeError("Test table isolation failed")

    async def seed(self):

        print("INITIAL DATA: STARTED", flush=True)

        timestamp = (
            datetime.now(timezone.utc)
            - timedelta(seconds=30)
        )

        for index, key in enumerate(self.keys):

            result = PollResult(
                key=key,
                success=True,
                measured_at=timestamp,
                values=make_values(index, 0),
                response_ms=2000.0,
            )

            status = await self.storage.save_result(
                result
            )

            if status != "saved":

                raise RuntimeError(
                    "Initial measurement failed"
                )

        print(
            f"INITIAL DATA: {len(self.keys)}",
            flush=True,
        )

    async def worker(self):

        while True:

            job = await self.queue.get()

            try:

                if job is None:
                    return

                index, scheduled, result = job

                started = time.monotonic()

                self.queue_delays.append(
                    (started - scheduled) * 1000
                )

                try:

                    status = (
                        await self.storage.save_result(
                            result
                        )
                    )

                    self.counters["completed"] += 1

                    self.counters[status] += 1

                    self.latencies.append(
                        (
                            time.monotonic() - started
                        ) * 1000
                    )

                except Exception as error:

                    self.counters["failed"] += 1

                    self.errors[
                        type(error).__name__
                    ] += 1

            finally:

                self.queue.task_done()

    async def produce(self):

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

        while time.monotonic() < deadline:

            now = time.monotonic()

            for index, due in enumerate(next_due):

                if due > now:
                    continue

                next_due[index] += intervals[index]

                self.counters["scheduled"] += 1

                if self.queue.full():

                    self.counters["dropped"] += 1

                    continue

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

                result = PollResult(
                    key=self.keys[index],
                    success=True,
                    measured_at=timestamp,
                    values=make_values(
                        index,
                        self.revisions[index],
                    ),
                    response_ms=2000.0,
                )

                self.queue.put_nowait(
                    (index, due, result)
                )

                self.counters["queued"] += 1

                self.max_queue = max(
                    self.max_queue,
                    self.queue.qsize(),
                )

            await asyncio.sleep(0.02)

    async def reporter(self):

        while True:

            await asyncio.sleep(10)

            elapsed = (
                time.monotonic()
                - self.started_at
            )

            completed = self.counters["completed"]

            print(
                f"TIME: {elapsed:.1f}s"
                f" | DONE: {completed}"
                f" | RATE: "
                f"{completed / elapsed:.2f}/s"
                f" | QUEUE: {self.queue.qsize()}"
                f" | ERRORS: "
                f"{self.counters['failed']}"
                f" | DROPPED: "
                f"{self.counters['dropped']}",
                flush=True,
            )

    async def database_summary(self):

        async with self.isolated.transaction():

            row = await self.isolated.fetchrow(
                """
                SELECT
                    COUNT(*) AS records,
                    COALESCE(
                        SUM(confirmation_count),
                        0
                    ) AS confirmations,
                    COUNT(*) FILTER (
                        WHERE record_type = 'initial'
                    ) AS initial_records,
                    COUNT(*) FILTER (
                        WHERE record_type = 'changed'
                    ) AS changed_records,
                    COUNT(*) FILTER (
                        WHERE record_type = 'heartbeat'
                    ) AS heartbeat_records,
                    COUNT(*) FILTER (
                        WHERE record_type = 'recovered'
                    ) AS recovered_records
                FROM collector_measurements
                """
            )

            size = await self.isolated.fetchval(
                """
                SELECT pg_total_relation_size($1::regclass)
                """,
                self.isolated.qualified("collector_measurements"),
            )

        return dict(row), size

    async def run(self):

        storage_module = importlib.import_module(
            "app.collector.storage"
        )

        original_transactions = (
            storage_module.transactions
        )

        workers = []
        reporter = None

        print("=" * 48)
        print("COLLECTOR DATABASE LOAD TEST")
        print(f"VERSION: {VERSION}")
        print(f"DEVICES: {self.args.devices}")
        print(f"WORKERS: {self.args.workers}")
        print(f"CHANGE: {self.args.change}%")
        print(f"ACTIVE: {self.args.active}%")
        print(f"DURATION: {self.args.duration}s")
        print(f"TEST PREFIX: {self.schema}")
        print("=" * 48, flush=True)

        try:

            storage_module.transactions = (
                self.isolated
            )

            await self.setup()

            await self.seed()

            self.started_at = time.monotonic()

            self.base_timestamp = datetime.now(
                timezone.utc
            )

            workers = [
                asyncio.create_task(
                    self.worker()
                )
                for _ in range(self.args.workers)
            ]

            reporter = asyncio.create_task(
                self.reporter()
            )

            await self.produce()

            completed_at_deadline = (
                self.counters["completed"]
            )

            pending_at_deadline = (
                self.counters["queued"]
                - self.counters["completed"]
                - self.counters["failed"]
            )

            await asyncio.wait_for(
                self.queue.join(),
                timeout=60,
            )

            elapsed = (
                time.monotonic()
                - self.started_at
            )

            for _ in workers:

                await self.queue.put(None)

            await asyncio.gather(*workers)

            reporter.cancel()

            await asyncio.gather(
                reporter,
                return_exceptions=True,
            )

            summary, size = (
                await self.database_summary()
            )

            active_count = round(
                self.args.devices
                * self.args.active / 100
            )

            inactive_count = (
                self.args.devices
                - active_count
            )

            expected_rate = (
                active_count / 10
                + inactive_count / 30
            )

            completed = self.counters["completed"]

            expected_confirmations = (
                self.args.devices + completed
            )

            actual_confirmations = (
                summary["confirmations"]
            )

            integrity_ok = (
                expected_confirmations
                == actual_confirmations
            )

            print()
            print("=" * 48)
            print("DATABASE LOAD SUMMARY")
            print("=" * 48)

            print(f"DEVICES: {self.args.devices}")
            print(f"WORKERS: {self.args.workers}")
            print(f"CHANGE: {self.args.change}%")

            print(
                f"EXPECTED RATE: "
                f"{expected_rate:.3f}/s"
            )

            print(
                f"DEADLINE RATE: "
                f"{completed_at_deadline / self.args.duration:.3f}/s"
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
                f"INSERTS: "
                f"{self.counters['saved']}"
            )

            print(
                f"CONFIRMATIONS: "
                f"{self.counters['unchanged']}"
            )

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
                f"{pending_at_deadline}"
            )

            print(
                f"MAX QUEUE: {self.max_queue}"
            )

            print(
                f"DB P50 MS: "
                f"{percentile(self.latencies, 50)}"
            )

            print(
                f"DB P95 MS: "
                f"{percentile(self.latencies, 95)}"
            )

            print(
                f"DB P99 MS: "
                f"{percentile(self.latencies, 99)}"
            )

            print(
                f"QUEUE P95 MS: "
                f"{percentile(self.queue_delays, 95)}"
            )

            print(
                f"DB ROWS: {summary['records']}"
            )

            print(
                f"DB SIZE MIB: "
                f"{size / 1048576:.3f}"
            )

            print(
                f"RECOVERED ROWS: "
                f"{summary['recovered_records']}"
            )

            print(
                f"DATA INTEGRITY: "
                f"{'OK' if integrity_ok else 'FAIL'}"
            )

            print(
                f"ERROR TYPES: {dict(self.errors)}"
            )

            print("=" * 48, flush=True)

            if (
                not integrity_ok
                or self.counters["failed"]
                or self.counters["dropped"]
            ):

                raise RuntimeError(
                    "Database load test failed"
                )

        finally:

            if reporter is not None:

                reporter.cancel()

                await asyncio.gather(
                    reporter,
                    return_exceptions=True,
                )

            for worker in workers:

                if not worker.done():
                    worker.cancel()

            if workers:

                await asyncio.gather(
                    *workers,
                    return_exceptions=True,
                )

            storage_module.transactions = (
                original_transactions
            )

            try:

                if self.tables_created:
                    async with transactions.transaction():
                        for name in (
                            "collector_measurements", "registered_devices", "users"
                        ):
                            await transactions.execute(
                                "DROP TABLE IF EXISTS "
                                + self.isolated.qualified(name)
                            )
                    print("TEST TABLES REMOVED: YES")
                else:
                    print("TEST TABLES CREATED: NO")

            finally:

                await database.close()

                print("DATABASE CLOSED: YES")

                print(
                    "LEGACY TABLES TARGETED BY BENCHMARK: NO",
                    flush=True,
                )


def parse_args():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--devices",
        type=int,
        default=100,
    )

    parser.add_argument(
        "--workers",
        type=int,
        default=4,
    )

    parser.add_argument(
        "--duration",
        type=int,
        default=90,
    )

    parser.add_argument(
        "--active",
        type=int,
        default=20,
    )

    parser.add_argument(
        "--change",
        type=int,
        default=50,
    )

    args = parser.parse_args()

    if not 1 <= args.devices <= 1000:
        parser.error("Devices must be 1-1000")

    if not 1 <= args.workers <= 32:
        parser.error("Workers must be 1-32")

    if not 30 <= args.duration <= 300:
        parser.error("Duration must be 30-300")

    if not 0 <= args.active <= 100:
        parser.error("Active must be 0-100")

    if not 0 <= args.change <= 100:
        parser.error("Change must be 0-100")

    return args


if __name__ == "__main__":

    asyncio.run(
        DatabaseLoadTest(
            parse_args()
        ).run()
    )
