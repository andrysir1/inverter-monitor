import asyncio

from unittest.mock import AsyncMock, patch

from app.devices.base import (
    Device,
    DeviceInfo,
    DeviceConnection,
    DeviceMeasurement,
    DeviceStatus,
    DeviceVerification,
    DeviceOwnershipError,
    DeviceCapabilityError,
    DeviceConnectionError,
    DeviceResponseError
)

from app.devices.manager import DeviceManager


class TestDevice(Device):

    device_adapter_id = "test_device"
    device_adapter_name = "Test Device"
    device_adapter_version = "1.0.0"

    def __init__(self, device, connection):

        self.validate_device(device)

        self.validate_connection(
            device,
            connection
        )

        self.device = device
        self.connection = connection

        self.connected = False
        self.verified = False

        self.active_reads = 0
        self.maximum_active_reads = 0
        self.read_count = 0

    async def connect(self):

        self.connected = True

    async def disconnect(self):

        self.connected = False
        self.verified = False

    async def get_device_info(self):

        return self.device

    async def get_status(self):

        return DeviceStatus(
            device_id=self.device.device_id,
            online=True if self.connected else None,
            connected=self.connected,
            verified=self.verified
        )

    async def verify(self):

        await self.connect()

        self.verified = True

        return DeviceVerification(
            device_id=self.device.device_id,
            compatible=True,
            profile_id=self.device.profile_id,
            protocol_id=self.device.protocol_id
        )

    async def read(self):

        if not self.verified:

            raise DeviceCapabilityError(
                "Device not verified"
            )

        self.active_reads += 1

        self.maximum_active_reads = max(
            self.maximum_active_reads,
            self.active_reads
        )

        try:

            await asyncio.sleep(0.02)

            self.read_count += 1

            power = self.device.metadata.get(
                "test_power",
                0
            )

            measurement = DeviceMeasurement(
                device_id=self.device.device_id,
                user_id=self.device.user_id,
                values={
                    "solar_power": power,
                    "load_power": 400
                },
                response_ms=20,
                profile_id=self.device.profile_id,
                protocol_id=self.device.protocol_id
            )

            self.validate_measurement(
                self.device,
                measurement
            )

            return measurement

        finally:

            self.active_reads -= 1


class DeviceManagerTest:

    def __init__(self):

        self.passed = 0
        self.failed = 0
        self.last_result = None

    def check(self, condition, name):

        if not condition:

            self.failed += 1

            print(
                f"MANAGER TEST | {name}: ERROR",
                flush=True
            )

            raise AssertionError(name)

        self.passed += 1

        print(
            f"MANAGER TEST | {name}: OK",
            flush=True
        )

    async def expect_error(
        self,
        operation,
        expected_error,
        name
    ):

        try:

            await operation

        except expected_error:

            self.check(True, name)
            return

        self.check(False, name)

    def make_device(
        self,
        user_id,
        device_id,
        connection_id,
        power
    ):

        device = DeviceInfo(
            device_id=device_id,
            user_id=user_id,
            device_type="hybrid_inverter",
            name="Virtual inverter",
            manufacturer="ANENJI",
            model="Test device",
            profile_id="anenji_4_2kw_24v",
            profile_version="1.0.0",
            protocol_id="modbus_rtu",
            enabled=True,
            metadata={
                "test_power": power
            }
        )

        connection = DeviceConnection(
            connection_id=connection_id,
            device_id=device_id,
            user_id=user_id,
            connection_mode="cloud",
            provider_id="dessmonitor",
            cloud_account_id=f"account_{user_id}",
            external_device_id=device_id,
            device_address="1",
            device_code="2376"
        )

        return device, connection

    async def run(self):

        self.passed = 0
        self.failed = 0

        manager = DeviceManager()

        created_devices = {}

        stage = "initialization"

        def create_test_device(
            adapter_id,
            device,
            connection,
            user_id,
            **parameters
        ):

            instance = TestDevice(
                device,
                connection
            )

            instance.validate_ownership(
                device,
                user_id
            )

            created_devices[
                (user_id, device.device_id)
            ] = instance

            return instance

        print(
            "DEVICE MANAGER TEST STARTED",
            flush=True
        )

        try:

            with patch(
                "app.devices.manager.device_loader.create_device",
                side_effect=create_test_device
            ):

                stage = "device registration"

                device_a, connection_a = (
                    self.make_device(
                        "test_user_a",
                        "device_1",
                        "connection_1",
                        600
                    )
                )

                device_b, connection_b = (
                    self.make_device(
                        "test_user_a",
                        "device_2",
                        "connection_2",
                        800
                    )
                )

                device_c, connection_c = (
                    self.make_device(
                        "test_user_b",
                        "device_3",
                        "connection_3",
                        1200
                    )
                )

                for device, connection in (
                    (device_a, connection_a),
                    (device_b, connection_b),
                    (device_c, connection_c)
                ):

                    await manager.register_device(
                        user_id=device.user_id,
                        adapter_id="test_device",
                        device_info=device,
                        connection=connection,
                        internal_test=True
                    )

                self.check(
                    len(created_devices) == 3,
                    "Three devices registered"
                )

                stage = "user isolation"

                user_a_devices = (
                    await manager.list_devices(
                        "test_user_a"
                    )
                )

                user_b_devices = (
                    await manager.list_devices(
                        "test_user_b"
                    )
                )

                self.check(
                    len(user_a_devices) == 2,
                    "Multiple devices per user"
                )

                self.check(
                    len(user_b_devices) == 1,
                    "User device isolation"
                )

                self.check(
                    all(
                        device.user_id == "test_user_a"
                        for device in user_a_devices
                    ),
                    "Device ownership in list"
                )

                await self.expect_error(
                    manager.get_device_info(
                        "test_user_b",
                        "device_1"
                    ),
                    DeviceOwnershipError,
                    "Foreign device access blocked"
                )

                await self.expect_error(
                    manager.read_device(
                        "test_user_b",
                        "device_1"
                    ),
                    DeviceOwnershipError,
                    "Foreign device reading blocked"
                )

                await self.expect_error(
                    manager.unregister_device(
                        "test_user_b",
                        "device_1"
                    ),
                    DeviceOwnershipError,
                    "Foreign device removal blocked"
                )

                await self.expect_error(
                    manager.register_device(
                        user_id="test_user_b",
                        adapter_id="test_device",
                        device_info=device_a,
                        connection=connection_a,
                        internal_test=True
                    ),
                    DeviceOwnershipError,
                    "Invalid owner registration blocked"
                )

                stage = "duplicate protection"

                await self.expect_error(
                    manager.register_device(
                        user_id="test_user_a",
                        adapter_id="test_device",
                        device_info=device_a,
                        connection=connection_a,
                        internal_test=True
                    ),
                    DeviceCapabilityError,
                    "Duplicate device blocked"
                )

                duplicate_device, duplicate_connection = (
                    self.make_device(
                        "test_user_a",
                        "device_4",
                        "connection_1",
                        900
                    )
                )

                await self.expect_error(
                    manager.register_device(
                        user_id="test_user_a",
                        adapter_id="test_device",
                        device_info=duplicate_device,
                        connection=duplicate_connection,
                        internal_test=True
                    ),
                    DeviceCapabilityError,
                    "Duplicate connection blocked"
                )

                stage = "connection and verification"

                await self.expect_error(
                    manager.read_device(
                        "test_user_a",
                        "device_1"
                    ),
                    DeviceCapabilityError,
                    "Unverified reading blocked"
                )

                await manager.connect_device(
                    "test_user_a",
                    "device_1"
                )

                status = await manager.get_device_status(
                    "test_user_a",
                    "device_1"
                )

                self.check(
                    status.connected,
                    "Device connection"
                )

                for device in (
                    device_a,
                    device_b,
                    device_c
                ):

                    verification = (
                        await manager.verify_device(
                            device.user_id,
                            device.device_id
                        )
                    )

                    self.check(
                        verification.compatible,
                        f"Verification {device.device_id}"
                    )

                stage = "independent measurements"

                results = await asyncio.gather(
                    manager.read_device(
                        "test_user_a",
                        "device_1"
                    ),
                    manager.read_device(
                        "test_user_a",
                        "device_2"
                    ),
                    manager.read_device(
                        "test_user_b",
                        "device_3"
                    )
                )

                self.check(
                    [
                        result.values["solar_power"]
                        for result in results
                    ] == [600, 800, 1200],
                    "Independent device measurements"
                )

                self.check(
                    [
                        result.user_id
                        for result in results
                    ] == [
                        "test_user_a",
                        "test_user_a",
                        "test_user_b"
                    ],
                    "Measurement ownership"
                )

                stage = "concurrent operations"

                await asyncio.gather(
                    *[
                        manager.read_device(
                            "test_user_a",
                            "device_1"
                        )
                        for _ in range(5)
                    ]
                )

                instance = created_devices[
                    ("test_user_a", "device_1")
                ]

                self.check(
                    instance.maximum_active_reads == 1,
                    "Concurrent operations serialized"
                )

                self.check(
                    instance.read_count == 6,
                    "All queued readings completed"
                )

                stage = "measurement protection"

                invalid_measurement = DeviceMeasurement(
                    device_id="device_1",
                    user_id="test_user_b",
                    values={
                        "solar_power": 600
                    }
                )

                with patch.object(
                    instance,
                    "read",
                    new=AsyncMock(
                        return_value=invalid_measurement
                    )
                ):

                    await self.expect_error(
                        manager.read_device(
                            "test_user_a",
                            "device_1"
                        ),
                        DeviceOwnershipError,
                        "Foreign measurement blocked"
                    )

                wrong_device_measurement = DeviceMeasurement(
                    device_id="device_2",
                    user_id="test_user_a",
                    values={
                        "solar_power": 600
                    }
                )

                with patch.object(
                    instance,
                    "read",
                    new=AsyncMock(
                        return_value=wrong_device_measurement
                    )
                ):

                    await self.expect_error(
                        manager.read_device(
                            "test_user_a",
                            "device_1"
                        ),
                        DeviceOwnershipError,
                        "Wrong device measurement blocked"
                    )

                with patch.object(
                    instance,
                    "read",
                    new=AsyncMock(
                        return_value=None
                    )
                ):

                    await self.expect_error(
                        manager.read_device(
                            "test_user_a",
                            "device_1"
                        ),
                        DeviceResponseError,
                        "Invalid measurement type blocked"
                    )

                empty_measurement = DeviceMeasurement(
                    device_id="device_1",
                    user_id="test_user_a",
                    values={}
                )

                with patch.object(
                    instance,
                    "read",
                    new=AsyncMock(
                        return_value=empty_measurement
                    )
                ):

                    await self.expect_error(
                        manager.read_device(
                            "test_user_a",
                            "device_1"
                        ),
                        DeviceResponseError,
                        "Empty measurement blocked"
                    )

                stage = "control protection"

                await self.expect_error(
                    manager.execute_operation(
                        "test_user_a",
                        "device_1",
                        "execute_control"
                    ),
                    DeviceCapabilityError,
                    "Control operation blocked"
                )

                stage = "user summary"

                summary = await manager.get_user_summary(
                    "test_user_a"
                )

                self.check(
                    summary["registered_devices"] == 2
                    and summary["connected_devices"] == 2
                    and summary["verified_devices"] == 2
                    and summary["online_devices"] == 2,
                    "User device summary"
                )

                stage = "device disconnection"

                await manager.disconnect_device(
                    "test_user_a",
                    "device_1"
                )

                status = await manager.get_device_status(
                    "test_user_a",
                    "device_1"
                )

                self.check(
                    not status.connected
                    and not status.verified,
                    "Device disconnection"
                )

                stage = "device removal"

                await manager.unregister_device(
                    "test_user_a",
                    "device_1"
                )

                remaining = await manager.list_devices(
                    "test_user_a"
                )

                self.check(
                    len(remaining) == 1,
                    "Device removal"
                )

                await self.expect_error(
                    manager.get_device_info(
                        "test_user_a",
                        "device_1"
                    ),
                    DeviceOwnershipError,
                    "Removed device unavailable"
                )

                await manager.register_device(
                    user_id="test_user_a",
                    adapter_id="test_device",
                    device_info=device_a,
                    connection=connection_a,
                    internal_test=True
                )

                self.check(
                    len(
                        await manager.list_devices(
                            "test_user_a"
                        )
                    ) == 2,
                    "Connection reusable after removal"
                )

                stage = "manager shutdown"

                shutdown = await manager.shutdown()

                self.check(
                    shutdown["removed_devices"] == 3
                    and shutdown["disconnect_errors"] == 0,
                    "Manager shutdown"
                )

                self.check(
                    not await manager.list_devices(
                        "test_user_a"
                    )
                    and not await manager.list_devices(
                        "test_user_b"
                    ),
                    "All devices removed"
                )

                await self.expect_error(
                    manager.register_device(
                        user_id="test_user_a",
                        adapter_id="test_device",
                        device_info=device_a,
                        connection=connection_a,
                        internal_test=True
                    ),
                    DeviceConnectionError,
                    "Registration after shutdown blocked"
                )

        except Exception as error:

            if self.failed == 0:
                self.failed += 1

            print(
                "MANAGER TEST ERROR"
                f" | Stage={stage}"
                f" | Type={type(error).__name__}",
                flush=True
            )

        finally:

            cleanup = await manager.shutdown()

            if cleanup["disconnect_errors"]:

                self.failed += 1

                print(
                    "MANAGER TEST CLEANUP ERROR",
                    flush=True
                )

        success = self.failed == 0

        self.last_result = {
            "status": "passed" if success else "failed",
            "passed": self.passed,
            "failed": self.failed
        }

        print(
            "MANAGER TEST SUMMARY"
            f" | Passed={self.passed}"
            f" | Failed={self.failed}",
            flush=True
        )

        if success:

            print(
                "DEVICE MANAGER TEST COMPLETE: ALL PASSED",
                flush=True
            )

        else:

            print(
                "DEVICE MANAGER TEST COMPLETE: REVIEW REQUIRED",
                flush=True
            )

        return self.last_result


device_manager_test = DeviceManagerTest()
