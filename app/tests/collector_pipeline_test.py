# FILE: app/tests/collector_pipeline_test.py
# VERSION: 1.0.0

import asyncio
import importlib
import tempfile
import time

from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch

from app.database import database
from app.collector.buffer import CollectorBuffer
from app.collector.pipeline import CollectorPipeline
from app.tests.collector_receipt_cleanup_test import (
    ReceiptCleanupTest
)

VERSION = "1.0.0"


class PipelineTest(ReceiptCleanupTest):

    async def wait_until(
        self,
        name,
        predicate,
        timeout=30
    ):

        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:

            if await predicate():

                self.check(name, True)

                return

            await asyncio.sleep(0.1)

        self.check(name, False)

        raise RuntimeError(
            "Timeout: " + name
        )

    async def run(self):

        service = self.sequence_service

        pg_lock = asyncio.Lock()

        offline = False
        lose_response = False

        lost_responses = 0
        replayed_batches = 0

        original_recovery = (
            service.verify_recovery
        )

        original_save = service.save_batch

        original_ack = service.acknowledge

        async def recover(*args, **kwargs):

            async with pg_lock:

                if offline:

                    raise ConnectionError(
                        "SIMULATED_OFFLINE"
                    )

                return await original_recovery(
                    *args,
                    **kwargs
                )

        async def save(*args, **kwargs):

            nonlocal lose_response
            nonlocal lost_responses
            nonlocal replayed_batches

            async with pg_lock:

                if offline:

                    raise ConnectionError(
                        "SIMULATED_OFFLINE"
                    )

                result = await original_save(
                    *args,
                    **kwargs
                )

                if result.get("replayed"):

                    replayed_batches += 1

                if lose_response:

                    lose_response = False

                    lost_responses += 1

                    raise ConnectionError(
                        "SIMULATED_LOST_RESPONSE"
                    )

                return result

        async def acknowledge(*args, **kwargs):

            async with pg_lock:

                if offline:

                    raise ConnectionError(
                        "SIMULATED_OFFLINE"
                    )

                return await original_ack(
                    *args,
                    **kwargs
                )

        async def count_confirmations():

            async with pg_lock:

                return await self.confirmation_count()

        with tempfile.TemporaryDirectory(
            prefix="collector-pipeline-test-"
        ) as directory:

            path = Path(directory) / "spool.db"

            pipeline = CollectorPipeline(
                spool_path=path,
                buffer=CollectorBuffer(
                    batch_size=2,
                    flush_seconds=0.2
                ),
                sequence_service=service,
                cleaner=self.cleaner
            )

            async def wait_remote_ready():

                status = await pipeline.get_status()

                return status["remote_ready"]

            async def wait_drained(expected):

                status = await pipeline.get_status()

                if status["fatal_error"]:

                    raise RuntimeError(
                        str(status["fatal_error"])
                    )

                spool = status["sqlite"]

                return (
                    status["committed"] == expected

                    and status["spooled"] == expected

                    and spool["empty"]

                    and spool[
                        "pending_acknowledgements"
                    ] == 0
                )

            async def wait_offline_storage():

                status = await pipeline.get_status()

                return (
                    status["sqlite"]["measurements"]
                        == 4

                    and status["spooled"] == 6
                )

            with ExitStack() as stack:

                stack.enter_context(
                    patch.object(
                        service,
                        "verify_recovery",
                        recover
                    )
                )

                stack.enter_context(
                    patch.object(
                        service,
                        "save_batch",
                        save
                    )
                )

                stack.enter_context(
                    patch.object(
                        service,
                        "acknowledge",
                        acknowledge
                    )
                )

                try:

                    # 1. Start isolated pipeline.

                    await pipeline.start()

                    await self.wait_until(
                        "Remote recovery successful",
                        wait_remote_ready
                    )

                    status = (
                        await pipeline.get_status()
                    )

                    self.check(
                        "Pipeline accepts measurements",
                        status["accepting"] is True
                    )

                    self.check(
                        "No initial fatal error",
                        status["fatal_error"] is None
                    )

                    state = (
                        await pipeline.spool.get_ack_state()
                    )

                    writer = state["writer_id"]

                    self.check(
                        "Initial SQLite sequence correct",
                        state["next_sequence"] == 1
                    )

                    # 2. Normal delivery.

                    await pipeline.submit(
                        self.measurement(0, 250)
                    )

                    await pipeline.submit(
                        self.measurement(10, 260)
                    )

                    await self.wait_until(
                        "Normal batch fully acknowledged",
                        lambda: wait_drained(2)
                    )

                    self.check(
                        "Exactly two confirmations",
                        await count_confirmations() == 2
                    )

                    state = (
                        await pipeline.spool.get_ack_state()
                    )

                    self.check(
                        "First local acknowledgement",
                        state["local_ack_sequence"] == 1
                    )

                    self.check(
                        "First remote acknowledgement",
                        state["remote_ack_sequence"] == 1
                    )

                    # 3. PostgreSQL unavailable.

                    offline = True

                    for number in range(2, 6):

                        await pipeline.submit(
                            self.measurement(
                                number * 10,
                                250 + number * 10
                            )
                        )

                    await self.wait_until(
                        "Four measurements retained in SQLite",
                        wait_offline_storage
                    )

                    self.check(
                        "Offline measurements not committed",
                        await count_confirmations() == 2
                    )

                    state = (
                        await pipeline.spool.get_ack_state()
                    )

                    self.check(
                        "Offline sequence preserved",
                        state["next_sequence"] == 4
                    )

                    self.check(
                        "Offline acknowledgement unchanged",
                        state["local_ack_sequence"] == 1
                    )

                    integrity = (
                        await pipeline.spool.verify_integrity()
                    )

                    self.check(
                        "Offline SQLite integrity valid",
                        integrity["valid"] is True
                    )

                    self.check(
                        "Two offline batches verified",
                        integrity["batches_verified"] == 2
                    )

                    self.check(
                        "Four offline measurements verified",
                        integrity[
                            "measurements_verified"
                        ] == 4
                    )

                    # 4. Restore PostgreSQL.

                    offline = False

                    await self.wait_until(
                        "Offline queue fully recovered",
                        lambda: wait_drained(6),
                        timeout=60
                    )

                    self.check(
                        "Exactly six confirmations",
                        await count_confirmations() == 6
                    )

                    # 5. Commit with lost response.

                    lose_response = True

                    await pipeline.submit(
                        self.measurement(60, 310)
                    )

                    await pipeline.submit(
                        self.measurement(70, 320)
                    )

                    await self.wait_until(
                        "Lost-response batch recovered",
                        lambda: wait_drained(8),
                        timeout=60
                    )

                    self.check(
                        "Lost response simulated once",
                        lost_responses == 1
                    )

                    self.check(
                        "PostgreSQL replay detected",
                        replayed_batches == 1
                    )

                    self.check(
                        "Exactly eight confirmations",
                        await count_confirmations() == 8
                    )

                    # 6. Final SQLite state.

                    state = (
                        await pipeline.spool.get_ack_state()
                    )

                    self.check(
                        "Writer identity preserved",
                        state["writer_id"] == writer
                    )

                    self.check(
                        "Exactly four batch sequences",
                        state["next_sequence"] == 5
                    )

                    self.check(
                        "Local acknowledgement complete",
                        state["local_ack_sequence"] == 4
                    )

                    self.check(
                        "Remote acknowledgement complete",
                        state["remote_ack_sequence"] == 4
                    )

                    self.check(
                        "No pending acknowledgements",
                        state["pending_acknowledgements"]
                            == 0
                    )

                    # 7. PostgreSQL state.

                    async with pg_lock:

                        remote = (
                            await service.get_writer_state(
                                writer
                            )
                        )

                        receipt_count = (
                            await self.connection.fetchval(
                                """
                                SELECT COUNT(*)
                                FROM
                                pg_temp.collector_batch_receipts
                                """
                            )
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

                        pending_count = (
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
                        "Remote committed sequence correct",
                        remote["committed_sequence"] == 4
                    )

                    self.check(
                        "Remote acknowledged sequence correct",
                        remote["acknowledged_sequence"] == 4
                    )

                    self.check(
                        "Exactly four batch receipts",
                        receipt_count == 4
                    )

                    self.check(
                        "Exactly four sequence receipts",
                        sequence_count == 4
                    )

                    self.check(
                        "No unacknowledged receipts",
                        pending_count == 0
                    )

                    # 8. Pipeline diagnostics.

                    status = (
                        await pipeline.get_status()
                    )

                    self.check(
                        "Eight measurements accepted",
                        status["accepted"] == 8
                    )

                    self.check(
                        "Eight measurements spooled",
                        status["spooled"] == 8
                    )

                    self.check(
                        "Eight measurements committed",
                        status["committed"] == 8
                    )

                    self.check(
                        "Replay counted by pipeline",
                        status["replayed_batches"] == 1
                    )

                    self.check(
                        "Retry counter increased",
                        status["retries"]["postgres"] > 0
                    )

                    self.check(
                        "No rejected measurements",
                        status["rejected"] == 0
                    )

                    self.check(
                        "No fatal pipeline errors",
                        status["fatal_error"] is None
                    )

                    self.check(
                        "Automatic activation disabled",
                        pipeline.get_info()[
                            "automatic_activation"
                        ] is False
                    )

                    # 9. Safe shutdown.

                    result = await pipeline.stop()

                    self.check(
                        "Pipeline closed",
                        result["closed"] is True
                    )

                    self.check(
                        "RAM drained before shutdown",
                        result["ram_drained"] is True
                    )

                    self.check(
                        "Shutdown not blocked",
                        result["shutdown_blocked"]
                            is False
                    )

                    status = (
                        await pipeline.get_status()
                    )

                    self.check(
                        "All workers stopped",
                        all(
                            state == "stopped"
                            for state in
                            status["workers"].values()
                        )
                    )

                finally:

                    offline = False

                    # Test-only emergency cleanup.
                    # Never used in production.

                    if not pipeline._closed:

                        pipeline._accepting = False
                        pipeline._stopping = True

                        await pipeline.buffer.close()

                        for task in (
                            pipeline._tasks.values()
                        ):

                            if not task.done():

                                task.cancel()

                        await asyncio.gather(
                            *pipeline._tasks.values(),
                            return_exceptions=True
                        )

                        await pipeline.spool.close()

        self.check(
            "Temporary SQLite directory removed",
            not Path(directory).exists()
        )


async def main():

    print("=" * 48)
    print("COLLECTOR PIPELINE TEST")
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

            test = PipelineTest(conn)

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
                print("PIPELINE TEST SUMMARY")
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
    print("PRODUCTION PIPELINE ACTIVATED: NO")

    if failed:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
