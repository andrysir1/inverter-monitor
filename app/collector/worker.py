import asyncio
import time
import logging

from typing import Optional

from app.collector.base import (
    PollJob,
    PollResult,
    CollectorValidationError,
    CollectorStateError,
    validate_identifier
)

from app.collector.scheduler import (
    CollectorScheduler
)

from app.devices.base import (
    DeviceMeasurement
)

from app.devices.manager import (
    device_manager
)


logger = logging.getLogger(
    "collector.worker"
)


class CollectorWorker:

    version = "1.0.0"

    def __init__(
        self,
        worker_id: str,
        scheduler: CollectorScheduler,
        manager=None,
        storage=None
    ):

        self.worker_id = validate_identifier(
            worker_id
        )

        if not isinstance(
            scheduler,
            CollectorScheduler
        ):

            raise CollectorValidationError(
                "Invalid worker scheduler"
            )

        self.scheduler = scheduler

        self.manager = (
            manager if manager is not None
            else device_manager
        )

        if not callable(
            getattr(
                self.manager,
                "read_device",
                None
            )
        ):

            raise CollectorValidationError(
                "Invalid device manager"
            )

        self.storage = storage

        if (
            storage is not None
            and not callable(
                getattr(
                    storage,
                    "save_result",
                    None
                )
            )
        ):

            raise CollectorValidationError(
                "Invalid collector storage"
            )

        self._task: Optional[
            asyncio.Task
        ] = None

        self._running = False

        self._stopping = False

        self._current_job = None

        self._completed_jobs = 0

        self._successful_jobs = 0

        self._failed_jobs = 0

        self._cancelled_jobs = 0

        self._storage_errors = 0

        self._last_error = None

    @staticmethod
    def _error_type(error):

        name = type(error).__name__

        if (
            not name
            or len(name) > 256
        ):

            return "UnknownError"

        return name

    @staticmethod
    def _elapsed_ms(started):

        return round(

            (
                time.monotonic()
                - started
            ) * 1000,

            3
        )

    async def execute(self, job):

        if not isinstance(job, PollJob):

            raise CollectorValidationError(
                "Invalid worker job"
            )

        started = time.monotonic()

        try:

            target = await (
                self.scheduler.get_target(
                    job.key
                )
            )

            if not target.enabled:

                raise CollectorStateError(
                    "Poll target disabled"
                )

            measurement = await asyncio.wait_for(

                self.manager.read_device(

                    job.key.user_id,

                    job.key.device_id
                ),

                timeout=(
                    self.scheduler.policy
                    .request_timeout
                )
            )

            if not isinstance(
                measurement,
                DeviceMeasurement
            ):

                raise CollectorValidationError(
                    "Invalid device measurement"
                )

            if (
                measurement.user_id
                != job.key.user_id
            ):

                raise CollectorValidationError(
                    "Measurement owner mismatch"
                )

            if (
                measurement.device_id
                != job.key.device_id
            ):

                raise CollectorValidationError(
                    "Measurement device mismatch"
                )

            if (
                target.profile_id is not None

                and measurement.profile_id
                != target.profile_id
            ):

                raise CollectorValidationError(
                    "Measurement profile mismatch"
                )

            if (
                target.protocol_id is not None

                and measurement.protocol_id
                != target.protocol_id
            ):

                raise CollectorValidationError(
                    "Measurement protocol mismatch"
                )

            if (
                not isinstance(
                    measurement.values,
                    dict
                )

                or not measurement.values
            ):

                raise CollectorValidationError(
                    "Empty measurement"
                )

            response_ms = (
                measurement.response_ms
            )

            if response_ms is None:

                response_ms = (
                    self._elapsed_ms(started)
                )

            return PollResult(

                key=job.key,

                success=True,

                measured_at=(
                    measurement.measured_at
                ),

                values=dict(
                    measurement.values
                ),

                response_ms=response_ms
            )

        except asyncio.CancelledError:

            raise

        except asyncio.TimeoutError:

            return PollResult(

                key=job.key,

                success=False,

                response_ms=(
                    self._elapsed_ms(started)
                ),

                error_type="PollTimeout"
            )

        except Exception as error:

            return PollResult(

                key=job.key,

                success=False,

                response_ms=(
                    self._elapsed_ms(started)
                ),

                error_type=(
                    self._error_type(error)
                )
            )

    async def _save_result(
        self,
        result
    ):

        if (
            not result.success
            or self.storage is None
        ):

            return None

        try:

            outcome = await (
                self.storage.save_result(
                    result
                )
            )

            if outcome not in (
                "saved",
                "unchanged"
            ):

                raise CollectorStateError(
                    "Invalid storage outcome"
                )

        except asyncio.CancelledError:

            raise

        except Exception as error:

            self._storage_errors += 1

            self._last_error = (
                self._error_type(error)
            )

            logger.warning(

                "Collector storage error: %s",

                self._last_error
            )

            outcome = "error"

        await self.scheduler.record_storage(

            result.key,

            outcome
        )

        return outcome

    async def _process_job(
        self,
        job
    ):

        self._current_job = job

        completed = False

        try:

            result = await self.execute(
                job
            )

            if result.success:

                await self._save_result(
                    result
                )

            await self.scheduler.complete(

                job,

                result
            )

            completed = True

            self._completed_jobs += 1

            if result.success:

                self._successful_jobs += 1

            else:

                self._failed_jobs += 1

                self._last_error = (
                    result.error_type
                )

                logger.warning(

                    "Collector poll failed: %s",

                    result.error_type
                )

        except asyncio.CancelledError:

            self._cancelled_jobs += 1

            raise

        except Exception as error:

            self._last_error = (
                self._error_type(error)
            )

            logger.error(

                "Collector job error: %s",

                self._last_error
            )

        finally:

            try:

                if not completed:

                    await self.scheduler.abandon(
                        job
                    )

            finally:

                self._current_job = None

    async def run(self):

        self._running = True

        try:

            while not self._stopping:

                job = await (
                    self.scheduler.acquire()
                )

                if job is None:

                    break

                await self._process_job(
                    job
                )

        except asyncio.CancelledError:

            raise

        except Exception as error:

            self._last_error = (
                self._error_type(error)
            )

            logger.error(

                "Collector worker stopped: %s",

                self._last_error
            )

        finally:

            self._running = False

    async def start(self):

        if (
            self._task is not None

            and not self._task.done()
        ):

            return False

        self._stopping = False

        self._task = asyncio.create_task(

            self.run(),

            name=(
                "collector-"
                + self.worker_id
            )
        )

        return True

    async def stop(
        self,
        graceful_timeout=30.0
    ):

        from app.collector.base import (
            validate_number
        )

        graceful_timeout = validate_number(

            graceful_timeout,

            minimum=0,

            maximum=300
        )

        self._stopping = True

        task = self._task

        if task is None:

            return self.get_info()

        if not task.done():

            if self._current_job is not None:

                try:

                    await asyncio.wait_for(

                        asyncio.shield(task),

                        timeout=graceful_timeout
                    )

                except asyncio.TimeoutError:

                    task.cancel()

                except asyncio.CancelledError:

                    if not task.cancelled():

                        raise

            else:

                task.cancel()

        try:

            await task

        except asyncio.CancelledError:

            if not task.cancelled():

                raise

        finally:

            if task.done():

                self._task = None

        return self.get_info()

    def get_info(self):

        return {

            "version": self.version,

            "worker_id": self.worker_id,

            "running": self._running,

            "stopping": self._stopping,

            "busy": (
                self._current_job is not None
            ),

            "completed_jobs":
                self._completed_jobs,

            "successful_jobs":
                self._successful_jobs,

            "failed_jobs":
                self._failed_jobs,

            "cancelled_jobs":
                self._cancelled_jobs,

            "storage_errors":
                self._storage_errors,

            "last_error":
                self._last_error,

            "request_timeout":
                self.scheduler.policy
                .request_timeout,

            "storage_connected":
                self.storage is not None,

            "read_only": True,

            "control_allowed": False
        }
