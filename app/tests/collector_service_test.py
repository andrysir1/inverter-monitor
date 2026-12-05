import asyncio
import unittest

from types import SimpleNamespace

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    CollectorStateError,
    CollectorValidationError
)

from app.collector.service import (
    CollectorService
)

from app.tests.collector_worker_test import (
    FakeManager,
    FakeStorage
)


class TestManager(FakeManager):

    async def get_device_status(
        self,
        user_id,
        device_id
    ):

        return {
            "user_id": user_id,
            "device_id": device_id,
            "online": True
        }


class TestStorage(FakeStorage):

    def __init__(self):

        super().__init__()

        self.initialized = False

    async def initialize(self):

        self.initialized = True

        return True

    def get_info(self):

        return {
            "initialized": self.initialized,
            "records": len(self.results)
        }


class RegistrationStorage:

    def __init__(self):

        self.devices = {}

    def add(
        self,
        user_id,
        device_id,
        account=None,
        enabled=True
    ):

        device = SimpleNamespace(

            user_id=user_id,

            device_id=device_id,

            enabled=enabled,

            profile_id="test_profile",

            protocol_id="modbus_rtu"
        )

        connection = SimpleNamespace(

            user_id=user_id,

            device_id=device_id,

            provider_id=(
                "dessmonitor"
                if account else None
            ),

            cloud_account_id=account
        )

        self.devices[
            (user_id, device_id)
        ] = {

            "device": device,

            "connection": connection,

            "adapter_id": "profiled"
        }

    async def get_device_configuration(
        self,
        user_id,
        device_id
    ):

        return self.devices.get(
            (user_id, device_id)
        )

    async def list_devices(
        self,
        user_id,
        enabled_only=True
    ):

        return [

            item["device"]

            for key, item
            in self.devices.items()

            if key[0] == user_id

            and (
                not enabled_only
                or item["device"].enabled
            )
        ]


class CollectorServiceTest(
    unittest.IsolatedAsyncioTestCase
):

    async def asyncSetUp(self):

        self.manager = TestManager()

        self.storage = TestStorage()

        self.registration = (
            RegistrationStorage()
        )

        self.service = CollectorService(

            policy=PollPolicy(
                request_timeout=1
            ),

            manager=self.manager,

            registration_storage=(
                self.registration
            ),

            measurement_storage=self.storage,

            max_concurrent=4,

            max_per_account=1,

            maintenance_interval=5
        )

    async def asyncTearDown(self):

        await self.service.stop(
            graceful_timeout=0
        )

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

    async def add(
        self,
        user="user_1",
        device="device_1",
        account=None,
        enabled=True
    ):

        self.registration.add(

            user,

            device,

            account=account,

            enabled=enabled
        )

        return await self.service.add_device(

            user,

            device,

            stagger=False
        )

    async def test_01_initial_state(self):

        info = await self.service.get_info()

        self.assertFalse(info["running"])

        self.assertFalse(info["closed"])

        self.assertEqual(
            info["registered_targets"], 0
        )

    async def test_02_invalid_policy(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorService(
                policy="invalid"
            )

    async def test_03_invalid_maintenance(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorService(
                maintenance_interval=0
            )

    async def test_04_start(self):

        self.assertTrue(
            await self.service.start()
        )

        info = await self.service.get_info()

        self.assertTrue(info["running"])

        self.assertTrue(
            self.storage.initialized
        )

    async def test_05_duplicate_start(self):

        await self.service.start()

        self.assertFalse(
            await self.service.start()
        )

    async def test_06_workers_started(self):

        await self.service.start()

        info = await self.service.get_info()

        self.assertEqual(
            len(info["workers"]), 4
        )

        self.assertTrue(

            all(

                worker["running"]

                for worker in info["workers"]
            )
        )

    async def test_07_add_before_start(self):

        with self.assertRaises(
            CollectorStateError
        ):

            await self.add()

    async def test_08_add_device(self):

        await self.service.start()

        result = await self.add()

        self.assertTrue(result["added"])

        info = await self.service.get_info()

        self.assertEqual(
            info["registered_targets"], 1
        )

    async def test_09_duplicate_device(self):

        await self.service.start()

        await self.add()

        result = await self.service.add_device(

            "user_1",

            "device_1"
        )

        self.assertFalse(result["added"])

        self.assertTrue(
            result["already_registered"]
        )

    async def test_10_unknown_device(self):

        await self.service.start()

        with self.assertRaises(
            CollectorStateError
        ):

            await self.service.add_device(

                "user_1",

                "unknown"
            )

    async def test_11_disabled_device(self):

        await self.service.start()

        with self.assertRaises(
            CollectorStateError
        ):

            await self.add(enabled=False)

    async def test_12_wrong_owner(self):

        await self.service.start()

        self.registration.add(

            "user_1",

            "device_1"
        )

        self.registration.devices[
            ("user_1", "device_1")
        ]["device"].user_id = "other_user"

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.service.add_device(

                "user_1",

                "device_1"
            )

    async def test_13_wrong_connection_owner(self):

        await self.service.start()

        self.registration.add(

            "user_1",

            "device_1"
        )

        self.registration.devices[
            ("user_1", "device_1")
        ]["connection"].user_id = "other_user"

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.service.add_device(

                "user_1",

                "device_1"
            )

    async def test_14_invalid_stagger(self):

        await self.service.start()

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.service.add_device(

                "user_1",

                "device_1",

                stagger=1
            )

    async def test_15_complete_poll_cycle(self):

        await self.service.start()

        await self.add()

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 1
        )

        result = self.storage.results[0]

        self.assertTrue(result.success)

        self.assertEqual(

            result.key,

            DeviceKey(
                "user_1",
                "device_1"
            )
        )

        self.assertEqual(

            result.values["load_power"],

            250
        )

    async def test_16_multiple_devices(self):

        await self.service.start()

        for index in range(4):

            await self.add(
                device=f"device_{index}"
            )

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 4
        )

        keys = {

            result.key

            for result in self.storage.results
        }

        self.assertEqual(len(keys), 4)

    async def test_17_multiple_users(self):

        await self.service.start()

        await self.add(user="user_1")

        await self.add(user="user_2")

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

    async def test_18_load_user(self):

        await self.service.start()

        for index in range(3):

            self.registration.add(

                "user_1",

                f"device_{index}"
            )

        result = await self.service.load_user(

            "user_1",

            stagger=False
        )

        self.assertEqual(result["total"], 3)

        self.assertEqual(result["added"], 3)

        self.assertEqual(result["failed"], 0)

    async def test_19_load_existing(self):

        await self.service.start()

        await self.add()

        result = await self.service.load_user(

            "user_1",

            stagger=False
        )

        self.assertEqual(
            result["existing"], 1
        )

        self.assertEqual(
            result["added"], 0
        )

    async def test_20_load_skips_disabled(self):

        await self.service.start()

        self.registration.add(

            "user_1",

            "device_1"
        )

        self.registration.add(

            "user_1",

            "device_2",

            enabled=False
        )

        result = await self.service.load_user(

            "user_1",

            stagger=False
        )

        self.assertEqual(result["total"], 1)

        self.assertEqual(result["added"], 1)

    async def test_21_load_error_isolation(self):

        await self.service.start()

        self.registration.add(

            "user_1",

            "device_1"
        )

        self.registration.add(

            "user_1",

            "device_2"
        )

        self.registration.devices[
            ("user_1", "device_2")
        ]["connection"].user_id = "wrong_user"

        result = await self.service.load_user(

            "user_1",

            stagger=False
        )

        self.assertEqual(result["added"], 1)

        self.assertEqual(result["failed"], 1)

    async def test_22_remove_device(self):

        await self.service.start()

        await self.add()

        result = await self.service.remove_device(

            "user_1",

            "device_1"
        )

        self.assertTrue(result["removed"])

        info = await self.service.get_info()

        self.assertEqual(
            info["registered_targets"], 0
        )

    async def test_23_remove_unknown(self):

        await self.service.start()

        result = await self.service.remove_device(

            "user_1",

            "unknown"
        )

        self.assertFalse(result["removed"])

    async def test_24_unload_user(self):

        await self.service.start()

        await self.add(device="device_1")

        await self.add(device="device_2")

        await self.add(user="user_2")

        result = await self.service.unload_user(
            "user_1"
        )

        self.assertEqual(
            result["removed"], 2
        )

        info = await self.service.get_info()

        self.assertEqual(
            info["registered_targets"], 1
        )

    async def test_25_heartbeat(self):

        await self.service.start()

        await self.add()

        result = await self.service.heartbeat(

            "user_1",

            "phone"
        )

        self.assertTrue(result["active"])

        self.assertTrue(

            self.service.presence.is_active(
                "user_1"
            )
        )

    async def test_26_multiple_sessions(self):

        await self.service.start()

        await self.add()

        await self.service.heartbeat(

            "user_1",

            "phone"
        )

        result = await self.service.heartbeat(

            "user_1",

            "computer"
        )

        self.assertEqual(

            result["active_sessions"],

            2
        )

    async def test_27_disconnect_session(self):

        await self.service.start()

        await self.add()

        await self.service.heartbeat(

            "user_1",

            "phone"
        )

        result = (
            await self.service.disconnect_session(

                "user_1",

                "phone"
            )
        )

        self.assertFalse(result["active"])

    async def test_28_active_interval(self):

        await self.service.start()

        await self.service.heartbeat(

            "user_1",

            "phone"
        )

        await self.add()

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 1
        )

        status = (
            await self.service.get_device_status(

                "user_1",

                "device_1"
            )
        )

        self.assertLessEqual(

            status["next_poll_in_seconds"],

            10
        )

    async def test_29_inactive_interval(self):

        await self.service.start()

        await self.add()

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 1
        )

        status = (
            await self.service.get_device_status(

                "user_1",

                "device_1"
            )
        )

        self.assertGreater(

            status["next_poll_in_seconds"],

            20
        )

        self.assertLessEqual(

            status["next_poll_in_seconds"],

            30
        )

    async def test_30_user_listing(self):

        await self.service.start()

        await self.add(device="device_1")

        await self.add(device="device_2")

        await self.add(user="user_2")

        devices = (
            await self.service.list_user_devices(
                "user_1"
            )
        )

        self.assertEqual(len(devices), 2)

        self.assertTrue(

            all(

                item["user_id"] == "user_1"

                for item in devices
            )
        )

    async def test_31_parallel_workers(self):

        self.manager.release = asyncio.Event()

        await self.service.start()

        for index in range(4):

            await self.add(
                device=f"device_{index}"
            )

        await self.wait_until(

            lambda: self.manager.active == 4,

            timeout=0.8
        )

        self.manager.release.set()

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 4
        )

        self.assertEqual(

            self.manager.max_active,

            4
        )

    async def test_32_shared_account(self):

        self.manager.delay = 0.05

        await self.service.start()

        for index in range(4):

            await self.add(

                device=f"device_{index}",

                account="shared_account"
            )

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 4
        )

        self.assertEqual(

            self.manager.max_active,

            1
        )

    async def test_33_storage_error(self):

        self.storage.error = RuntimeError(
            "Test storage failure"
        )

        await self.service.start()

        await self.add()

        await self.wait_until(

            lambda: sum(

                worker.get_info()[
                    "completed_jobs"
                ]

                for worker
                in self.service._workers

            ) == 1
        )

        status = (
            await self.service.get_device_status(

                "user_1",

                "device_1"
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

    async def test_34_read_error(self):

        self.manager.error = ConnectionError()

        await self.service.start()

        await self.add()

        await self.wait_until(

            lambda: sum(

                worker.get_info()[
                    "completed_jobs"
                ]

                for worker
                in self.service._workers

            ) == 1
        )

        status = (
            await self.service.get_device_status(

                "user_1",

                "device_1"
            )
        )

        self.assertEqual(

            status["failed_requests"],

            1
        )

        self.assertEqual(

            len(self.storage.results),

            0
        )

    async def test_35_maintenance(self):

        await self.service.start()

        self.assertTrue(

            await self.service.maintenance_once()
        )

        info = await self.service.get_info()

        self.assertEqual(

            info["maintenance_errors"],

            0
        )

    async def test_36_worker_recovery(self):

        await self.service.start()

        worker = self.service._workers[0]

        await worker.stop(
            graceful_timeout=0
        )

        self.assertFalse(

            worker.get_info()["running"]
        )

        await self.service.maintenance_once()

        self.assertTrue(

            worker.get_info()["running"]
        )

        info = await self.service.get_info()

        self.assertEqual(

            info["worker_restarts"],

            1
        )

    async def test_37_stop_service(self):

        await self.service.start()

        result = await self.service.stop(
            graceful_timeout=0
        )

        self.assertTrue(result["closed"])

        self.assertEqual(result["errors"], [])

        info = await self.service.get_info()

        self.assertFalse(info["running"])

        self.assertTrue(info["closed"])

    async def test_38_stop_active_workers(self):

        self.manager.release = asyncio.Event()

        await self.service.start()

        await self.add()

        await asyncio.wait_for(

            self.manager.entered.wait(),

            timeout=2
        )

        result = await self.service.stop(
            graceful_timeout=0
        )

        self.assertEqual(

            result["running_jobs"],

            0
        )

        self.assertEqual(

            self.manager.active,

            0
        )

        self.assertEqual(

            result["errors"],

            []
        )

    async def test_39_duplicate_stop(self):

        await self.service.start()

        await self.service.stop()

        result = await self.service.stop()

        self.assertTrue(result["closed"])

        self.assertEqual(result["errors"], [])

    async def test_40_closed_service(self):

        await self.service.start()

        await self.service.stop()

        with self.assertRaises(
            CollectorStateError
        ):

            await self.service.start()

    async def test_41_read_only(self):

        info = await self.service.get_info()

        self.assertTrue(info["read_only"])

        self.assertFalse(
            info["control_allowed"]
        )

        self.assertFalse(
            info["legacy_poller_modified"]
        )

    async def test_42_stop_clears_presence(self):

        await self.service.start()

        await self.add()

        await self.service.heartbeat(

            "user_1",

            "phone"
        )

        await self.service.stop(
            graceful_timeout=0
        )

        info = await self.service.get_info()

        self.assertEqual(

            info["registered_targets"],

            0
        )

        self.assertEqual(

            info["tracked_users"],

            0
        )

        self.assertEqual(

            info["presence"]["active_users"],

            0
        )

    async def test_43_presence_refresh(self):

        await self.service.start()

        await self.add()

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 1
        )

        await self.service.heartbeat(

            "user_1",

            "phone"
        )

        status = (
            await self.service.get_device_status(

                "user_1",

                "device_1"
            )
        )

        self.assertLessEqual(

            status["next_poll_in_seconds"],

            10
        )

        await self.service.disconnect_session(

            "user_1",

            "phone"
        )

        status = (
            await self.service.get_device_status(

                "user_1",

                "device_1"
            )
        )

        self.assertGreater(

            status["next_poll_in_seconds"],

            20
        )

    async def test_44_unload_clears_presence(self):

        await self.service.start()

        await self.add()

        await self.service.heartbeat(

            "user_1",

            "phone"
        )

        await self.service.unload_user(
            "user_1"
        )

        self.assertFalse(

            self.service.presence.is_active(
                "user_1"
            )
        )

    async def test_45_no_running_jobs_after_stop(self):

        await self.service.start()

        for index in range(8):

            await self.add(
                device=f"device_{index}"
            )

        await self.wait_until(

            lambda: len(
                self.storage.results
            ) == 8
        )

        result = await self.service.stop(
            graceful_timeout=0
        )

        self.assertEqual(

            result["running_jobs"],

            0
        )

        self.assertTrue(

            all(

                not worker["running"]

                for worker in result["workers"]
            )
        )


if __name__ == "__main__":

    suite = (

        unittest.TestLoader()

        .loadTestsFromTestCase(
            CollectorServiceTest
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

    print("COLLECTOR SERVICE TEST")

    print("TOTAL:", result.testsRun)

    print("PASSED:", passed)

    print("FAILED:", failed)

    print("SKIPPED:", len(result.skipped))

    print("=" * 50)

    raise SystemExit(

        0 if result.wasSuccessful() else 1
    )
