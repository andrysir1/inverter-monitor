
# app/tests/collector_idempotency_test.py
# Version: 1.0.0

import asyncio
import importlib
import json

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.database import database

from app.core.transactions import TransactionManager

from app.collector.base import (
    DeviceKey,
    PollResult,
    CollectorStateError
)

from app.collector.batch_storage import (
    CollectorBatchStorage
)

from app.collector.idempotency import (
    CollectorIdempotency
)


VERSION = "1.0.0"


class IsolatedPool:

    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        return IsolatedConnection(self.connection)


class IsolatedConnection:

    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, *args):
        return False


class IdempotencyTest:

    def __init__(self, connection):

        self.connection = connection

        self.pool = IsolatedPool(connection)

        self.transactions = TransactionManager(
            lambda: self.pool
        )

        self.storage = CollectorBatchStorage(
            max_batch_size=50
        )

        self.service = CollectorIdempotency(
            storage=self.storage
        )

        self.key = DeviceKey(
            user_id="idempotency_test_user",
            device_id="idempotency_test_device"
        )

        self.base_time = datetime.now(timezone.utc)

        self.passed = 0
        self.failed = 0

    def check(self, name, condition):

        if condition:

            self.passed += 1
            print(f"PASS: {name}", flush=True)

        else:

            self.failed += 1
            print(f"FAIL: {name}", flush=True)

    def measurement(self, seconds, power=250):

        return PollResult(
            key=self.key,
            success=True,
            measured_at=(
                self.base_time
                + timedelta(seconds=seconds)
            ),
            values={
                "load_power": power,
                "battery_voltage": 25.8,
                "solar_power": 100
            },
            response_ms=2000.0
        )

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
                user_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                enabled BOOLEAN NOT NULL,

                PRIMARY KEY (
                    user_id,
                    device_id
                )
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
            CREATE TEMP TABLE collector_batch_receipts (
                batch_id UUID PRIMARY KEY,

                payload_hash TEXT NOT NULL,

                measurement_count INTEGER NOT NULL,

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

        await conn.execute(
            "SET search_path TO pg_temp, pg_catalog"
        )

        for name in (
            "users",
            "registered_devices",
            "collector_measurements",
            "collector_batch_receipts"
        ):

            isolated = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_class
                    WHERE relname = $1
                    AND relnamespace = pg_my_temp_schema()
                    AND relpersistence::text = 't'
                )
                """,
                name
            )

            if not isolated:

                raise RuntimeError(
                    "Test table isolation failed"
                )

        await conn.execute(
            """
            INSERT INTO pg_temp.users
            VALUES ($1, TRUE)
            """,
            self.key.user_id
        )

        await conn.execute(
            """
            INSERT INTO pg_temp.registered_devices
            VALUES ($1, $2, TRUE)
            """,
            self.key.user_id,
            self.key.device_id
        )

        self.storage._initialized = True

        self.service._initialized = True

        print("TABLE ISOLATION: OK", flush=True)

    async def snapshot(self):

        rows = await self.connection.fetch(
            """
            SELECT *
            FROM pg_temp.collector_measurements
            ORDER BY id
            """
        )

        receipts = await self.connection.fetch(
            """
            SELECT *
            FROM pg_temp.collector_batch_receipts
            ORDER BY batch_id
            """
        )

        return (
            [dict(row) for row in rows],
            [dict(row) for row in receipts]
        )

    async def confirmation_count(self):

        return await self.connection.fetchval(
            """
            SELECT COALESCE(
                SUM(confirmation_count), 0
            )
            FROM pg_temp.collector_measurements
            """
        )

    async def run(self):

        service = self.service

        # 1. Initial batch.

        batch_id = service.new_batch_id()

        batch = [
            self.measurement(0),
            self.measurement(10),
            self.measurement(20, 300)
        ]

        result = await service.save_batch(
            batch_id,
            batch
        )

        self.check(
            "Initial batch accepted",
            result["total"] == 3
        )

        self.check(
            "Initial batch not replayed",
            result["replayed"] is False
        )

        self.check(
            "Initial confirmations correct",
            await self.confirmation_count() == 3
        )

        before = await self.snapshot()

        # 2. Exact replay.

        replay = await service.save_batch(
            batch_id,
            batch
        )

        self.check(
            "Exact replay recognized",
            replay["replayed"] is True
        )

        self.check(
            "Replay returns original outcomes",
            replay["outcomes"] == result["outcomes"]
        )

        self.check(
            "Replay leaves database unchanged",
            await self.snapshot() == before
        )

        # 3. Same ID, different payload.

        conflict = False

        try:

            await service.save_batch(
                batch_id,
                [self.measurement(0, 999)]
            )

        except CollectorStateError:

            conflict = True

        self.check(
            "Conflicting payload rejected",
            conflict
        )

        self.check(
            "Conflict leaves database unchanged",
            await self.snapshot() == before
        )

        # 4. Newer batch.

        newer_id = service.new_batch_id()

        newer_batch = [
            self.measurement(30, 300),
            self.measurement(40, 350)
        ]

        await service.save_batch(
            newer_id,
            newer_batch
        )

        self.check(
            "Newer batch accepted",
            await self.confirmation_count() == 5
        )

        before = await self.snapshot()

        # 5. Replay older batch after newer data.

        old_replay = await service.save_batch(
            batch_id,
            batch
        )

        self.check(
            "Older committed batch recognized",
            old_replay["replayed"] is True
        )

        self.check(
            "Older replay does not modify history",
            await self.snapshot() == before
        )

        # 6. Failure after measurement writes,
        # before receipt completion.

        rollback_id = service.new_batch_id()

        rollback_batch = [
            self.measurement(50, 400)
        ]

        original_save = self.storage.save_batch

        async def fail_after_write(results):

            await original_save(results)

            raise RuntimeError(
                "SIMULATED_TRANSACTION_FAILURE"
            )

        failed = False

        with patch.object(
            self.storage,
            "save_batch",
            fail_after_write
        ):

            try:

                await service.save_batch(
                    rollback_id,
                    rollback_batch
                )

            except RuntimeError as error:

                if str(error) != (
                    "SIMULATED_TRANSACTION_FAILURE"
                ):
                    raise

                failed = True

        self.check(
            "Simulated transaction failure detected",
            failed
        )

        self.check(
            "Measurements and receipt rolled back",
            await self.snapshot() == before
        )

        # 7. Retry rolled-back batch.

        retry = await service.save_batch(
            rollback_id,
            rollback_batch
        )

        self.check(
            "Rolled-back batch can be retried",
            retry["replayed"] is False
        )

        self.check(
            "Retry stored exactly once",
            await self.confirmation_count() == 6
        )

        # 8. Simulated lost acknowledgement
        # after successful commit.

        lost_id = service.new_batch_id()

        lost_batch = [
            self.measurement(60, 400),
            self.measurement(70, 450)
        ]

        async def commit_and_lose_ack():

            await service.save_batch(
                lost_id,
                lost_batch
            )

            raise ConnectionError(
                "SIMULATED_LOST_ACK"
            )

        try:

            await commit_and_lose_ack()

        except ConnectionError:

            pass

        self.check(
            "Lost acknowledgement batch committed",
            await self.confirmation_count() == 8
        )

        before = await self.snapshot()

        # 9. Recreate service object.

        restored = CollectorIdempotency(
            storage=self.storage
        )

        restored._initialized = True

        recovered = await restored.save_batch(
            lost_id,
            lost_batch
        )

        self.check(
            "Receipt survives service recreation",
            recovered["replayed"] is True
        )

        self.check(
            "Lost acknowledgement retry is safe",
            await self.snapshot() == before
        )

        # 10. Invalid batch identifier.

        invalid = False

        try:

            await service.save_batch(
                "invalid-batch-id",
                lost_batch
            )

        except Exception as error:

            from app.collector.base import (
                CollectorValidationError
            )

            if not isinstance(
                error,
                CollectorValidationError
            ):
                raise

            invalid = True

        self.check(
            "Invalid batch identifier rejected",
            invalid
        )

        # 11. Final database integrity.

        incomplete = await self.connection.fetchval(
            """
            SELECT COUNT(*)
            FROM pg_temp.collector_batch_receipts
            WHERE committed_at IS NULL
                OR result_json IS NULL
            """
        )

        self.check(
            "No incomplete receipts",
            incomplete == 0
        )

        receipt_count = await self.connection.fetchval(
            """
            SELECT COUNT(*)
            FROM pg_temp.collector_batch_receipts
            """
        )

        self.check(
            "Exactly four committed receipts",
            receipt_count == 4
        )

        self.check(
            "Exactly eight confirmations",
            await self.confirmation_count() == 8
        )

        self.check(
            "Final database state unchanged by replay",
            await self.snapshot() == before
        )

    async def cleanup(self):

        for name in (
            "collector_batch_receipts",
            "collector_measurements",
            "registered_devices",
            "users"
        ):

            await self.connection.execute(
                f"DROP TABLE IF EXISTS pg_temp.{name}"
            )

        await self.connection.execute(
            "RESET search_path"
        )

        print("TEST TABLES REMOVED: YES")


async def main():

    print("=" * 48)
    print("COLLECTOR IDEMPOTENCY TEST")
    print(f"VERSION: {VERSION}")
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

    failed = 0

    try:

        await database.connect()

        async with database.pool.acquire() as conn:

            test = IdempotencyTest(conn)

            try:

                await test.setup()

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

                    await test.run()

                failed = test.failed

                print("=" * 48)
                print("IDEMPOTENCY TEST SUMMARY")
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
        print("LEGACY DATA MODIFIED: NO")

    if failed:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
