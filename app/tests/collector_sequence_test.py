
# FILE: app/tests/collector_sequence_test.py
# VERSION: 1.0.0

import asyncio
import importlib

from contextlib import ExitStack
from dataclasses import replace
from uuid import uuid4, UUID
from unittest.mock import patch

from app.database import database

from app.collector.base import (
    CollectorValidationError,
    CollectorStateError
)

from app.collector.spool import (
    SpoolBatch,
    SpoolIntegrityError
)

from app.collector.sequence import (
    CollectorSequence,
    SequenceGapError,
    SequenceConflictError,
    SequenceExpiredError,
    SequenceRecoveryError
)

from app.tests.collector_idempotency_test import (
    IdempotencyTest
)


VERSION = "1.0.0"


class SequenceTest(IdempotencyTest):

    def __init__(self, connection):

        super().__init__(connection)

        self.sequence_service = CollectorSequence(
            idempotency=self.service
        )

        self.writer_id = str(uuid4())

    async def setup(self):

        await super().setup()

        conn = self.connection

        await conn.execute(
            """
            CREATE TEMP TABLE collector_writer_state
            (
                writer_id UUID PRIMARY KEY,

                committed_sequence BIGINT
                    NOT NULL DEFAULT 0,

                acknowledged_sequence BIGINT
                    NOT NULL DEFAULT 0,

                created_at TIMESTAMPTZ
                    NOT NULL DEFAULT NOW(),

                updated_at TIMESTAMPTZ
                    NOT NULL DEFAULT NOW(),

                CHECK (committed_sequence >= 0),

                CHECK (acknowledged_sequence >= 0),

                CHECK (
                    acknowledged_sequence
                    <= committed_sequence
                )
            )
            """
        )

        await conn.execute(
            """
            CREATE TEMP TABLE
            collector_sequence_receipts
            (
                writer_id UUID NOT NULL,

                sequence BIGINT NOT NULL,

                batch_id UUID NOT NULL UNIQUE,

                acknowledged_at TIMESTAMPTZ,

                PRIMARY KEY (
                    writer_id,
                    sequence
                ),

                FOREIGN KEY (writer_id)
                    REFERENCES
                    pg_temp.collector_writer_state
                    (writer_id),

                FOREIGN KEY (batch_id)
                    REFERENCES
                    pg_temp.collector_batch_receipts
                    (batch_id),

                CHECK (sequence >= 1)
            )
            """
        )

        await conn.execute(
            """
            CREATE INDEX collector_sequence_ack_idx

            ON pg_temp.collector_sequence_receipts
            (acknowledged_at)

            WHERE acknowledged_at IS NOT NULL
            """
        )

        for name in (
            "users",
            "registered_devices",
            "collector_measurements",
            "collector_batch_receipts",
            "collector_writer_state",
            "collector_sequence_receipts"
        ):

            isolated = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_class

                    WHERE relname = $1

                    AND relnamespace =
                        pg_my_temp_schema()

                    AND relpersistence::text = 't'
                )
                """,
                name
            )

            if not isolated:

                raise RuntimeError(
                    "Sequence table isolation failed"
                )

        self.sequence_service._initialized = True

        print(
            "ALL SIX TEST TABLES ISOLATED: YES",
            flush=True
        )

    def make_batch(
        self,
        sequence,
        measurements,
        batch_id=None,
        writer_id=None
    ):

        payload = self.service.prepare_payload(
            measurements
        )

        encoded = self.service.encode_json({
            "format_version": 1,
            "measurements": payload
        }).encode("utf-8")

        return SpoolBatch(
            writer_id=(
                writer_id or self.writer_id
            ),

            sequence=sequence,

            batch_id=(
                batch_id or str(uuid4())
            ),

            payload=encoded,

            payload_hash=(
                self.service.calculate_hash(payload)
            ),

            measurement_count=len(payload),

            created_at=self.base_time.isoformat()
        )

    async def snapshot(self):

        original = await super().snapshot()

        writers = await self.connection.fetch(
            """
            SELECT *
            FROM pg_temp.collector_writer_state
            ORDER BY writer_id
            """
        )

        sequences = await self.connection.fetch(
            """
            SELECT *
            FROM pg_temp.collector_sequence_receipts
            ORDER BY writer_id, sequence
            """
        )

        return (
            original,
            [dict(row) for row in writers],
            [dict(row) for row in sequences]
        )

    async def expect_error(
        self,
        name,
        error_type,
        operation
    ):

        before = await self.snapshot()

        rejected = False

        try:

            await operation()

        except error_type:

            rejected = True

        self.check(
            name,
            rejected
        )

        self.check(
            name + " - database unchanged",
            await self.snapshot() == before
        )

    async def run(self):

        service = self.sequence_service
        writer = self.writer_id

        # 1. Writer registration.

        state = await service.get_writer_state(
            writer
        )

        self.check(
            "Unknown writer has no state",
            state is None
        )

        batch1 = self.make_batch(
            1,
            [
                self.measurement(0),
                self.measurement(10)
            ]
        )

        await self.expect_error(
            "Unregistered writer rejected",
            SequenceRecoveryError,
            lambda: service.save_batch(batch1)
        )

        state = await service.register_writer(
            writer
        )

        self.check(
            "Writer registered",
            state["writer_id"] == writer
        )

        self.check(
            "Initial sequence state is zero",
            state["committed_sequence"] == 0
            and state["acknowledged_sequence"] == 0
        )

        before = await self.snapshot()

        repeated = await service.register_writer(
            writer
        )

        self.check(
            "Writer registration is idempotent",
            repeated == state
            and await self.snapshot() == before
        )

        # 2. First atomic commit.

        result1 = await service.save_batch(
            batch1
        )

        self.check(
            "First batch committed",
            result1["durable_commit"] is True
            and result1["transaction_pending"] is False
            and result1["total"] == 2
            and result1["replayed"] is False
        )

        self.check(
            "First sequence advanced",
            result1["committed_sequence"] == 1
        )

        self.check(
            "First batch confirmations correct",
            await self.confirmation_count() == 2
        )

        self.check(
            "Commit identity matches SQLite batch",
            result1["writer_id"] == writer
            and result1["sequence"] == 1
            and result1["batch_id"] == batch1.batch_id
            and result1["payload_hash"]
                == batch1.payload_hash
        )

        # 3. Missing sequence.

        batch3 = self.make_batch(
            3,
            [self.measurement(30, 350)]
        )

        await self.expect_error(
            "Sequence gap rejected",
            SequenceGapError,
            lambda: service.save_batch(batch3)
        )

        # 4. Exact replay.

        before = await self.snapshot()

        replay = await service.save_batch(
            batch1
        )

        self.check(
            "Exact sequence replay recognized",
            replay["replayed"] is True
        )

        self.check(
            "Replay returns original outcomes",
            replay["outcomes"] == result1["outcomes"]
        )

        self.check(
            "Replay does not change database",
            await self.snapshot() == before
        )

        # 5. Identity and payload conflicts.

        wrong_uuid = replace(
            batch1,
            batch_id=str(uuid4())
        )

        await self.expect_error(
            "Sequence UUID conflict rejected",
            SequenceConflictError,
            lambda: service.save_batch(wrong_uuid)
        )

        wrong_payload = self.make_batch(
            1,
            [
                self.measurement(0, 999),
                self.measurement(10)
            ],
            batch_id=batch1.batch_id
        )

        await self.expect_error(
            "Sequence payload conflict rejected",
            SequenceConflictError,
            lambda: service.save_batch(wrong_payload)
        )

        corrupted = replace(
            batch1,
            payload_hash="0" * 64
        )

        await self.expect_error(
            "Corrupted SHA256 rejected",
            SpoolIntegrityError,
            lambda: service.save_batch(corrupted)
        )

        reused_uuid = self.make_batch(
            2,
            [self.measurement(20, 300)],
            batch_id=batch1.batch_id
        )

        await self.expect_error(
            "UUID reuse at new sequence rejected",
            SequenceConflictError,
            lambda: service.save_batch(reused_uuid)
        )

        # 6. Second batch.

        batch2 = self.make_batch(
            2,
            [self.measurement(20, 300)]
        )

        result2 = await service.save_batch(
            batch2
        )

        self.check(
            "Second sequence committed",
            result2["committed_sequence"] == 2
            and result2["replayed"] is False
        )

        self.check(
            "Three confirmations stored",
            await self.confirmation_count() == 3
        )

        # 7. Failure after receipt and measurement
        # writes, before outer sequence commit.

        original_save = (
            self.service.save_batch_in_transaction
        )

        async def fail_after_receipt(
            *args,
            **kwargs
        ):

            await original_save(
                *args,
                **kwargs
            )

            raise RuntimeError(
                "SIMULATED_OUTER_FAILURE"
            )

        before = await self.snapshot()

        failed = False

        with patch.object(
            self.service,
            "save_batch_in_transaction",
            fail_after_receipt
        ):

            try:

                await service.save_batch(
                    batch3
                )

            except RuntimeError as error:

                if str(error) != (
                    "SIMULATED_OUTER_FAILURE"
                ):

                    raise

                failed = True

        self.check(
            "Outer transaction failure detected",
            failed
        )

        self.check(
            "Measurements receipts and state rolled back",
            await self.snapshot() == before
        )

        # 8. Retry after rollback.

        result3 = await service.save_batch(
            batch3
        )

        self.check(
            "Rolled-back sequence can be retried",
            result3["committed_sequence"] == 3
            and result3["replayed"] is False
        )

        self.check(
            "Retry stored exactly once",
            await self.confirmation_count() == 4
        )

        # 9. Failure after writer state update.

        batch4 = self.make_batch(
            4,
            [self.measurement(40, 400)]
        )

        original_fetchval = (
            self.transactions.fetchval
        )

        async def fail_after_state(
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
                "update collector_writer_state"
                    in normalized

                and "returning committed_sequence"
                    in normalized
            ):

                raise RuntimeError(
                    "SIMULATED_STATE_FAILURE"
                )

            return result

        before = await self.snapshot()

        failed = False

        with patch.object(
            self.transactions,
            "fetchval",
            fail_after_state
        ):

            try:

                await service.save_batch(
                    batch4
                )

            except RuntimeError as error:

                if str(error) != (
                    "SIMULATED_STATE_FAILURE"
                ):

                    raise

                failed = True

        self.check(
            "Failure after state update detected",
            failed
        )

        self.check(
            "All four write components rolled back",
            await self.snapshot() == before
        )

        # 10. Commit with simulated lost response.

        try:

            await service.save_batch(
                batch4
            )

            raise ConnectionError(
                "SIMULATED_LOST_RESPONSE"
            )

        except ConnectionError as error:

            if str(error) != (
                "SIMULATED_LOST_RESPONSE"
            ):

                raise

        self.check(
            "Lost-response batch remains committed",
            await self.confirmation_count() == 5
        )

        before = await self.snapshot()

        restored = CollectorSequence(
            idempotency=self.service
        )

        restored._initialized = True

        replay4 = await restored.save_batch(
            batch4
        )

        self.check(
            "Replay survives service recreation",
            replay4["replayed"] is True
            and replay4["committed_sequence"] == 4
        )

        self.check(
            "Lost-response replay is safe",
            await self.snapshot() == before
        )

        # 11. Recovery validation.

        recovery = await service.verify_recovery(
            writer,
            next_sequence=5,
            local_ack_sequence=0,
            remote_ack_sequence=0
        )

        self.check(
            "Pending SQLite batches recoverable",
            recovery["recovery_valid"] is True
            and recovery["committed_sequence"] == 4
        )

        await self.expect_error(
            "Outdated SQLite sequence rejected",
            SequenceRecoveryError,
            lambda: service.verify_recovery(
                writer,
                next_sequence=4,
                local_ack_sequence=0,
                remote_ack_sequence=0
            )
        )

        await self.expect_error(
            "Outdated PostgreSQL state rejected",
            SequenceRecoveryError,
            lambda: service.verify_recovery(
                writer,
                next_sequence=6,
                local_ack_sequence=5,
                remote_ack_sequence=0
            )
        )

        # 12. Cumulative acknowledgements.

        await self.expect_error(
            "Acknowledgement beyond commit rejected",
            SequenceConflictError,
            lambda: service.acknowledge(
                writer,
                5
            )
        )

        ack = await service.acknowledge(
            writer,
            2
        )

        self.check(
            "Cumulative acknowledgement accepted",
            ack["acknowledged_sequence"] == 2
            and ack["newly_acknowledged"] == 2
            and ack["durable_commit"] is True
        )

        before = await self.snapshot()

        repeated_ack = await service.acknowledge(
            writer,
            2
        )

        self.check(
            "Repeated acknowledgement is safe",
            repeated_ack["replayed"] is True
            and repeated_ack["newly_acknowledged"] == 0
            and await self.snapshot() == before
        )

        older_ack = await service.acknowledge(
            writer,
            1
        )

        self.check(
            "Older acknowledgement cannot regress state",
            older_ack["acknowledged_sequence"] == 2
            and await self.snapshot() == before
        )

        await self.expect_error(
            "Outdated SQLite acknowledgement rejected",
            SequenceRecoveryError,
            lambda: service.verify_recovery(
                writer,
                next_sequence=5,
                local_ack_sequence=1,
                remote_ack_sequence=1
            )
        )

        await self.expect_error(
            "Remote acknowledgement regression rejected",
            SequenceRecoveryError,
            lambda: service.verify_recovery(
                writer,
                next_sequence=5,
                local_ack_sequence=3,
                remote_ack_sequence=3
            )
        )

        recovery = await service.verify_recovery(
            writer,
            next_sequence=5,
            local_ack_sequence=4,
            remote_ack_sequence=2
        )

        self.check(
            "Pending remote acknowledgements detected",
            recovery[
                "pending_remote_acknowledgements"
            ] == 2
        )

        # 13. Simulate future receipt cleanup.
        # Only isolated temporary tables are used.

        measurements_before = (
            await self.confirmation_count()
        )

        async with self.transactions.transaction():

            await self.transactions.execute(
                """
                DELETE FROM
                pg_temp.collector_sequence_receipts

                WHERE writer_id = $1

                    AND sequence = 1

                    AND acknowledged_at IS NOT NULL
                """,
                UUID(writer)
            )

            await self.transactions.execute(
                """
                DELETE FROM
                pg_temp.collector_batch_receipts

                WHERE batch_id = $1
                """,
                UUID(batch1.batch_id)
            )

        self.check(
            "Receipt removal preserves measurements",
            await self.confirmation_count()
                == measurements_before
        )

        await self.expect_error(
            "Expired sequence cannot be written again",
            SequenceExpiredError,
            lambda: service.save_batch(batch1)
        )

        state = await service.get_writer_state(
            writer
        )

        self.check(
            "Sequence fence survives receipt removal",
            state["committed_sequence"] == 4
            and state["acknowledged_sequence"] == 2
        )

        # 14. New data after receipt removal.

        batch5 = self.make_batch(
            5,
            [self.measurement(50, 450)]
        )

        result5 = await service.save_batch(
            batch5
        )

        self.check(
            "New sequence accepted after cleanup",
            result5["committed_sequence"] == 5
            and result5["replayed"] is False
        )

        # 15. Final cumulative acknowledgement.

        ack = await service.acknowledge(
            writer,
            5
        )

        self.check(
            "Remaining acknowledgements committed",
            ack["acknowledged_sequence"] == 5
            and ack["newly_acknowledged"] == 3
        )

        # 16. Invalid inputs.

        await self.expect_error(
            "Zero batch sequence rejected",
            CollectorValidationError,
            lambda: service.save_batch(
                replace(batch5, sequence=0)
            )
        )

        await self.expect_error(
            "Invalid writer UUID rejected",
            CollectorValidationError,
            lambda: service.register_writer(
                "invalid-writer"
            )
        )

        # 17. Final integrity.

        state = await service.get_writer_state(
            writer
        )

        self.check(
            "Final committed sequence correct",
            state["committed_sequence"] == 5
        )

        self.check(
            "Final acknowledged sequence correct",
            state["acknowledged_sequence"] == 5
        )

        self.check(
            "Exactly six measurement confirmations",
            await self.confirmation_count() == 6
        )

        receipt_count = (
            await self.connection.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_temp.collector_batch_receipts
                """
            )
        )

        self.check(
            "Exactly four retained batch receipts",
            receipt_count == 4
        )

        sequence_count = (
            await self.connection.fetchval(
                """
                SELECT COUNT(*)
                FROM
                pg_temp.collector_sequence_receipts
                """
            )
        )

        self.check(
            "Exactly four retained sequence receipts",
            sequence_count == 4
        )

        incomplete = (
            await self.connection.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_temp.collector_batch_receipts

                WHERE committed_at IS NULL
                    OR result_json IS NULL
                """
            )
        )

        self.check(
            "No incomplete receipts",
            incomplete == 0
        )

        unacknowledged = (
            await self.connection.fetchval(
                """
                SELECT COUNT(*)
                FROM
                pg_temp.collector_sequence_receipts

                WHERE acknowledged_at IS NULL
                """
            )
        )

        self.check(
            "No pending acknowledgements",
            unacknowledged == 0
        )

        recovery = await service.verify_recovery(
            writer,
            next_sequence=6,
            local_ack_sequence=5,
            remote_ack_sequence=5
        )

        self.check(
            "Final recovery state valid",
            recovery["recovery_valid"] is True
            and recovery[
                "pending_remote_acknowledgements"
            ] == 0
        )

    async def cleanup(self):

        for name in (
            "collector_sequence_receipts",
            "collector_writer_state"
        ):

            await self.connection.execute(
                f"DROP TABLE IF EXISTS pg_temp.{name}"
            )

        await super().cleanup()

        remaining = await self.connection.fetchval(
            """
            SELECT COUNT(*)
            FROM pg_class

            WHERE relnamespace =
                pg_my_temp_schema()

            AND relname IN (
                'users',
                'registered_devices',
                'collector_measurements',
                'collector_batch_receipts',
                'collector_writer_state',
                'collector_sequence_receipts'
            )
            """
        )

        if remaining:

            raise RuntimeError(
                "Test table cleanup incomplete"
            )

        print(
            "ALL SIX TEST TABLES REMOVED: YES",
            flush=True
        )


async def main():

    print("=" * 48)
    print("COLLECTOR SEQUENCE TEST")
    print(f"VERSION: {VERSION}")
    print("=" * 48)

    module_names = (
        "app.collector.storage",
        "app.collector.batch_storage",
        "app.collector.idempotency",
        "app.collector.sequence"
    )

    modules = [
        importlib.import_module(name)
        for name in module_names
    ]

    failed = 0

    try:

        await database.connect()

        async with database.pool.acquire() as conn:

            test = SequenceTest(conn)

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
                print("SEQUENCE TEST SUMMARY")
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
