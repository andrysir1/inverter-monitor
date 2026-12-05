
# FILE: app/collector/pipeline.py
# VERSION: 1.0.0

import asyncio
import time

from app.collector.base import (
    CollectorStateError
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

from app.collector.base import (
    CollectorValidationError
)


VERSION = "1.0.0"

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

        # Do not expose credentials or raw SQL.

        self._errors[worker] = (
            type(error).__name__
        )

    def _block(self, worker, error):

        self._record_error(worker, error)

        self._fatal_error = {
            "worker": worker,
            "error_type": type(error).__name__
        }

        self._accepting = False
        self._remote_ready = False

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
            ):

                raise PipelineError(
                    "Worker stopped unexpectedly"
                )

        except asyncio.CancelledError:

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

        # Retrieve exceptions to avoid silent
        # unhandled-task warnings.

        def completed(finished):

            if not finished.cancelled():

                finished.exception()

        task.add_done_callback(completed)

    async def _recover_remote(self):

        # Serialize recovery with local state
        # changes, not with ordinary RAM admission.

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

            # Caller retains ownership of data
            # rejected by the RAM buffer.

            raise

        self._accepted += 1

    async def _spool_worker(self):

        attempt = 0

        while True:

            batch = await self.buffer.get_batch()

            if batch is None:

                return

            while True:

                try:

                    # Mandatory handoff barrier.
                    #
                    # PostgreSQL worker cannot obtain
                    # a newly queued batch until RAM
                    # acknowledgement is completed.

                    async with self._handoff:

                        await self.spool.enqueue(
                            batch
                        )

                        await self.buffer.acknowledge(
                            batch.batch_id
                        )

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

                async with self._handoff:

                    batch = await self.spool.peek()

                if batch is None:

                    await self._wait(
                        self._wake,
                        1
                    )

                    continue

                # Do not hold the handoff barrier
                # while waiting for PostgreSQL.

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

                try:

                    await asyncio.wait_for(
                        asyncio.shield(worker),
                        timeout=timeout
                    )

                except asyncio.TimeoutError:

                    pass

                except Exception:

                    pass

            ram = await self.buffer.get_status()

            if not ram["empty"]:

                # Preserve live workers and RAM.
                # Caller may retry shutdown later.
                # Never report successful shutdown
                # while RAM still owns data.

                return {
                    "closed": False,

                    "ram_drained": False,

                    "shutdown_blocked": True,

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

            "sequential_postgres_writer": True,

            "durable_commit_validation": True,

            "cumulative_acknowledgement": True,

            "retry_delays": list(RETRY_DELAYS),

            "receipt_maintenance": True,

            "automatic_activation": False,

            "experimental": True,

            "legacy_poller_modified": False
        }
