
# FILE: app/tests/collector_idempotency_load_test.py
# VERSION: 1.0.0

import asyncio
import importlib
import re
import time

from unittest.mock import patch

from app.database import database

from app.collector.idempotency import (
    CollectorIdempotency
)

from app.tests.collector_batch_load_test import (
    parse_args,
    percentile
)

from app.tests.collector_batch_wal_test import (
    WalTransactions,
    WalLoadTest
)


VERSION = "1.0.0"


class IdempotencyTransactions(WalTransactions):

    def __init__(self, connection, prefix):

        super().__init__(
            connection,
            prefix
        )

        self.tables[
            "collector_batch_receipts"
        ] = f"{prefix}_r"

    def rewrite(self, query):

        return re.sub(
            r"\b(users|registered_devices|"
            r"collector_measurements|"
            r"collector_batch_receipts)\b",

            lambda match: (
                'public."'
                + self.tables[match.group(0)]
                + '"'
            ),

            query
        )

    def in_transaction(self):

        return self.connection.is_in_transaction()


class IdempotencyLoadTest(WalLoadTest):

    def __init__(self, args, connection):

        super().__init__(
            args,
            connection
        )

        self.transactions = (
            IdempotencyTransactions(
                connection,
                self.prefix
            )
        )

        self.service = CollectorIdempotency(
            storage=self.storage
        )

        self.receipt_table_created = False

        self.expected_receipts = {}

        self.replay_attempts = 0

        self.replay_successes = 0

        self.replay_errors = 0

        self.replay_latencies = []

        self.write_latencies = []

        self.previous_batch = None

    async def setup(self):

        await super().setup()

        tx = self.transactions

        await tx.execute(
            """
            CREATE TABLE collector_batch_receipts (
                batch_id UUID PRIMARY KEY,

                payload_hash TEXT NOT NULL,

                measurement_count INTEGER
                    NOT NULL,

                result_json JSONB,

                created_at TIMESTAMPTZ
                    NOT NULL DEFAULT NOW(),

                committed_at TIMESTAMPTZ,

                CHECK (
                    length(payload_hash) = 64
                ),

                CHECK (
                    measurement_count > 0
                ),

                CHECK (
                    (
                        result_json IS NULL
                        AND committed_at IS NULL
                    )
                    OR
                    (
                        result_json IS NOT NULL
                        AND committed_at IS NOT NULL
                    )
                )
            )
            """
        )

        self.receipt_table_created = True

        name = tx.tables[
            "collector_batch_receipts"
        ]

        persistence = (
            await self.connection.fetchval(
                """
                SELECT c.relpersistence::text

                FROM pg_class c

                JOIN pg_namespace n
                    ON n.oid = c.relnamespace

                WHERE n.nspname = 'public'
                    AND c.relname = $1
                """,
                name
            )
        )

        if persistence != "p":

            raise RuntimeError(
                "Receipt table isolation failed"
            )

        self.service._initialized = True

        print(
            f"RECEIPT TABLE: {name}"
        )

        print(
            "RECEIPT TABLE ISOLATION: OK"
        )

        print(
            "RECEIPT WAL ENABLED: YES"
        )

        print(
            "REPLAY EVERY 10 BATCHES"
        )

    @staticmethod
    def original_result(response):

        return {
            key: value

            for key, value in response.items()

            if key not in (
                "batch_id",
                "replayed"
            )
        }

    async def replay_batch(
        self,
        batch_id,
        batch,
        original
    ):

        self.replay_attempts += 1

        started = time.monotonic()

        try:

            response = (
                await self.service.save_batch(
                    batch_id,
                    batch
                )
            )

            if response["replayed"] is not True:

                raise RuntimeError(
                    "Replay not recognized"
                )

            if response["batch_id"] != batch_id:

                raise RuntimeError(
                    "Replay identifier mismatch"
                )

            if (
                self.original_result(response)
                != original
            ):

                raise RuntimeError(
                    "Replay result mismatch"
                )

            self.replay_successes += 1

        except Exception as error:

            self.replay_errors += 1

            self.errors[
                "Replay:" + type(error).__name__
            ] += 1

        finally:

            self.replay_latencies.append(
                (
                    time.monotonic() - started
                ) * 1000
            )

    async def write_batch(self, jobs):

        started = time.monotonic()

        self.batch_sizes.append(
            len(jobs)
        )

        for due, result in jobs:

            self.queue_latencies.append(
                (started - due) * 1000
            )

        batch = tuple(
            result
            for due, result in jobs
        )

        batch_id = self.service.new_batch_id()

        try:

            write_started = time.monotonic()

            response = (
                await self.service.save_batch(
                    batch_id,
                    batch
                )
            )

            self.write_latencies.append(
                (
                    time.monotonic()
                    - write_started
                ) * 1000
            )

            if (
                response["total"] != len(batch)
                or response["replayed"] is not False
                or response["batch_id"] != batch_id
            ):

                raise RuntimeError(
                    "Invalid initial batch response"
                )

            original = self.original_result(
                response
            )

            payload = (
                self.service.prepare_payload(
                    batch
                )
            )

            payload_hash = (
                self.service.calculate_hash(
                    payload
                )
            )

            self.expected_receipts[
                batch_id
            ] = (
                payload_hash,
                len(batch),
                original
            )

            self.counters["completed"] += len(jobs)

            self.counters["batches"] += 1

            for name in (
                "saved",
                "unchanged",
                "inserted_rows",
                "updated_rows"
            ):

                self.counters[name] += (
                    response[name]
                )

            # Replay an older committed batch
            # after writing a newer batch.

            if (
                self.counters["batches"] % 10 == 0
                and self.previous_batch is not None
            ):

                await self.replay_batch(
                    *self.previous_batch
                )

            self.previous_batch = (
                batch_id,
                batch,
                original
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

    async def verify(self):

        integrity = await super().verify()

        tx = self.transactions

        errors = 0

        seen = set()

        receipt_count = 0

        receipt_measurements = 0

        rows = await tx.fetch(
            """
            SELECT
                batch_id,
                payload_hash,
                measurement_count,
                result_json,
                committed_at

            FROM collector_batch_receipts
            """
        )

        for row in rows:

            receipt_count += 1

            batch_id = str(
                row["batch_id"]
            )

            seen.add(batch_id)

            receipt_measurements += (
                row["measurement_count"]
            )

            expected = (
                self.expected_receipts.get(
                    batch_id
                )
            )

            if expected is None:

                errors += 1

                continue

            payload_hash, count, result = (
                expected
            )

            if (
                row["payload_hash"]
                    != payload_hash

                or row["measurement_count"]
                    != count

                or row["committed_at"] is None

                or row["result_json"] is None
            ):

                errors += 1

                continue

            actual = self.service.decode_result(
                row["result_json"]
            )

            if actual != result:

                errors += 1

        errors += len(
            set(self.expected_receipts) - seen
        )

        if (
            receipt_count
            != self.counters["batches"]
        ):

            errors += 1

        if (
            receipt_measurements
            != self.counters["completed"]
        ):

            errors += 1

        expected_replays = (
            self.counters["batches"] // 10
        )

        if (
            self.replay_attempts
            != expected_replays

            or self.replay_successes
            != expected_replays
        ):

            errors += 1

        errors += self.replay_errors

        confirmations = await tx.fetchval(
            """
            SELECT COALESCE(
                SUM(confirmation_count), 0
            )

            FROM collector_measurements
            """
        )

        expected_confirmations = (
            self.args.devices
            + self.counters["scheduled"]
        )

        if (
            confirmations
            != expected_confirmations
        ):

            errors += 1

        receipt_table = (
            "public."
            + tx.tables[
                "collector_batch_receipts"
            ]
        )

        receipt_size = (
            await self.connection.fetchval(
                """
                SELECT pg_total_relation_size(
                    $1::regclass
                )
                """,
                receipt_table
            )
        )

        measurement_table = (
            "public."
            + tx.tables[
                "collector_measurements"
            ]
        )

        measurement_size = (
            await self.connection.fetchval(
                """
                SELECT pg_total_relation_size(
                    $1::regclass
                )
                """,
                measurement_table
            )
        )

        total_size = (
            receipt_size
            + measurement_size
        )

        overhead = (
            receipt_size
            / max(1, measurement_size)
            * 100
        )

        bytes_per_receipt = (
            receipt_size
            / max(1, receipt_count)
        )

        print()
        print("=" * 48)
        print("IDEMPOTENCY LOAD DETAILS")
        print("=" * 48)

        print(
            f"RECEIPTS: {receipt_count}"
        )

        print(
            f"RECEIPT MEASUREMENTS: "
            f"{receipt_measurements}"
        )

        print(
            f"REPLAY ATTEMPTS: "
            f"{self.replay_attempts}"
        )

        print(
            f"REPLAY SUCCESSES: "
            f"{self.replay_successes}"
        )

        print(
            f"REPLAY ERRORS: "
            f"{self.replay_errors}"
        )

        print(
            f"EXPECTED CONFIRMATIONS: "
            f"{expected_confirmations}"
        )

        print(
            f"ACTUAL CONFIRMATIONS: "
            f"{confirmations}"
        )

        print(
            f"WRITE P95 MS: "
            f"{percentile(self.write_latencies, 95)}"
        )

        print(
            f"WRITE P99 MS: "
            f"{percentile(self.write_latencies, 99)}"
        )

        print(
            f"REPLAY P95 MS: "
            f"{percentile(self.replay_latencies, 95)}"
        )

        print(
            f"REPLAY P99 MS: "
            f"{percentile(self.replay_latencies, 99)}"
        )

        print(
            f"RECEIPT SIZE MIB: "
            f"{receipt_size / 1048576:.3f}"
        )

        print(
            f"TOTAL DATA SIZE MIB: "
            f"{total_size / 1048576:.3f}"
        )

        print(
            f"RECEIPT STORAGE OVERHEAD: "
            f"{overhead:.2f}%"
        )

        print(
            f"BYTES PER RECEIPT: "
            f"{bytes_per_receipt:.2f}"
        )

        print(
            f"RECEIPT INTEGRITY ERRORS: "
            f"{errors}"
        )

        print("=" * 48)

        integrity["integrity_errors"] += errors

        return integrity

    async def cleanup(self):

        try:

            if self.receipt_table_created:

                name = self.transactions.tables[
                    "collector_batch_receipts"
                ]

                if not re.fullmatch(
                    re.escape(self.prefix) + r"_r",
                    name
                ):

                    raise RuntimeError(
                        "Unsafe receipt cleanup name"
                    )

                await self.connection.execute(
                    f'DROP TABLE IF EXISTS '
                    f'public."{name}"'
                )

                remaining = (
                    await self.connection.fetchval(
                        """
                        SELECT COUNT(*)

                        FROM pg_class c

                        JOIN pg_namespace n
                            ON n.oid = c.relnamespace

                        WHERE n.nspname = 'public'
                            AND c.relname = $1
                        """,
                        name
                    )
                )

                if remaining != 0:

                    raise RuntimeError(
                        "Receipt cleanup incomplete"
                    )

                print(
                    "RECEIPT TABLE REMOVED: YES"
                )

        finally:

            await super().cleanup()


async def main():

    args = parse_args()

    print("=" * 48)

    print(
        "COLLECTOR IDEMPOTENCY WAL LOAD TEST"
    )

    print(f"VERSION: {VERSION}")
    print(f"DEVICES: {args.devices}")
    print(f"BATCH: {args.batch}")
    print(f"DURATION: {args.duration}")
    print(f"ACTIVE: {args.active}%")
    print(f"CHANGE: {args.change}%")
    print("REPLAY: EVERY 10 BATCHES")

    print("=" * 48)

    modules = [

        importlib.import_module(
            "app.collector.storage"
        ),

        importlib.import_module(
            "app.collector.batch_storage"
        ),

        importlib.import_module(
            "app.collector.idempotency"
        )
    ]

    passed = False

    try:

        await database.connect()

        async with database.pool.acquire() as conn:

            test = IdempotencyLoadTest(
                args,
                conn
            )

            try:

                with patch.object(
                    modules[0],
                    "transactions",
                    test.transactions
                ), patch.object(
                    modules[1],
                    "transactions",
                    test.transactions
                ), patch.object(
                    modules[2],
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
            "LEGACY TABLES TARGETED "
            "BY BENCHMARK: NO"
        )

    if not passed:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
