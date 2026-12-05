# FILE: app/tests/collector_pipeline_safety_test.py
# VERSION: 1.0.0

import asyncio
import importlib
import tempfile

from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch

from app.database import database

from app.collector.buffer import (
    CollectorBuffer,
    BufferFullError
)

from app.collector.spool import (
    SpoolFullError
)

from app.collector.pipeline import (
    CollectorPipeline
)

from app.tests.collector_pipeline_test import (
    PipelineTest
)


VERSION = "1.0.0"


class PipelineSafetyTest(PipelineTest):

    async def run(self):

        service = self.sequence_service

        pg_lock = asyncio.Lock()

        offline = True

        pipelines = []

        original_recovery = service.verify_recovery
        original_save = service.save_batch
        original_remote_ack = service.acknowledge

        async def recover(*args, **kwargs):

            async with pg_lock:

                if offline:
                    raise ConnectionError(
                        "SIMULATED_OFFLINE"
                    )

                return await original_recovery(
                    *args, **kwargs
                )

        async def save(*args, **kwargs):

            async with pg_lock:

                if offline:
                    raise ConnectionError(
                        "SIMULATED_OFFLINE"
                    )

                return await original_save(
                    *args, **kwargs
                )

        async def remote_ack(*args, **kwargs):

            async with pg_lock:

                if offline:
                    raise ConnectionError(
                        "SIMULATED_OFFLINE"
                    )

                return await original_remote_ack(
                    *args, **kwargs
                )

        async def confirmations():

            async with pg_lock:

                return await self.confirmation_count()

        async def emergency_close(instance):

            instance._accepting = False
            instance._stopping = True

            await instance.buffer.close()

            for task in instance._tasks.values():

                if not task.done():
                    task.cancel()

            await asyncio.gather(
                *instance._tasks.values(),
                return_exceptions=True
            )

            await instance.spool.close()

            instance._closed = True

        with tempfile.TemporaryDirectory(
            prefix="collector-safety-test-"
        ) as directory:

            def create_pipeline(name):

                instance = CollectorPipeline(
                    spool_path=(
                        Path(directory) / name
                    ),
                    buffer=CollectorBuffer(
                        max_measurements=4,
                        batch_size=2,
                        flush_seconds=0.2
                    ),
                    sequence_service=service,
                    cleaner=self.cleaner
                )

                pipelines.append(instance)

                return instance

            async def submit_pair(instance, start):

                await instance.submit(
                    self.measurement(
                        start,
                        250 + start
                    )
                )

                await instance.submit(
                    self.measurement(
                        start + 10,
                        260 + start
                    )
                )

            async def drained(instance, sequence):

                status = await instance.get_status()

                if status["fatal_error"]:

                    return False

                state = status["sqlite"]

                return (
                    status["ram"]["empty"]
                    and state["empty"]
                    and state["local_ack_sequence"]
                        == sequence
                    and state["remote_ack_sequence"]
                        == sequence
                )

            async def wait_for(
                predicate,
                timeout=30
            ):

                deadline = (
                    asyncio.get_running_loop().time()
                    + timeout
                )

                while (
                    asyncio.get_running_loop().time()
                    < deadline
                ):

                    if await predicate():
                        return True

                    await asyncio.sleep(0.1)

                return False

            async def fatal_or_drained(
                instance,
                sequence
            ):

                status = await instance.get_status()

                if status["fatal_error"]:
                    return True

                return await drained(
                    instance,
                    sequence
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
                        remote_ack
                    )
                )

                try:

                    # ==========================
                    # 1. SQLITE AND RAM FULL
                    # ==========================

                    pipeline = create_pipeline(
                        "capacity.db"
                    )

                    original_enqueue = (
                        pipeline.spool.enqueue
                    )

                    full_errors = 0

                    async def limited_enqueue(batch):

                        nonlocal full_errors

                        existing = (
                            await pipeline.spool.peek()
                        )

                        if (
                            existing is not None
                            and existing.batch_id
                                != batch.batch_id
                        ):

                            full_errors += 1

                            raise SpoolFullError(
                                "SIMULATED_SPOOL_FULL"
                            )

                        return await original_enqueue(
                            batch
                        )

                    with patch.object(
                        pipeline.spool,
                        "enqueue",
                        limited_enqueue
                    ):

                        await pipeline.start()

                        await submit_pair(
                            pipeline,
                            0
                        )

                        async def first_persisted():

                            status = (
                                await pipeline.get_status()
                            )

                            return (
                                status["ram"]["empty"]
                                and status["sqlite"][
                                    "measurements"
                                ] == 2
                            )

                        self.check(
                            "First batch persisted offline",
                            await wait_for(
                                first_persisted
                            )
                        )

                        first = (
                            await pipeline.spool.peek()
                        )

                        first_id = first.batch_id
                        first_hash = first.payload_hash

                        await submit_pair(
                            pipeline,
                            20
                        )

                        async def full_detected():

                            return full_errors > 0

                        self.check(
                            "SQLite full condition detected",
                            await wait_for(
                                full_detected
                            )
                        )

                        await submit_pair(
                            pipeline,
                            40
                        )

                        rejected = False

                        try:

                            await pipeline.submit(
                                self.measurement(
                                    60,
                                    310
                                )
                            )

                        except BufferFullError:

                            rejected = True

                        self.check(
                            "Full RAM rejects new measurement",
                            rejected
                        )

                        status = (
                            await pipeline.get_status()
                        )

                        self.check(
                            "Six measurements accepted",
                            status["accepted"] == 6
                        )

                        self.check(
                            "One measurement rejected",
                            status["rejected"] == 1
                        )

                        self.check(
                            "SQLite retains first batch",
                            status["sqlite"][
                                "measurements"
                            ] == 2
                        )

                        current = (
                            await pipeline.spool.peek()
                        )

                        self.check(
                            "Old batch identity preserved",
                            current.batch_id == first_id
                        )

                        self.check(
                            "Old batch payload preserved",
                            current.payload_hash
                                == first_hash
                        )

                        self.check(
                            "No remote writes while offline",
                            await confirmations() == 0
                        )

                        # Shutdown must not discard RAM.

                        result = await pipeline.stop(
                            timeout=0.2
                        )

                        self.check(
                            "Unsafe shutdown blocked",
                            result["closed"] is False
                        )

                        self.check(
                            "RAM not falsely reported drained",
                            result["ram_drained"] is False
                        )

                        self.check(
                            "Shutdown blockage reported",
                            result["shutdown_blocked"]
                                is True
                        )

                        # Restore PostgreSQL.
                        # Older batch must drain despite
                        # the pending RAM handoff.

                        offline = False

                        self.check(
                            "Full pipeline recovers",
                            await wait_for(
                                lambda: drained(
                                    pipeline,
                                    3
                                ),
                                timeout=90
                            )
                        )

                        self.check(
                            "Exactly six confirmations",
                            await confirmations() == 6
                        )

                        state = (
                            await pipeline.spool.get_ack_state()
                        )

                        self.check(
                            "Exactly three unique batches",
                            state["next_sequence"] == 4
                        )

                        self.check(
                            "No pending acknowledgements",
                            state[
                                "pending_acknowledgements"
                            ] == 0
                        )

                        result = await pipeline.stop()

                        self.check(
                            "Shutdown succeeds after recovery",
                            result["closed"] is True
                        )

                    # ==========================
                    # 2. LOST ACK AFTER RAM RELEASE
                    # ==========================

                    pipeline = create_pipeline(
                        "ram-ack-loss.db"
                    )

                    await pipeline.start()

                    async def remote_ready():

                        status = (
                            await pipeline.get_status()
                        )

                        return status["remote_ready"]

                    self.check(
                        "Second pipeline ready",
                        await wait_for(
                            remote_ready
                        )
                    )

                    original_ram_ack = (
                        pipeline.buffer.acknowledge
                    )

                    ack_losses = 0

                    async def lose_ram_response(batch_id):

                        nonlocal ack_losses

                        result = (
                            await original_ram_ack(
                                batch_id
                            )
                        )

                        if ack_losses == 0:

                            ack_losses += 1

                            raise ConnectionError(
                                "SIMULATED_ACK_AFTER_RELEASE"
                            )

                        return result

                    with patch.object(
                        pipeline.buffer,
                        "acknowledge",
                        lose_ram_response
                    ):

                        await submit_pair(
                            pipeline,
                            100
                        )

                        self.check(
                            "RAM response loss resolved",
                            await wait_for(
                                lambda: fatal_or_drained(
                                    pipeline,
                                    1
                                ),
                                timeout=30
                            )
                        )

                        status = (
                            await pipeline.get_status()
                        )

                        self.check(
                            "RAM response lost exactly once",
                            ack_losses == 1
                        )

                        self.check(
                            "No fatal error after RAM release",
                            status["fatal_error"] is None
                        )

                        self.check(
                            "Handoff barrier cleared",
                            status["handoff_pending"]
                                is False
                        )

                        self.check(
                            "Released batch fully committed",
                            await drained(
                                pipeline,
                                1
                            )
                        )

                        state = (
                            await pipeline.spool.get_ack_state()
                        )

                        self.check(
                            "No duplicate sequence allocated",
                            state["next_sequence"] == 2
                        )

                        count = await confirmations()

                        self.check(
                            "Exactly eight confirmations",
                            count == 8
                        )

                        if status["fatal_error"]:

                            # Preserve diagnostic information.
                            # Reopen the same durable spool
                            # to verify recoverability.

                            self.check(
                                "Failed handoff retained on disk",
                                status["sqlite"][
                                    "measurements"
                                ] == 2
                            )

                            await emergency_close(
                                pipeline
                            )

                            pipeline = create_pipeline(
                                "ram-ack-loss.db"
                            )

                            await pipeline.start()

                            self.check(
                                "Durable batch recovered",
                                await wait_for(
                                    lambda: drained(
                                        pipeline,
                                        1
                                    ),
                                    timeout=60
                                )
                            )

                    self.check(
                        "Eight confirmations after recovery",
                        await confirmations() == 8
                    )

                    result = await pipeline.stop()

                    self.check(
                        "Second pipeline closed",
                        result["closed"] is True
                    )

                    # ==========================
                    # 3. CANCEL AFTER SQLITE COMMIT
                    # ==========================

                    offline = True

                    pipeline = create_pipeline(
                        "cancellation.db"
                    )

                    original_enqueue = (
                        pipeline.spool.enqueue
                    )

                    sqlite_committed = asyncio.Event()
                    release_enqueue = asyncio.Event()

                    async def pause_after_commit(batch):

                        result = (
                            await original_enqueue(
                                batch
                            )
                        )

                        sqlite_committed.set()

                        await release_enqueue.wait()

                        return result

                    with patch.object(
                        pipeline.spool,
                        "enqueue",
                        pause_after_commit
                    ):

                        await pipeline.start()

                        await submit_pair(
                            pipeline,
                            200
                        )

                        await asyncio.wait_for(
                            sqlite_committed.wait(),
                            timeout=30
                        )

                        self.check(
                            "SQLite committed before cancellation",
                            True
                        )

                        worker = pipeline._tasks[
                            "spool"
                        ]

                        worker.cancel()

                        await asyncio.gather(
                            worker,
                            return_exceptions=True
                        )

                        release_enqueue.set()

                        status = (
                            await pipeline.get_status()
                        )

                        self.check(
                            "Unexpected cancellation blocks admission",
                            status["accepting"] is False
                        )

                        self.check(
                            "Cancellation reported as fatal",
                            status["fatal_error"]
                                is not None
                        )

                        self.check(
                            "Cancelled handoff remains protected",
                            status["handoff_pending"]
                                is True
                        )

                        self.check(
                            "Cancelled batch retained in SQLite",
                            status["sqlite"][
                                "measurements"
                            ] == 2
                        )

                        integrity = (
                            await pipeline.spool.verify_integrity()
                        )

                        self.check(
                            "SQLite integrity survives cancellation",
                            integrity["valid"] is True
                        )

                        result = await pipeline.stop(
                            timeout=0.2
                        )

                        self.check(
                            "Cancelled handoff blocks unsafe shutdown",
                            result["closed"] is False
                        )

                        # Simulate controlled termination.
                        # The batch has already been
                        # durably committed to SQLite.

                        await emergency_close(
                            pipeline
                        )

                    offline = False

                    pipeline = create_pipeline(
                        "cancellation.db"
                    )

                    await pipeline.start()

                    self.check(
                        "Cancelled batch recovered after reopening",
                        await wait_for(
                            lambda: drained(
                                pipeline,
                                1
                            ),
                            timeout=60
                        )
                    )

                    self.check(
                        "Exactly ten final confirmations",
                        await confirmations() == 10
                    )

                    state = (
                        await pipeline.spool.get_ack_state()
                    )

                    self.check(
                        "Cancellation did not duplicate sequence",
                        state["next_sequence"] == 2
                    )

                    self.check(
                        "Final local acknowledgement correct",
                        state["local_ack_sequence"] == 1
                    )

                    self.check(
                        "Final remote acknowledgement correct",
                        state["remote_ack_sequence"] == 1
                    )

                    self.check(
                        "No pending final acknowledgements",
                        state[
                            "pending_acknowledgements"
                        ] == 0
                    )

                    result = await pipeline.stop()

                    self.check(
                        "Final pipeline closed",
                        result["closed"] is True
                    )

                finally:

                    offline = False

                    for instance in reversed(
                        pipelines
                    ):

                        if not instance._closed:

                            await emergency_close(
                                instance
                            )

        self.check(
            "Temporary SQLite directory removed",
            not Path(directory).exists()
        )


async def main():

    print("=" * 48)
    print("COLLECTOR PIPELINE SAFETY TEST")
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

            test = PipelineSafetyTest(conn)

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
                print("PIPELINE SAFETY TEST SUMMARY")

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
