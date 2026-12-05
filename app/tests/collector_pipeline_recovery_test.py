# FILE: app/tests/collector_pipeline_recovery_test.py
# VERSION: 1.0.0

import asyncio
import importlib
import tempfile

from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch

from app.database import database
from app.collector.buffer import CollectorBuffer
from app.collector.pipeline import CollectorPipeline
from app.collector.sequence import SequenceConflictError

from app.tests.collector_pipeline_test import (
    PipelineTest
)

VERSION = "1.0.0"


class PipelineRecoveryTest(PipelineTest):

    async def run(self):

        service = self.sequence_service
        pg_lock = asyncio.Lock()

        offline = False
        conflict = False
        lose_remote_ack = False

        remote_ack_losses = 0
        ram_ack_losses = 0

        original_recovery = service.verify_recovery
        original_save = service.save_batch
        original_ack = service.acknowledge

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

                if conflict:
                    raise SequenceConflictError(
                        "SIMULATED_SEQUENCE_CONFLICT"
                    )

                return await original_save(
                    *args, **kwargs
                )

        async def acknowledge(*args, **kwargs):

            nonlocal lose_remote_ack
            nonlocal remote_ack_losses

            async with pg_lock:

                if offline:
                    raise ConnectionError(
                        "SIMULATED_OFFLINE"
                    )

                result = await original_ack(
                    *args, **kwargs
                )

                if lose_remote_ack:

                    lose_remote_ack = False
                    remote_ack_losses += 1

                    raise ConnectionError(
                        "SIMULATED_LOST_REMOTE_ACK"
                    )

                return result

        async def confirmations():

            async with pg_lock:

                return await self.confirmation_count()

        pipelines = []

        with tempfile.TemporaryDirectory(
            prefix="collector-recovery-test-"
        ) as directory:

            path = Path(directory) / "spool.db"

            def create_pipeline():

                instance = CollectorPipeline(
                    spool_path=path,
                    buffer=CollectorBuffer(
                        batch_size=2,
                        flush_seconds=0.2
                    ),
                    sequence_service=service,
                    cleaner=self.cleaner
                )

                pipelines.append(instance)

                return instance

            pipeline = create_pipeline()

            async def submit_pair(start):

                await pipeline.submit(
                    self.measurement(
                        start,
                        250 + start
                    )
                )

                await pipeline.submit(
                    self.measurement(
                        start + 10,
                        260 + start
                    )
                )

            async def ready():

                status = await pipeline.get_status()

                return status["remote_ready"]

            async def drained(sequence):

                status = await pipeline.get_status()

                if status["fatal_error"]:

                    raise RuntimeError(
                        str(status["fatal_error"])
                    )

                state = status["sqlite"]

                return (
                    state["empty"]
                    and state["local_ack_sequence"]
                        == sequence
                    and state["remote_ack_sequence"]
                        == sequence
                )

            async def queued(count):

                status = await pipeline.get_status()

                return (
                    status["sqlite"]["measurements"]
                        == count
                    and status["ram"]["empty"]
                )

            async def fatal_detected():

                status = await pipeline.get_status()

                return status["fatal_error"] is not None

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

                    # 1. Start pipeline.

                    await pipeline.start()

                    await self.wait_until(
                        "Initial recovery successful",
                        ready
                    )

                    state = (
                        await pipeline.spool.get_ack_state()
                    )

                    writer = state["writer_id"]

                    # 2. Lost RAM acknowledgement
                    # after successful SQLite enqueue.

                    original_ram_ack = (
                        pipeline.buffer.acknowledge
                    )

                    first_ack = True

                    failure_seen = asyncio.Event()
                    retry_entered = asyncio.Event()
                    allow_retry = asyncio.Event()

                    async def ram_ack(batch_id):

                        nonlocal first_ack
                        nonlocal ram_ack_losses

                        if first_ack:

                            first_ack = False
                            ram_ack_losses += 1

                            failure_seen.set()

                            raise ConnectionError(
                                "SIMULATED_RAM_ACK_LOSS"
                            )

                        retry_entered.set()

                        await allow_retry.wait()

                        return await original_ram_ack(
                            batch_id
                        )

                    with patch.object(
                        pipeline.buffer,
                        "acknowledge",
                        ram_ack
                    ):

                        try:

                            await submit_pair(0)

                            await asyncio.wait_for(
                                failure_seen.wait(),
                                timeout=30
                            )

                            self.check(
                                "RAM acknowledgement loss simulated",
                                ram_ack_losses == 1
                            )

                            await asyncio.wait_for(
                                retry_entered.wait(),
                                timeout=30
                            )

                            self.check(
                                "RAM handoff retry entered",
                                True
                            )

                            # PostgreSQL must not save
                            # this batch while RAM
                            # still owns it.

                            await asyncio.sleep(0.5)

                            self.check(
                                "Unconfirmed RAM batch not committed",
                                await confirmations() == 0
                            )

                        finally:

                            allow_retry.set()

                        await self.wait_until(
                            "RAM handoff recovered",
                            lambda: drained(1),
                            timeout=60
                        )

                    state = (
                        await pipeline.spool.get_ack_state()
                    )

                    self.check(
                        "RAM retry did not allocate new sequence",
                        state["next_sequence"] == 2
                    )

                    self.check(
                        "RAM retry preserved two confirmations",
                        await confirmations() == 2
                    )

                    # 3. Lost PostgreSQL acknowledgement
                    # response after durable remote ack.

                    lose_remote_ack = True

                    await submit_pair(20)

                    await self.wait_until(
                        "Remote acknowledgement recovered",
                        lambda: drained(2),
                        timeout=60
                    )

                    self.check(
                        "Remote acknowledgement lost once",
                        remote_ack_losses == 1
                    )

                    self.check(
                        "Remote acknowledgement retry preserved data",
                        await confirmations() == 4
                    )

                    # 4. PostgreSQL unavailable.

                    offline = True

                    await submit_pair(40)
                    await submit_pair(60)

                    await self.wait_until(
                        "Offline queue persisted",
                        lambda: queued(4)
                    )

                    state_before = (
                        await pipeline.spool.get_ack_state()
                    )

                    self.check(
                        "Offline next sequence correct",
                        state_before["next_sequence"] == 5
                    )

                    self.check(
                        "Offline measurements not committed",
                        await confirmations() == 4
                    )

                    # 5. Stop with durable offline queue.

                    result = await pipeline.stop()

                    self.check(
                        "Offline shutdown completed",
                        result["closed"] is True
                    )

                    self.check(
                        "Offline shutdown drained RAM",
                        result["ram_drained"] is True
                    )

                    self.check(
                        "SQLite file retained",
                        path.exists()
                    )

                    # 6. Reopen the same SQLite file.

                    pipeline = create_pipeline()

                    await pipeline.start()

                    restored = (
                        await pipeline.spool.get_ack_state()
                    )

                    self.check(
                        "Writer identity survives reopening",
                        restored["writer_id"] == writer
                    )

                    self.check(
                        "All sequence state survives reopening",
                        restored == state_before
                    )

                    integrity = (
                        await pipeline.spool.verify_integrity()
                    )

                    self.check(
                        "Reopened SQLite integrity valid",
                        integrity["valid"] is True
                    )

                    self.check(
                        "Two pending batches recovered",
                        integrity["batches_verified"] == 2
                    )

                    self.check(
                        "Four pending measurements recovered",
                        integrity["measurements_verified"] == 4
                    )

                    # 7. Restore PostgreSQL.

                    offline = False

                    await self.wait_until(
                        "Reopened queue fully acknowledged",
                        lambda: drained(4),
                        timeout=60
                    )

                    self.check(
                        "Eight confirmations after reopening",
                        await confirmations() == 8
                    )

                    # 8. Simulated sequence conflict.

                    conflict = True

                    await submit_pair(80)

                    await self.wait_until(
                        "Sequence conflict blocks pipeline",
                        fatal_detected
                    )

                    status = await pipeline.get_status()

                    self.check(
                        "Admission disabled after conflict",
                        status["accepting"] is False
                    )

                    self.check(
                        "Remote writer blocked after conflict",
                        status["remote_ready"] is False
                    )

                    self.check(
                        "Conflict identified correctly",
                        status["fatal_error"]["error_type"]
                            == "SequenceConflictError"
                    )

                    self.check(
                        "Conflicting batch retained in SQLite",
                        status["sqlite"]["measurements"] == 2
                    )

                    self.check(
                        "Conflict did not change measurements",
                        await confirmations() == 8
                    )

                    rejected = False

                    try:

                        await pipeline.submit(
                            self.measurement(100, 350)
                        )

                    except Exception:

                        rejected = True

                    self.check(
                        "New admission rejected after conflict",
                        rejected
                    )

                    # 9. Stop blocked pipeline.

                    result = await pipeline.stop()

                    self.check(
                        "Blocked pipeline closes safely",
                        result["closed"] is True
                    )

                    # 10. Remove simulated conflict
                    # and reopen for controlled recovery.

                    conflict = False

                    pipeline = create_pipeline()

                    await pipeline.start()

                    await self.wait_until(
                        "Controlled recovery successful",
                        lambda: drained(5),
                        timeout=60
                    )

                    self.check(
                        "Exactly ten final confirmations",
                        await confirmations() == 10
                    )

                    state = (
                        await pipeline.spool.get_ack_state()
                    )

                    self.check(
                        "Final writer identity unchanged",
                        state["writer_id"] == writer
                    )

                    self.check(
                        "Exactly five unique sequences",
                        state["next_sequence"] == 6
                    )

                    self.check(
                        "Final local acknowledgement correct",
                        state["local_ack_sequence"] == 5
                    )

                    self.check(
                        "Final remote acknowledgement correct",
                        state["remote_ack_sequence"] == 5
                    )

                    self.check(
                        "No pending acknowledgements",
                        state["pending_acknowledgements"] == 0
                    )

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

                    self.check(
                        "Remote committed sequence correct",
                        remote["committed_sequence"] == 5
                    )

                    self.check(
                        "Remote acknowledged sequence correct",
                        remote["acknowledged_sequence"] == 5
                    )

                    self.check(
                        "Exactly five batch receipts",
                        receipt_count == 5
                    )

                    self.check(
                        "Exactly five sequence receipts",
                        sequence_count == 5
                    )

                    result = await pipeline.stop()

                    self.check(
                        "Final shutdown successful",
                        result["closed"] is True
                    )

                finally:

                    offline = False
                    conflict = False

                    for instance in reversed(pipelines):

                        if not instance._closed:

                            await emergency_close(instance)

        self.check(
            "Temporary SQLite directory removed",
            not Path(directory).exists()
        )


async def main():

    print("=" * 48)
    print("COLLECTOR PIPELINE RECOVERY TEST")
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

            test = PipelineRecoveryTest(conn)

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
                print("PIPELINE RECOVERY TEST SUMMARY")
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
