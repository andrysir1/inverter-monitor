import asyncio
import unittest

from unittest.mock import Mock

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollTarget,
    CollectorValidationError,
    utc_now
)

from app.collector.scheduler import (
    CollectorScheduler
)

from app.collector.worker import (
    CollectorWorker
)

from app.devices.base import (
    DeviceMeasurement
)


class FakeManager:

    def __init__(self):

        self.calls = []

        self.error = None

        self.delay = 0

        self.owner_override = None

        self.device_override = None

        self.profile_id = "test_profile"

        self.protocol_id = "modbus_rtu"

        self.values = {
            "solar_power": 100,
            "load_power": 250,
            "grid_power": 0,
            "battery_power": -150
        }

        self.response_ms = 1200

        self.invalid_result = False

        self.active = 0

        self.max_active = 0

        self.entered = asyncio.Event()

        self.release = None

    async def read_device(
        self,
        user_id,
        device_id
    ):

        self.calls.append(
            (user_id, device_id)
        )

        self.active += 1

        self.max_active = max(
            self.max_active,
            self.active
        )

        self.entered.set()

        try:

            if self.release is not None:

                await self.release.wait()

            if self.delay:

                await asyncio.sleep(
                    self.delay
                )

            if self.error is not None:

                raise self.error

            if self.invalid_result:

                return {}

            measurement = Mock(
                spec=DeviceMeasurement
            )

            measurement.user_id = (
                self.owner_override
                or user_id
            )

            measurement.device_id = (
                self.device_override
                or device_id
            )

            measurement.profile_id = (
                self.profile_id
            )

            measurement.protocol_id = (
                self.protocol_id
            )

            measurement.measured_at = utc_now()

            measurement.response_ms = (
                self.response_ms
            )

            measurement.values = dict(
                self.values
            )

            return measurement

        finally:

            self.active -= 1


class FakeStorage:

    def __init__(self):

        self.results = []

        self.outcome = "saved"

        self.error = None

    async def save_result(
        self,
        result
    ):

        if self.error is not None:

            raise self.error

        self.results.append(result)

        return self.outcome


class CollectorWorkerTest(
    unittest.IsolatedAsyncioTestCase
):

    async def asyncSetUp(self):

        self.policy = PollPolicy(
            request_timeout=1
        )

        self.scheduler = CollectorScheduler(

            policy=self.policy,

            max_concurrent=4,

            max_per_account=1
        )

        self.manager = FakeManager()

        self.storage = FakeStorage()

        self.worker = CollectorWorker(

            worker_id="test_worker",

            scheduler=self.scheduler,

            manager=self.manager,

            storage=self.storage
        )

        self.workers = [
            self.worker
        ]

    async def asyncTearDown(self):

        await self.scheduler.close()

        for worker in self.workers:

            await worker.stop(
                graceful_timeout=0
            )

    async def add(
        self,
        user="user_1",
        device="device_1",
        account=None,
        profile="test_profile",
        protocol="modbus_rtu"
    ):

        key = DeviceKey(
            user,
            device
        )

        target = PollTarget(

            key=key,

            provider_id=(
                "dessmonitor"
                if account else None
            ),

            cloud_account_id=account,

            profile_id=profile,

            protocol_id=protocol
        )

        await self.scheduler.add_target(

            target,

            stagger=False
        )

        return key

    async def job(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        self.assertIsNotNone(job)

        return job

    async def wait_until(
        self,
        condition,
        timeout=3
    ):

        async def wait():

            while not condition():

                await asyncio.sleep(0.01)

        await asyncio.wait_for(

            wait(),

            timeout=timeout
        )

    async def test_01_initial_state(self):

        info = self.worker.get_info()

        self.assertFalse(
            info["running"]
        )

        self.assertEqual(
            info["completed_jobs"],
            0
        )

        self.assertTrue(
            info["read_only"]
        )

    async def test_02_invalid_worker_id(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorWorker(

                worker_id="",

                scheduler=self.scheduler
            )

    async def test_03_invalid_scheduler(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorWorker(

                worker_id="test",

                scheduler=None
            )

    async def test_04_invalid_manager(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorWorker(

                worker_id="test",

                scheduler=self.scheduler,

                manager=object()
            )

    async def test_05_invalid_storage(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorWorker(

                worker_id="test",

                scheduler=self.scheduler,

                manager=self.manager,

                storage=object()
            )

    async def test_06_successful_read(self):

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertTrue(
            result.success
        )

        self.assertEqual(
            result.values["load_power"],
            250
        )

        self.assertEqual(
            result.key,
            job.key
        )

    async def test_07_correct_manager_arguments(self):

        job = await self.job()

        await self.worker.execute(job)

        self.assertEqual(

            self.manager.calls,

            [
                ("user_1", "device_1")
            ]
        )

    async def test_08_measurement_timestamp(self):

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertIsNotNone(
            result.measured_at
        )

        self.assertIsNotNone(
            result.measured_at.tzinfo
        )

    async def test_09_response_time(self):

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertEqual(
            result.response_ms,
            1200
        )

    async def test_10_response_time_fallback(self):

        self.manager.response_ms = None

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertTrue(
            result.success
        )

        self.assertGreaterEqual(
            result.response_ms,
            0
        )

    async def test_11_wrong_owner(self):

        self.manager.owner_override = (
            "other_user"
        )

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

        self.assertEqual(

            result.error_type,

            "CollectorValidationError"
        )

    async def test_12_wrong_device(self):

        self.manager.device_override = (
            "other_device"
        )

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

    async def test_13_wrong_profile(self):

        self.manager.profile_id = (
            "other_profile"
        )

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

    async def test_14_wrong_protocol(self):

        self.manager.protocol_id = (
            "other_protocol"
        )

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

    async def test_15_invalid_measurement(self):

        self.manager.invalid_result = True

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

    async def test_16_empty_measurement(self):

        self.manager.values = {}

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

    async def test_17_zero_and_missing_values(self):

        self.manager.values = {

            "solar_power": 0,

            "grid_power": None,

            "battery_power": -150
        }

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertTrue(
            result.success
        )

        self.assertEqual(
            result.values["solar_power"],
            0
        )

        self.assertIsNone(
            result.values["grid_power"]
        )

        self.assertEqual(
            result.values["battery_power"],
            -150
        )

    async def test_18_network_error(self):

        self.manager.error = ConnectionError(
            "Test connection error"
        )

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

        self.assertEqual(

            result.error_type,

            "ConnectionError"
        )

    async def test_19_error_sanitization(self):

        self.manager.error = RuntimeError(
            "private_test_secret"
        )

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertNotIn(

            "private_test_secret",

            str(result)
        )

        self.assertEqual(

            result.error_type,

            "RuntimeError"
        )

    async def test_20_request_timeout(self):

        self.manager.delay = 2

        job = await self.job()

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

        self.assertEqual(

            result.error_type,

            "PollTimeout"
        )

        self.assertEqual(
            self.manager.active,
            0
        )

    async def test_21_removed_target(self):

        job = await self.job()

        await self.scheduler.remove_target(
            job.key
        )

        result = await self.worker.execute(
            job
        )

        self.assertFalse(
            result.success
        )

        self.assertEqual(
            len(self.manager.calls),
            0
        )

    async def test_22_successful_storage(self):

        job = await self.job()

        await self.worker._process_job(
            job
        )

        self.assertEqual(
            len(self.storage.results),
            1
        )

        status = await (
            self.scheduler.get_device_status(
                job.key
            )
        )

        self.assertEqual(
            status["saved_records"],
            1
        )

        self.assertEqual(
            status["successful_requests"],
            1
        )

    async def test_23_unchanged_storage(self):

        self.storage.outcome = "unchanged"

        job = await self.job()

        await self.worker._process_job(
            job
        )

        status = await (
            self.scheduler.get_device_status(
                job.key
            )
        )

        self.assertEqual(
            status["unchanged_records"],
            1
        )

        self.assertEqual(
            status["saved_records"],
            0
        )

    async def test_24_storage_error_isolation(self):

        self.storage.error = RuntimeError(
            "Database unavailable"
        )

        job = await self.job()

        await self.worker._process_job(
            job
        )

        status = await (
            self.scheduler.get_device_status(
                job.key
            )
        )

        self.assertEqual(
            status["storage_errors"],
            1
        )

        self.assertEqual(
            status["successful_requests"],
            1
        )

        self.assertEqual(
            status["failed_requests"],
            0
        )

        self.assertEqual(

            self.worker.get_info()[
                "storage_errors"
            ],

            1
        )

    async def test_25_invalid_storage_outcome(self):

        self.storage.outcome = "invalid"

        job = await self.job()

        await self.worker._process_job(
            job
        )

        status = await (
            self.scheduler.get_device_status(
                job.key
            )
        )

        self.assertEqual(
            status["storage_errors"],
            1
        )

        self.assertEqual(
            status["successful_requests"],
            1
        )

    async def test_26_failed_read_not_saved(self):

        self.manager.error = ConnectionError()

        job = await self.job()

        await self.worker._process_job(
            job
        )

        self.assertEqual(
            len(self.storage.results),
            0
        )

        status = await (
            self.scheduler.get_device_status(
                job.key
            )
        )

        self.assertEqual(
            status["failed_requests"],
            1
        )

    async def test_27_worker_without_storage(self):

        worker = CollectorWorker(

            worker_id="no_storage",

            scheduler=self.scheduler,

            manager=self.manager
        )

        self.workers.append(worker)

        job = await self.job()

        await worker._process_job(job)

        self.assertEqual(

            worker.get_info()[
                "successful_jobs"
            ],

            1
        )

        self.assertFalse(

            worker.get_info()[
                "storage_connected"
            ]
        )

    async def test_28_success_counters(self):

        job = await self.job()

        await self.worker._process_job(
            job
        )

        info = self.worker.get_info()

        self.assertEqual(
            info["completed_jobs"],
            1
        )

        self.assertEqual(
            info["successful_jobs"],
            1
        )

        self.assertEqual(
            info["failed_jobs"],
            0
        )

    async def test_29_failure_counters(self):

        self.manager.error = ConnectionError()

        job = await self.job()

        await self.worker._process_job(
            job
        )

        info = self.worker.get_info()

        self.assertEqual(
            info["completed_jobs"],
            1
        )

        self.assertEqual(
            info["failed_jobs"],
            1
        )

        self.assertEqual(
            info["successful_jobs"],
            0
        )

    async def test_30_start_worker(self):

        self.assertTrue(
            await self.worker.start()
        )

        await self.wait_until(

            lambda: self.worker.get_info()[
                "running"
            ]
        )

    async def test_31_duplicate_start(self):

        await self.worker.start()

        self.assertFalse(
            await self.worker.start()
        )

    async def test_32_stop_idle_worker(self):

        await self.worker.start()

        await asyncio.sleep(0)

        info = await self.worker.stop(
            graceful_timeout=0
        )

        self.assertFalse(
            info["running"]
        )

        self.assertFalse(
            info["busy"]
        )

    async def test_33_automatic_job_execution(self):

        await self.add()

        await self.worker.start()

        await self.wait_until(

            lambda: self.worker.get_info()[
                "completed_jobs"
            ] == 1
        )

        self.assertEqual(
            len(self.storage.results),
            1
        )

    async def test_34_cancel_active_job(self):

        self.manager.release = asyncio.Event()

        key = await self.add()

        await self.worker.start()

        await asyncio.wait_for(

            self.manager.entered.wait(),

            timeout=2
        )

        await self.worker.stop(
            graceful_timeout=0
        )

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertFalse(
            status["running"]
        )

        self.assertEqual(

            status["last_error"],

            "PollCancelled"
        )

        self.assertEqual(

            self.worker.get_info()[
                "cancelled_jobs"
            ],

            1
        )

    async def test_35_graceful_stop(self):

        self.manager.release = asyncio.Event()

        await self.add()

        await self.worker.start()

        await asyncio.wait_for(

            self.manager.entered.wait(),

            timeout=2
        )

        stopping = asyncio.create_task(

            self.worker.stop(
                graceful_timeout=2
            )
        )

        await asyncio.sleep(0)

        self.manager.release.set()

        info = await stopping

        self.assertFalse(
            info["running"]
        )

        self.assertEqual(
            info["successful_jobs"],
            1
        )

        self.assertEqual(
            info["cancelled_jobs"],
            0
        )

    async def test_36_scheduler_close(self):

        await self.worker.start()

        await asyncio.sleep(0)

        await self.scheduler.close()

        await self.wait_until(

            lambda: not self.worker.get_info()[
                "running"
            ]
        )

    async def test_37_parallel_workers(self):

        self.manager.release = asyncio.Event()

        for index in range(4):

            await self.add(

                device=f"device_{index}"
            )

        for index in range(1, 4):

            worker = CollectorWorker(

                worker_id=f"worker_{index}",

                scheduler=self.scheduler,

                manager=self.manager,

                storage=self.storage
            )

            self.workers.append(worker)

        for worker in self.workers:

            await worker.start()

        await self.wait_until(

            lambda: self.manager.active == 4,

            timeout=0.8
        )

        self.assertEqual(
            self.manager.max_active,
            4
        )

        self.manager.release.set()

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 4
        )

    async def test_38_account_serialization(self):

        self.manager.delay = 0.05

        for index in range(4):

            await self.add(

                device=f"device_{index}",

                account="shared_account"
            )

        for index in range(1, 4):

            worker = CollectorWorker(

                worker_id=f"worker_{index}",

                scheduler=self.scheduler,

                manager=self.manager,

                storage=self.storage
            )

            self.workers.append(worker)

        for worker in self.workers:

            await worker.start()

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 4
        )

        self.assertEqual(
            self.manager.max_active,
            1
        )

    async def test_39_multiple_users(self):

        await self.add(
            user="user_1"
        )

        await self.add(
            user="user_2"
        )

        await self.worker.start()

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 2
        )

        owners = {

            result.key.user_id

            for result in self.storage.results
        }

        self.assertEqual(

            owners,

            {"user_1", "user_2"}
        )

    async def test_40_worker_restart(self):

        await self.worker.start()

        await asyncio.sleep(0)

        await self.worker.stop(
            graceful_timeout=0
        )

        self.assertTrue(
            await self.worker.start()
        )

        await self.add()

        await self.wait_until(

            lambda: self.worker.get_info()[
                "completed_jobs"
            ] == 1
        )

    async def test_41_invalid_job(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.worker.execute(
                None
            )

    async def test_42_invalid_stop_timeout(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.worker.stop(
                graceful_timeout=-1
            )

    async def test_43_stop_before_start(self):

        info = await self.worker.stop()

        self.assertFalse(
            info["running"]
        )

    async def test_44_no_control_capability(self):

        info = self.worker.get_info()

        self.assertTrue(
            info["read_only"]
        )

        self.assertFalse(
            info["control_allowed"]
        )

    async def test_45_no_running_job_leak(self):

        job = await self.job()

        await self.worker._process_job(
            job
        )

        info = await self.scheduler.get_info()

        self.assertEqual(
            info["running_jobs"],
            0
        )

        self.assertFalse(

            self.worker.get_info()[
                "busy"
            ]
        )


if __name__ == "__main__":

    suite = (

        unittest.TestLoader()

        .loadTestsFromTestCase(
            CollectorWorkerTest
        )
    )

    result = unittest.TextTestRunner(

        verbosity=2

    ).run(suite)

    failed = (

        len(result.failures)

        + len(result.errors)
    )

    passed = (

        result.testsRun

        - failed

        - len(result.skipped)
    )

    print("\n" + "=" * 50)

    print("COLLECTOR WORKER TEST")

    print("TOTAL:", result.testsRun)

    print("PASSED:", passed)

    print("FAILED:", failed)

    print("SKIPPED:", len(result.skipped))

    print("=" * 50)

    raise SystemExit(

        0 if result.wasSuccessful() else 1
    )
