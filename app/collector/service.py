import asyncio
import logging

from typing import Optional

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollTarget,
    CollectorValidationError,
    CollectorStateError,
    validate_identifier,
    validate_number
)

from app.collector.presence import (
    CollectorPresence
)

from app.collector.scheduler import (
    CollectorScheduler
)

from app.collector.worker import (
    CollectorWorker
)

from app.collector.storage import (
    CollectorStorage
)

from app.devices.manager import (
    device_manager
)

from app.devices.storage import (
    device_storage
)


logger = logging.getLogger(
    "collector.service"
)


class CollectorService:

    version = "1.0.0"

    def __init__(
        self,
        policy: Optional[PollPolicy] = None,
        manager=None,
        registration_storage=None,
        measurement_storage=None,
        max_concurrent=4,
        max_per_account=1,
        maintenance_interval=5.0
    ):

        self.policy = (
            policy if policy is not None
            else PollPolicy()
        )

        if not isinstance(
            self.policy,
            PollPolicy
        ):

            raise CollectorValidationError(
                "Invalid collector policy"
            )

        self.manager = (
            manager if manager is not None
            else device_manager
        )

        self.registration_storage = (

            registration_storage

            if registration_storage is not None

            else device_storage
        )

        self.storage = (

            measurement_storage

            if measurement_storage is not None

            else CollectorStorage(
                policy=self.policy
            )
        )

        self.maintenance_interval = (
            validate_number(

                maintenance_interval,

                minimum=1,

                maximum=60
            )
        )

        self.presence = CollectorPresence(
            policy=self.policy
        )

        self.scheduler = CollectorScheduler(

            policy=self.policy,

            presence=self.presence,

            max_concurrent=max_concurrent,

            max_per_account=max_per_account
        )

        self._workers = [

            CollectorWorker(

                worker_id=str(index + 1),

                scheduler=self.scheduler,

                manager=self.manager,

                storage=self.storage
            )

            for index in range(max_concurrent)
        ]

        self._targets = {}

        self._user_activity = {}

        self._maintenance_task = None

        self._lock = asyncio.Lock()

        self._running = False

        self._closed = False

        self._maintenance_errors = 0

        self._worker_restarts = 0

        self._last_error = None

    @staticmethod
    def _error_type(error):

        return type(error).__name__

    def _require_running(self):

        if self._closed:

            raise CollectorStateError(
                "Collector service closed"
            )

        if not self._running:

            raise CollectorStateError(
                "Collector service not running"
            )

    async def start(self):

        async with self._lock:

            if self._closed:

                raise CollectorStateError(
                    "Collector service closed"
                )

            if self._running:

                return False

            await self.storage.initialize()

            started_workers = []

            try:

                for worker in self._workers:

                    await worker.start()

                    started_workers.append(
                        worker
                    )

                self._running = True

                self._maintenance_task = (
                    asyncio.create_task(

                        self._maintenance_loop(),

                        name="collector-maintenance"
                    )
                )

                return True

            except BaseException:

                self._running = False

                await self.scheduler.close()

                for worker in started_workers:

                    await worker.stop(
                        graceful_timeout=0
                    )

                self._closed = True

                raise

    async def _build_target(
        self,
        user_id,
        device_id
    ):

        key = DeviceKey(

            user_id=user_id,

            device_id=device_id
        )

        configuration = await (
            self.registration_storage
            .get_device_configuration(

                user_id,

                device_id
            )
        )

        if not isinstance(
            configuration,
            dict
        ):

            raise CollectorStateError(
                "Device configuration unavailable"
            )

        device = configuration.get(
            "device"
        )

        connection = configuration.get(
            "connection"
        )

        if (
            device is None
            or connection is None
        ):

            raise CollectorStateError(
                "Incomplete device configuration"
            )

        if (

            device.user_id != user_id

            or device.device_id != device_id

            or connection.user_id != user_id

            or connection.device_id != device_id
        ):

            raise CollectorValidationError(
                "Device ownership mismatch"
            )

        if not device.enabled:

            raise CollectorStateError(
                "Device disabled"
            )

        await self.manager.get_device_status(

            user_id,

            device_id
        )

        return PollTarget(

            key=key,

            provider_id=(
                connection.provider_id
            ),

            cloud_account_id=(
                connection.cloud_account_id
            ),

            profile_id=(
                device.profile_id
            ),

            protocol_id=(
                device.protocol_id
            ),

            minimum_interval=10.0,

            enabled=True
        )

    async def add_device(
        self,
        user_id,
        device_id,
        stagger=True
    ):

        key = DeviceKey(

            user_id=user_id,

            device_id=device_id
        )

        if type(stagger) is not bool:

            raise CollectorValidationError(
                "Invalid stagger flag"
            )

        async with self._lock:

            self._require_running()

            if key in self._targets:

                return {

                    "user_id": user_id,

                    "device_id": device_id,

                    "added": False,

                    "already_registered": True
                }

            target = await self._build_target(

                user_id,

                device_id
            )

            await self.scheduler.add_target(

                target,

                stagger=stagger
            )

            self._targets[key] = target

            self._user_activity[user_id] = (
                self.presence.is_active(
                    user_id
                )
            )

            return {

                "user_id": user_id,

                "device_id": device_id,

                "added": True,

                "already_registered": False
            }

    async def load_user(
        self,
        user_id,
        stagger=True
    ):

        validate_identifier(user_id)

        self._require_running()

        devices = await (
            self.registration_storage
            .list_devices(

                user_id,

                enabled_only=True
            )
        )

        results = []

        added = 0

        existing = 0

        failed = 0

        for device in devices:

            try:

                if device.user_id != user_id:

                    raise CollectorValidationError(
                        "Device ownership mismatch"
                    )

                result = await self.add_device(

                    user_id,

                    device.device_id,

                    stagger=stagger
                )

                results.append(result)

                if result["added"]:

                    added += 1

                else:

                    existing += 1

            except asyncio.CancelledError:

                raise

            except Exception as error:

                failed += 1

                results.append({

                    "device_id":
                        device.device_id,

                    "added": False,

                    "error":
                        self._error_type(error)
                })

        return {

            "user_id": user_id,

            "total": len(devices),

            "added": added,

            "existing": existing,

            "failed": failed,

            "devices": results
        }

    async def remove_device(
        self,
        user_id,
        device_id
    ):

        key = DeviceKey(

            user_id=user_id,

            device_id=device_id
        )

        async with self._lock:

            self._require_running()

            removed = await (
                self.scheduler.remove_target(
                    key
                )
            )

            self._targets.pop(

                key,

                None
            )

            if not any(

                item.user_id == user_id

                for item in self._targets
            ):

                self._user_activity.pop(

                    user_id,

                    None
                )

            return {

                "user_id": user_id,

                "device_id": device_id,

                "removed": removed
            }

    async def unload_user(
        self,
        user_id
    ):

        validate_identifier(user_id)

        async with self._lock:

            self._require_running()

            keys = [

                key

                for key in self._targets

                if key.user_id == user_id
            ]

            removed = 0

            for key in keys:

                if await (
                    self.scheduler.remove_target(
                        key
                    )
                ):

                    removed += 1

                self._targets.pop(

                    key,

                    None
                )

            self.presence.clear_user(
                user_id
            )

            self._user_activity.pop(

                user_id,

                None
            )

            return {

                "user_id": user_id,

                "removed": removed
            }

    async def heartbeat(
        self,
        user_id,
        session_id
    ):

        validate_identifier(user_id)

        validate_identifier(session_id)

        async with self._lock:

            self._require_running()

            result = self.presence.heartbeat(

                user_id,

                session_id
            )

            previous = self._user_activity.get(

                user_id,

                False
            )

            if not previous:

                await self.scheduler.refresh_user(
                    user_id
                )

            if any(

                key.user_id == user_id

                for key in self._targets
            ):

                self._user_activity[user_id] = (
                    True
                )

            return result

    async def disconnect_session(
        self,
        user_id,
        session_id
    ):

        validate_identifier(user_id)

        validate_identifier(session_id)

        async with self._lock:

            self._require_running()

            result = self.presence.disconnect(

                user_id,

                session_id
            )

            previous = self._user_activity.get(

                user_id,

                False
            )

            active = result["active"]

            if previous != active:

                await self.scheduler.refresh_user(
                    user_id
                )

            if user_id in self._user_activity:

                self._user_activity[user_id] = (
                    active
                )

            return result

    async def _refresh_presence(self):

        self.presence.cleanup()

        for user_id in list(
            self._user_activity
        ):

            active = self.presence.is_active(
                user_id
            )

            previous = self._user_activity[
                user_id
            ]

            if active != previous:

                await self.scheduler.refresh_user(
                    user_id
                )

                self._user_activity[
                    user_id
                ] = active

    async def _check_workers(self):

        for worker in self._workers:

            if await worker.start():

                self._worker_restarts += 1

                logger.warning(
                    "Collector worker restarted"
                )

    async def maintenance_once(self):

        async with self._lock:

            if not self._running:

                return False

            await self._refresh_presence()

            await self._check_workers()

            return True

    async def _maintenance_loop(self):

        while self._running:

            try:

                await asyncio.sleep(
                    self.maintenance_interval
                )

                if not self._running:

                    break

                await self.maintenance_once()

            except asyncio.CancelledError:

                raise

            except Exception as error:

                self._maintenance_errors += 1

                self._last_error = (
                    self._error_type(error)
                )

                logger.warning(

                    "Collector maintenance error: %s",

                    self._last_error
                )

    async def get_device_status(
        self,
        user_id,
        device_id
    ):

        key = DeviceKey(

            user_id=user_id,

            device_id=device_id
        )

        return await (
            self.scheduler.get_device_status(
                key
            )
        )

    async def list_user_devices(
        self,
        user_id
    ):

        validate_identifier(user_id)

        return await (
            self.scheduler.list_user_devices(
                user_id
            )
        )

    async def get_info(self):

        scheduler_info = await (
            self.scheduler.get_info()
        )

        return {

            "version": self.version,

            "running": self._running,

            "closed": self._closed,

            "registered_targets":
                len(self._targets),

            "tracked_users":
                len(self._user_activity),

            "maintenance_interval":
                self.maintenance_interval,

            "maintenance_errors":
                self._maintenance_errors,

            "worker_restarts":
                self._worker_restarts,

            "last_error":
                self._last_error,

            "scheduler":
                scheduler_info,

            "presence":
                self.presence.get_info(),

            "storage":
                self.storage.get_info(),

            "workers": [

                worker.get_info()

                for worker in self._workers
            ],

            "read_only": True,

            "control_allowed": False,

            "legacy_poller_modified": False
        }

    async def stop(
        self,
        graceful_timeout=30.0
    ):

        graceful_timeout = validate_number(

            graceful_timeout,

            minimum=0,

            maximum=300
        )

        async with self._lock:

            if self._closed:

                return {

                    "closed": True,

                    "errors": []
                }

            self._running = False

            self._closed = True

            await self.scheduler.close()

            maintenance_task = (
                self._maintenance_task
            )

            self._maintenance_task = None

            if maintenance_task is not None:

                maintenance_task.cancel()

                try:

                    await maintenance_task

                except asyncio.CancelledError:

                    pass

            results = await asyncio.gather(

                *(

                    worker.stop(

                        graceful_timeout=(
                            graceful_timeout
                        )
                    )

                    for worker in self._workers
                ),

                return_exceptions=True
            )

            errors = [

                self._error_type(result)

                for result in results

                if isinstance(
                    result,
                    BaseException
                )
            ]

            self.presence.clear()

            self._targets.clear()

            self._user_activity.clear()

            scheduler_info = await (
                self.scheduler.get_info()
            )

            return {

                "closed": True,

                "errors": errors,

                "running_jobs":
                    scheduler_info[
                        "running_jobs"
                    ],

                "workers": [

                    worker.get_info()

                    for worker in self._workers
                ]
            }


collector_service = CollectorService()
