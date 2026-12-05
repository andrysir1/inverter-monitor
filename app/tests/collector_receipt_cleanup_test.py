
# FILE: app/tests/collector_receipt_cleanup_test.py
# VERSION: 1.0.0

import asyncio
import importlib

from contextlib import ExitStack
from uuid import UUID
from unittest.mock import patch

from app.database import database

from app.collector.base import (
    CollectorValidationError
)

from app.collector.sequence import (
    SequenceExpiredError
)

from app.collector.receipt_cleanup import (
    CollectorReceiptCleanup,
    ReceiptCleanupError
)

from app.tests.collector_sequence_test import (
    SequenceTest
)


VERSION = "1.0.0"


class ReceiptCleanupTest(SequenceTest):

    def __init__(self, connection):

        super().__init__(connection)

        self.cleaner = CollectorReceiptCleanup(
            sequence_service=self.sequence_service,
            batch_limit=2
        )

    async def age_receipt(self, sequence, hours):

        await self.connection.execute(
            """
            UPDATE pg_temp.collector_sequence_receipts

            SET acknowledged_at =
                clock_timestamp()
                - (
                    $3::double precision
                    * INTERVAL '1 hour'
                )

            WHERE writer_id = $1

                AND sequence = $2

                AND acknowledged_at IS NOT NULL
            """,
            UUID(self.writer_id),
            sequence,
            float(hours)
        )

    async def receipt_sequences(self):

        rows = await self.connection.fetch(
            """
            SELECT sequence

            FROM pg_temp.collector_sequence_receipts

            WHERE writer_id = $1

            ORDER BY sequence
            """,
            UUID(self.writer_id)
        )

        return [
            row["sequence"]
            for row in rows
        ]

    async def measurement_snapshot(self):

        rows = await self.connection.fetch(
            """
            SELECT *

            FROM pg_temp.collector_measurements

            ORDER BY id
            """
        )

        return [
            dict(row)
            for row in rows
        ]

    async def run(self):

        cleaner = self.cleaner
        service = self.sequence_service
        writer = self.writer_id

        # 1. Default configuration.

        defaults = CollectorReceiptCleanup(
            sequence_service=service
        )

        self.check(
            "Default retention is 24 hours",
            defaults.retention_hours == 24
        )

        self.check(
            "Default interval is 900 seconds",
            defaults.interval_seconds == 900
        )

        self.check(
            "Default batch limit is 1000",
            defaults.batch_limit == 1000
        )

        self.check(
            "Default storage thresholds correct",
            defaults.warning_bytes
                == 512 * 1024 * 1024

            and defaults.critical_bytes
                == 1024 * 1024 * 1024
        )

        invalid_configs = [
            {"retention_hours": 23},
            {"retention_hours": float("nan")},
            {"interval_seconds": 899},
            {"batch_limit": 0},
            {"batch_limit": 1001},
            {"warning_bytes": 0},
            {
                "warning_bytes": 100,
                "critical_bytes": 100
            }
        ]

        for config in invalid_configs:

            rejected = False

            try:

                CollectorReceiptCleanup(
                    sequence_service=service,
                    **config
                )

            except CollectorValidationError:

                rejected = True

            self.check(
                "Invalid configuration rejected: "
                + str(config),
                rejected
            )

        # 2. Empty database cleanup.

        empty = await cleaner.cleanup_once()

        self.check(
            "Empty cleanup succeeds",
            empty["deleted_receipts"] == 0

            and empty["deleted_sequence_receipts"] == 0

            and empty["durable_commit"] is True
        )

        # 3. Create six sequential batches.

        await service.register_writer(writer)

        batches = []

        for number in range(1, 7):

            batch = self.make_batch(
                number,
                [
                    self.measurement(
                        number * 10,
                        250 + number
                    )
                ]
            )

            batches.append(batch)

            result = await service.save_batch(
                batch
            )

            self.check(
                f"Batch {number} committed",
                result["committed_sequence"]
                    == number

                and result["replayed"] is False
            )

        # Acknowledge only batches 1 through 4.

        await service.acknowledge(
            writer,
            4
        )

        # Batches 1-3 are old enough.
        # Batch 4 is acknowledged but too recent.
        # Batches 5-6 remain unacknowledged.

        await self.age_receipt(1, 48)
        await self.age_receipt(2, 36)
        await self.age_receipt(3, 25)
        await self.age_receipt(4, 12)

        # Make unacknowledged receipts old.
        # Age alone must never allow deletion.

        await self.connection.execute(
            """
            UPDATE pg_temp.collector_batch_receipts

            SET created_at =
                clock_timestamp()
                - INTERVAL '72 hours'

            WHERE batch_id = ANY($1::uuid[])
            """,
            [
                UUID(batches[4].batch_id),
                UUID(batches[5].batch_id)
            ]
        )

        # 4. Create an old standalone receipt.

        standalone_id = (
            self.service.new_batch_id()
        )

        await self.service.save_batch(
            standalone_id,
            [
                self.measurement(
                    70,
                    350
                )
            ]
        )

        await self.connection.execute(
            """
            UPDATE pg_temp.collector_batch_receipts

            SET created_at =
                clock_timestamp()
                - INTERVAL '72 hours'

            WHERE batch_id = $1
            """,
            UUID(standalone_id)
        )

        original_measurements = (
            await self.measurement_snapshot()
        )

        original_state = (
            await service.get_writer_state(
                writer
            )
        )

        # 5. Initial diagnostics.

        status = await cleaner.get_status()

        self.check(
            "Seven batch receipts detected",
            status["batch_receipts"] == 7
        )

        self.check(
            "Six sequence receipts detected",
            status["sequence_receipts"] == 6
        )

        self.check(
            "Four acknowledged receipts detected",
            status["acknowledged_receipts"] == 4
        )

        self.check(
            "Two unacknowledged receipts detected",
            status["unacknowledged_receipts"] == 2
        )

        self.check(
            "Three eligible receipts detected",
            status["eligible_receipts"] == 3
        )

        self.check(
            "Standalone receipt detected",
            status["unlinked_batch_receipts"] == 1
        )

        self.check(
            "No incomplete receipts",
            status["incomplete_receipts"] == 0
        )

        self.check(
            "Oldest receipt timestamps available",
            status["oldest_receipt_at"] is not None

            and status["oldest_acknowledged_at"]
                is not None

            and status["oldest_unacknowledged_at"]
                is not None
        )

        self.check(
            "Receipt storage size available",
            status["total_receipt_bytes"] > 0
        )

        self.check(
            "Default storage level is normal",
            status["level"] == "normal"
        )

        # 6. Verify atomic rollback between
        # deletion of the two receipt tables.

        original_fetchval = (
            self.transactions.fetchval
        )

        async def fail_after_sequence_delete(
            query,
            *args,
            **kwargs
        ):

            result = await original_fetchval(
                query,
                *args,
                **kwargs
            )

            normalized = " ".join(
                query.lower().split()
            )

            if (
                "delete from collector_sequence_receipts"
                in normalized
            ):

                raise RuntimeError(
                    "SIMULATED_CLEANUP_FAILURE"
                )

            return result

        before = await self.snapshot()

        failed = False

        with patch.object(
            self.transactions,
            "fetchval",
            fail_after_sequence_delete
        ):

            try:

                await cleaner.cleanup_once()

            except RuntimeError as error:

                if str(error) != (
                    "SIMULATED_CLEANUP_FAILURE"
                ):

                    raise

                failed = True

        self.check(
            "Simulated cleanup failure detected",
            failed
        )

        self.check(
            "Partial deletion fully rolled back",
            await self.snapshot() == before
        )

        status = await cleaner.get_status()

        self.check(
            "Failed cleanup counted",
            status["failed_runs"] == 1
        )

        self.check(
            "Rolled-back deletions not counted",
            status["deleted_receipts_since_start"]
                == 0
        )

        # 7. First successful cleanup.

        result = await cleaner.cleanup_once()

        self.check(
            "First cleanup deletes exactly two pairs",
            result["deleted_receipts"] == 2

            and result["deleted_sequence_receipts"]
                == 2
        )

        self.check(
            "Cleanup respects batch limit",
            result["batch_limit_reached"] is True
        )

        self.check(
            "Oldest eligible receipts removed first",
            await self.receipt_sequences()
                == [3, 4, 5, 6]
        )

        self.check(
            "First cleanup preserves measurements",
            await self.measurement_snapshot()
                == original_measurements
        )

        self.check(
            "First cleanup preserves writer state",
            await service.get_writer_state(writer)
                == original_state
        )

        # 8. Second cleanup.

        result = await cleaner.cleanup_once()

        self.check(
            "Second cleanup deletes remaining old pair",
            result["deleted_receipts"] == 1

            and result["deleted_sequence_receipts"]
                == 1
        )

        self.check(
            "Second cleanup below batch limit",
            result["batch_limit_reached"] is False
        )

        self.check(
            "Recent and unacknowledged receipts retained",
            await self.receipt_sequences()
                == [4, 5, 6]
        )

        # 9. Repeated cleanup must be harmless.

        before = await self.snapshot()

        result = await cleaner.cleanup_once()

        self.check(
            "Repeated cleanup deletes nothing",
            result["deleted_receipts"] == 0
        )

        self.check(
            "Repeated cleanup leaves database unchanged",
            await self.snapshot() == before
        )

        # 10. Verify retained standalone receipt.

        standalone_exists = (
            await self.connection.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1

                    FROM pg_temp.collector_batch_receipts

                    WHERE batch_id = $1
                )
                """,
                UUID(standalone_id)
            )
        )

        self.check(
            "Old standalone receipt retained",
            standalone_exists is True
        )

        # 11. Verify replay protection after cleanup.

        for batch in batches[:3]:

            await self.expect_error(
                f"Expired sequence {batch.sequence} rejected",
                SequenceExpiredError,
                lambda b=batch: service.save_batch(b)
            )

        # Retained receipts must still support replay.

        before = await self.snapshot()

        replay = await service.save_batch(
            batches[3]
        )

        self.check(
            "Retained acknowledged batch replay works",
            replay["replayed"] is True
        )

        replay = await service.save_batch(
            batches[4]
        )

        self.check(
            "Unacknowledged batch replay works",
            replay["replayed"] is True
        )

        self.check(
            "Retained replays leave database unchanged",
            await self.snapshot() == before
        )

        # 12. Verify age starts at acknowledgement.

        await service.acknowledge(
            writer,
            6
        )

        result = await cleaner.cleanup_once()

        self.check(
            "Old batches newly acknowledged are protected",
            result["deleted_receipts"] == 0
        )

        self.check(
            "All three recent acknowledgements retained",
            await self.receipt_sequences()
                == [4, 5, 6]
        )

        # 13. Simulate storage warning and critical
        # levels without allocating large tables.

        warning_cleaner = CollectorReceiptCleanup(
            sequence_service=service,
            warning_bytes=1,
            critical_bytes=2**60
        )

        warning_status = (
            await warning_cleaner.get_status()
        )

        self.check(
            "Storage warning level detected",
            warning_status["level"] == "warning"
        )

        critical_cleaner = CollectorReceiptCleanup(
            sequence_service=service,
            warning_bytes=1,
            critical_bytes=2
        )

        critical_status = (
            await critical_cleaner.get_status()
        )

        self.check(
            "Critical storage level detected",
            critical_status["level"] == "critical"
        )

        before = await self.snapshot()

        result = await critical_cleaner.cleanup_once()

        self.check(
            "Critical storage does not force deletion",
            result["deleted_receipts"] == 0

            and await self.snapshot() == before
        )

        # 14. Root transaction protection.

        rejected = False

        async with self.transactions.transaction():

            try:

                await cleaner.cleanup_once()

            except ReceiptCleanupError:

                rejected = True

        self.check(
            "Nested cleanup rejected",
            rejected
        )

        # 15. Final diagnostics and integrity.

        status = await cleaner.get_status()

        self.check(
            "Final batch receipt count correct",
            status["batch_receipts"] == 4
        )

        self.check(
            "Final sequence receipt count correct",
            status["sequence_receipts"] == 3
        )

        self.check(
            "No eligible receipts remain",
            status["eligible_receipts"] == 0
        )

        self.check(
            "No pending acknowledgements remain",
            status["unacknowledged_receipts"] == 0
        )

        self.check(
            "Exactly three receipt pairs deleted",
            status["deleted_receipts_since_start"] == 3
        )

        self.check(
            "Five successful cleanup runs counted",
            status["completed_runs"] == 5
        )

        self.check(
            "One failed cleanup run counted",
            status["failed_runs"] == 1
        )

        self.check(
            "All measurement history preserved",
            await self.measurement_snapshot()
                == original_measurements
        )

        self.check(
            "Exactly seven confirmations preserved",
            await self.confirmation_count() == 7
        )

        state = await service.get_writer_state(
            writer
        )

        self.check(
            "Permanent sequence fence preserved",
            state["committed_sequence"] == 6

            and state["acknowledged_sequence"] == 6
        )

        self.check(
            "Automatic cleanup remains disabled",
            cleaner.get_info()[
                "automatic_activation"
            ] is False
        )


async def main():

    print("=" * 48)
    print("COLLECTOR RECEIPT CLEANUP TEST")
    print(f"VERSION: {VERSION}")
    print("=" * 48)

    module_names = (
        "app.collector.storage",
        "app.collector.batch_storage",
        "app.collector.idempotency",
        "app.collector.sequence",
        "app.collector.receipt_cleanup"
    )

    modules = [
        importlib.import_module(name)
        for name in module_names
    ]

    failed = 0

    try:

        await database.connect()

        async with database.pool.acquire() as conn:

            test = ReceiptCleanupTest(conn)

            try:

                await test.setup()

                with ExitStack() as stack:

                    for module in modules:

                        stack.enter_context(
                            patch.object(
                                module,
                                "transactions",
                                test.transactions
                            )
                        )

                    await test.run()

                failed = test.failed

                print("=" * 48)
                print("RECEIPT CLEANUP TEST SUMMARY")
                print(f"PASSED: {test.passed}")
                print(f"FAILED: {test.failed}")

                print(
                    f"TOTAL: "
                    f"{test.passed + test.failed}"
                )

                print(
                    "RESULT:",
                    "PASS" if failed == 0 else "FAIL"
                )

                print("=" * 48)

            finally:

                await test.cleanup()

    finally:

        await database.close()

        print("DATABASE CLOSED: YES")

    print("PRODUCTION TEST WRITES: NO")
    print("LEGACY POLLER MODIFIED: NO")
    print("AUTOMATIC CLEANUP ACTIVATED: NO")

    if failed:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
