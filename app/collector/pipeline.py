# FILE: app/collector/pipeline.py
# VERSION: 1.0.2

import asyncio
import time

from app.collector.base import (
    CollectorStateError,
    CollectorValidationError
)

from app.collector.buffer import (
    CollectorBuffer
)

from app.collector.spool import (
    CollectorSpool,
    SpoolError,
    SpoolIntegrityError,
    SpoolConflictError,
    SpoolClosedError
)

from app.collector.sequence import (
    collector_sequence
)

from app.collector.receipt_cleanup import (
    CollectorReceiptCleanup
)


VERSION = "1.0.2"

RETRY_DELAYS = (1, 2, 5, 10, 30)


class PipelineError(CollectorStateError):
    pass


class CollectorPipeline:

    version = VERSION

    def __init__(
        self,
        spool_path,
        buffer=None,
        spool=None,
        sequence_service=None,
        cleaner=None
    ):

        self.buffer = (
            buffer if buffer is not None
            else CollectorBuffer()
        )

        self.spool = (
            spool if spool is not None
            else CollectorSpool(spool_path)
        )

        self.sequence = (
            sequence_service
            if sequence_service is not None
            else collector_sequence
        )

        self.cleaner = (
            cleaner if cleaner is not None
            else CollectorReceiptCleanup(
                sequence_service=self.sequence
            )
        )

        self._handoff = asyncio.Lock()
        self._lifecycle = asyncio.Lock()

        self._pending_handoff_id = None

        self._tasks = {}

        self._accepting = False
        self._started = False
        self._closed = False
        self._stopping = False
        self._remote_ready = False

        self._fatal_error = None

        self._wake = asyncio.Event()
        self._ack_wake = asyncio.Event()

        self._started_at = None
        self._last_commit = None

        self._accepted = 0
        self._spooled = 0
        self._committed = 0
        self._replayed = 0
        self._rejected = 0

        self._recovered_ram_acks = 0

        self._retries = {
            "spool": 0,
            "postgres": 0,
            "acknowledgement": 0,
            "maintenance": 0
        }

        self._errors = {}
        self._receipt_status = None

    @staticmethod
    def _retry_delay(attempt):

        return RETRY_DELAYS[
            min(
                attempt,
                len(RETRY_DELAYS) - 1
            )
        ]

    @staticmethod
    def _is_fatal(error):

        if isinstance(
            error,
            (
                SpoolIntegrityError,
                SpoolConflictError,
                SpoolClosedError,
                CollectorValidationError
            )
        ):

            return True

        if isinstance(error, SpoolError):

            return False

        return isinstance(
            error,
            CollectorStateError
        )

    def _record_error(self, worker, error):

        self._errors[worker] = (
            type(error).__name__
        )

    def _block(self, worker, error):

        self._record_error(worker, error)

        if self._fatal_error is None:

            self._fatal_error = {
                "worker": worker,
                "error_type": type(error).__name__
            }

        self._accepting = False
        self._remote_ready = False

        self._wake.set()
        self._ack_wake.set()

    async def _wait(self, event, timeout):

        try:

            await asyncio.wait_for(
                event.wait(),
                timeout=timeout
            )

        except asyncio.TimeoutError:

            pass

        finally:

            event.clear()

    async def _supervise(self, name, operation):

        try:

            await operation()

            if (
                not self._stopping
                and not self._closed
                and self._fatal_error is None
            ):

                raise PipelineError(
                    "Worker stopped unexpectedly"
                )

        except asyncio.CancelledError:

            if (
                not self._stopping
                and not self._closed
            ):

                self._block(
                    name,
                    PipelineError(
                        "Worker cancelled unexpectedly"
                    )
                )

            raise

        except Exception as error:

            self._block(name, error)

            raise

    def _launch(self, name, operation):

        task = asyncio.create_task(
            self._supervise(
                name,
                operation
            ),
            name="collector-" + name
        )

        self._tasks[name] = task

        def completed(finished):

            if not finished.cancelled():

                finished.exception()

        task.add_done_callback(completed)

    async def _recover_remote(self):

        async with self._handoff:

            state = await self.spool.get_ack_state()

            result = await self.sequence.verify_recovery(
                state["writer_id"],
                next_sequence=(
                    state["next_sequence"]
                ),
                local_ack_sequence=(
                    state["local_ack_sequence"]
                ),
                remote_ack_sequence=(
                    state["remote_ack_sequence"]
                )
            )

            if result.get("recovery_valid") is not True:

                raise PipelineError(
                    "Remote recovery not verified"
                )

            acknowledged = result[
                "acknowledged_sequence"
            ]

            if acknowledged > state[
                "remote_ack_sequence"
            ]:

                await self.spool.confirm_remote_ack(
                    acknowledged
                )

        if self._fatal_error is not None:

            return

        self._remote_ready = True

        self._ack_wake.set()

    async def start(self):

        async with self._lifecycle:

            if self._closed or self._stopping:

                raise PipelineError(
                    "Pipeline cannot be restarted"
                )

            if self._started:

                return

            await self.spool.initialize()

            integrity = (
                await self.spool.verify_integrity()
            )

            if integrity.get("valid") is not True:

                raise PipelineError(
                    "SQLite integrity not verified"
                )

            self._started_at = time.monotonic()

            self._started = True
            self._accepting = True

            self._launch(
                "spool",
                self._spool_worker
            )

            self._launch(
                "postgres",
                self._postgres_worker
            )

            self._launch(
                "acknowledgement",
                self._ack_worker
            )

            self._launch(
                "maintenance",
                self._maintenance_worker
            )

    async def submit(self, result):

        if (
            not self._accepting
            or self._fatal_error is not None
        ):

            self._rejected += 1

            raise PipelineError(
                "Pipeline is not accepting data"
            )

        try:

            await self.buffer.put(result)

        except Exception:

            self._rejected += 1

            raise

        self._accepted += 1

    @staticmethod
    def _verify_enqueue(batch, result):

        if (
            not isinstance(result, dict)

            or result.get("batch_id")
                != batch.batch_id

            or result.get("measurement_count")
                != batch.count

            or type(result.get("sequence"))
                is not int

            or result["sequence"] < 1
        ):

            raise PipelineError(
                "Invalid SQLite enqueue confirmation"
            )

    @staticmethod
    def _ram_ack_state(
        batch,
        before,
        after
    ):

        pending_id = after[
            "inflight_batch_id"
        ]

        acknowledged = after[
            "acknowledged"
        ]

        acknowledged_batches = after[
            "acknowledged_batches"
        ]

        previous_acknowledged = before[
            "acknowledged"
        ]

        previous_batches = before[
            "acknowledged_batches"
        ]

        # State 1:
        # The original batch still belongs to RAM.
        # No acknowledgement has been applied.

        if (
            pending_id == batch.batch_id

            and acknowledged
                == previous_acknowledged

            and acknowledged_batches
                == previous_batches

            and after["inflight"]
                == batch.count
        ):

            return "pending"

        # State 2:
        # The original batch has been released.
        # Both acknowledgement counters must
        # confirm exactly one completed batch.

        if (
            pending_id is None

            and after["inflight"] == 0

            and acknowledged
                == previous_acknowledged
                    + batch.count

            and acknowledged_batches
                == previous_batches + 1
        ):

            return "released"

        # Any other state violates the
        # single-consumer ownership contract.

        raise PipelineError(
            "RAM acknowledgement state conflict"
        )

    async def _acknowledge_ram(self, batch):

        # Called only after verified durable
        # SQLite enqueue, under handoff lock.

        before = await self.buffer.get_status()

        if (
            before["inflight_batch_id"]
                != batch.batch_id

            or before["inflight"]
                != batch.count
        ):

            raise PipelineError(
                "RAM batch ownership not verified"
            )

        try:

            result = await self.buffer.acknowledge(
                batch.batch_id
            )

        except asyncio.CancelledError:

            # Cancellation is not a normal retry.
            # Preserve the handoff barrier.

            raise

        except Exception:

            after = (
                await self.buffer.get_status()
            )

            state = self._ram_ack_state(
                batch,
                before,
                after
            )

            if state == "released":

                # SQLite already owns the durable
                # batch. RAM released it successfully.
                # Only the response was lost.

                self._recovered_ram_acks += 1

                return

            # The original batch still exists.
            # The outer worker may retry safely.

            raise

        after = await self.buffer.get_status()

        state = self._ram_ack_state(
            batch,
            before,
            after
        )

        if (
            state != "released"

            or type(result) is not int

            or result != batch.count
        ):

            raise PipelineError(
                "Invalid RAM acknowledgement"
            )

    async def _spool_worker(self):

        attempt = 0

        while True:

            batch = await self.buffer.get_batch()

            if batch is None:

                return

            while True:

                try:

                    async with self._handoff:

                        if self._pending_handoff_id is None:

                            self._pending_handoff_id = (
                                batch.batch_id
                            )

                        elif (
                            self._pending_handoff_id
                            != batch.batch_id
                        ):

                            raise PipelineError(
                                "RAM handoff identity conflict"
                            )

                        result = await self.spool.enqueue(
                            batch
                        )

                        self._verify_enqueue(
                            batch,
                            result
                        )

                        # Recover a lost acknowledgement
                        # response without retrying an
                        # already released RAM batch.

                        await self._acknowledge_ram(
                            batch
                        )

                        self._pending_handoff_id = None

                    self._spooled += batch.count

                    self._errors.pop(
                        "spool",
                        None
                    )

                    self._wake.set()

                    attempt = 0

                    break

                except asyncio.CancelledError:

                    raise

                except Exception as error:

                    if self._is_fatal(error):

                        raise

                    self._record_error(
                        "spool",
                        error
                    )

                    self._retries["spool"] += 1

                    await self.buffer.retry(
                        batch.batch_id
                    )

                    self._wake.set()

                    await asyncio.sleep(
                        self._retry_delay(attempt)
                    )

                    attempt += 1

    @staticmethod
    def _verify_commit(batch, result):

        if (
            result.get("durable_commit") is not True

            or result.get("transaction_pending")
                is not False

            or result.get("writer_id")
                != batch.writer_id

            or result.get("sequence")
                != batch.sequence

            or result.get("batch_id")
                != batch.batch_id

            or result.get("payload_hash")
                != batch.payload_hash

            or result.get("measurement_count")
                != batch.measurement_count

            or result.get("total")
                != batch.measurement_count
        ):

            raise PipelineError(
                "Invalid PostgreSQL confirmation"
            )

    async def _postgres_worker(self):

        attempt = 0

        while not self._closed:

            if self._fatal_error is not None:

                return

            try:

                if not self._remote_ready:

                    await self._recover_remote()

                if self._fatal_error is not None:

                    return

                async with self._handoff:

                    batch = await self.spool.peek()

                    if (
                        batch is not None

                        and batch.batch_id
                            == self._pending_handoff_id
                    ):

                        batch = None

                if batch is None:

                    await self._wait(
                        self._wake,
                        1
                    )

                    continue

                if self._fatal_error is not None:

                    return

                result = (
                    await self.sequence.save_batch(
                        batch
                    )
                )

                self._verify_commit(
                    batch,
                    result
                )

                async with self._handoff:

                    if (
                        batch.batch_id
                        == self._pending_handoff_id
                    ):

                        raise PipelineError(
                            "Cannot delete RAM-owned batch"
                        )

                    await self.spool.acknowledge(
                        batch.sequence,
                        batch.batch_id,
                        batch.payload_hash
                    )

                self._committed += (
                    batch.measurement_count
                )

                if result.get("replayed"):

                    self._replayed += 1

                self._last_commit = time.time()

                self._ack_wake.set()

                self._errors.pop(
                    "postgres",
                    None
                )

                attempt = 0

            except asyncio.CancelledError:

                raise

            except Exception as error:

                self._remote_ready = False

                if self._is_fatal(error):

                    raise

                self._record_error(
                    "postgres",
                    error
                )

                self._retries["postgres"] += 1

                await asyncio.sleep(
                    self._retry_delay(attempt)
                )

                attempt += 1

    async def _ack_worker(self):

        attempt = 0

        while not self._closed:

            if self._fatal_error is not None:

                return

            if not self._remote_ready:

                await self._wait(
                    self._ack_wake,
                    1
                )

                continue

            try:

                state = (
                    await self.spool.get_ack_state()
                )

                local = state[
                    "local_ack_sequence"
                ]

                remote = state[
                    "remote_ack_sequence"
                ]

                if local == remote:

                    await self._wait(
                        self._ack_wake,
                        1
                    )

                    continue

                if self._fatal_error is not None:

                    return

                result = (
                    await self.sequence.acknowledge(
                        state["writer_id"],
                        local
                    )
                )

                acknowledged = result.get(
                    "acknowledged_sequence"
                )

                if (
                    result.get("durable_commit")
                        is not True

                    or result.get("writer_id")
                        != state["writer_id"]

                    or type(acknowledged) is not int

                    or acknowledged < local
                ):

                    raise PipelineError(
                        "Invalid remote acknowledgement"
                    )

                async with self._handoff:

                    current = (
                        await self.spool.get_ack_state()
                    )

                    if acknowledged > current[
                        "local_ack_sequence"
                    ]:

                        raise PipelineError(
                            "Remote acknowledgement exceeds local state"
                        )

                    if acknowledged > current[
                        "remote_ack_sequence"
                    ]:

                        await self.spool.confirm_remote_ack(
                            acknowledged
                        )

                self._errors.pop(
                    "acknowledgement",
                    None
                )

                attempt = 0

            except asyncio.CancelledError:

                raise

            except Exception as error:

                if self._is_fatal(error):

                    raise

                self._record_error(
                    "acknowledgement",
                    error
                )

                self._retries[
                    "acknowledgement"
                ] += 1

                await asyncio.sleep(
                    self._retry_delay(attempt)
                )

                attempt += 1

    async def _maintenance_worker(self):

        while not self._closed:

            await asyncio.sleep(
                self.cleaner.interval_seconds
            )

            if (
                self._fatal_error is not None
                or not self._remote_ready
            ):

                continue

            try:

                await self.cleaner.cleanup_once()

                self._receipt_status = (
                    await self.cleaner.get_status()
                )

                self._errors.pop(
                    "maintenance",
                    None
                )

            except asyncio.CancelledError:

                raise

            except Exception as error:

                self._record_error(
                    "maintenance",
                    error
                )

                self._retries[
                    "maintenance"
                ] += 1

    async def get_status(self):

        ram = await self.buffer.get_status()

        sqlite = (
            None
            if self._closed
            else await self.spool.get_status()
        )

        elapsed = (
            max(
                0.001,
                time.monotonic()
                - self._started_at
            )
            if self._started_at is not None
            else 1
        )

        return {
            "version": self.version,

            "started": self._started,
            "accepting": self._accepting,
            "stopping": self._stopping,
            "closed": self._closed,

            "remote_ready":
                self._remote_ready,

            "fatal_error":
                self._fatal_error,

            "handoff_pending": (
                self._pending_handoff_id
                is not None
            ),

            "pending_handoff_id":
                self._pending_handoff_id,

            "ram": ram,
            "sqlite": sqlite,

            "workers": {
                name: (
                    "stopped"
                    if task.done()
                    else "running"
                )
                for name, task
                in self._tasks.items()
            },

            "accepted": self._accepted,
            "spooled": self._spooled,
            "committed": self._committed,
            "replayed_batches": self._replayed,
            "rejected": self._rejected,

            "recovered_ram_acknowledgements":
                self._recovered_ram_acks,

            "admission_rate": (
                self._accepted / elapsed
            ),

            "commit_rate": (
                self._committed / elapsed
            ),

            "last_commit_unix":
                self._last_commit,

            "retries":
                dict(self._retries),

            "errors":
                dict(self._errors),

            "receipts":
                self._receipt_status
        }

    async def stop(self, timeout=30):

        async with self._lifecycle:

            if self._closed:

                return {
                    "closed": True
                }

            self._accepting = False
            self._stopping = True

            await self.buffer.close()

            self._wake.set()
            self._ack_wake.set()

            worker = self._tasks.get(
                "spool"
            )

            if worker is not None:

                # asyncio.wait does not propagate
                # cancellation of the observed worker.
                #
                # A timeout does not cancel the worker.
                #
                # Cancellation of stop() itself still
                # propagates to its caller.

                await asyncio.wait(
                    {worker},
                    timeout=timeout
                )

            ram = await self.buffer.get_status()

            if (
                not ram["empty"]

                or self._pending_handoff_id
                    is not None
            ):

                return {
                    "closed": False,

                    "ram_drained": False,

                    "shutdown_blocked": True,

                    "pending_handoff_id":
                        self._pending_handoff_id,

                    "ram": ram
                }

            self._closed = True

            for task in self._tasks.values():

                if not task.done():

                    task.cancel()

            await asyncio.gather(
                *self._tasks.values(),
                return_exceptions=True
            )

            pending = (
                await self.spool.get_ack_state()
            )

            await self.spool.close()

            self._remote_ready = False

            return {
                "closed": True,

                "ram_drained": True,

                "shutdown_blocked": False,

                "sqlite_state": pending
            }

    def get_info(self):

        return {
            "version": self.version,

            "ram_to_sqlite_barrier": True,

            "handoff_uuid_protection": True,

            "handoff_protection_across_retries": True,

            "older_batches_can_drain": True,

            "ram_acknowledgement_recovery": True,

            "ram_acknowledgement_counter_validation": True,

            "cancelled_worker_shutdown_handling": True,

            "sequential_postgres_writer": True,

            "durable_commit_validation": True,

            "cumulative_acknowledgement": True,

            "retry_delays": list(RETRY_DELAYS),

            "receipt_maintenance": True,

            "automatic_activation": False,

            "experimental": True,

            "legacy_poller_modified": False
        }
