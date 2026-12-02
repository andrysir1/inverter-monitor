from uuid import uuid4

from dataclasses import replace

from asyncpg import UniqueViolationError

from app.database import database

from app.devices.storage import device_storage

from app.devices.base import (
    DeviceInfo,
    DeviceConnection,
    DeviceOwnershipError,
    DeviceCapabilityError
)


class DeviceStorageTest:

    def __init__(self):

        self.passed = 0
        self.failed = 0
        self.last_result = None

    def check(self, condition, name):

        if not condition:

            raise AssertionError(name)

        self.passed += 1

        print(
            f"STORAGE TEST | {name}: OK",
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

    async def create_test_user(self, user_id):

        await database.pool.execute("""
            INSERT INTO users (
                id,
                username,
                email,
                password_hash,
                is_active,
                email_verified
            )
            VALUES (
                $1, $2, $3, $4, TRUE, FALSE
            )
        """,
            user_id,
            user_id,
            f"{user_id}@example.invalid",
            "TEST_ACCOUNT_LOGIN_DISABLED"
        )

    def make_device(
        self,
        user_id,
        device_id,
        connection_id
    ):

        device = DeviceInfo(
            device_id=device_id,
            user_id=user_id,
            device_type="hybrid_inverter",
            name="Storage test inverter",
            manufacturer="ANENJI",
            model="4.2 kW 24 V",
            rated_power_w=4200,
            nominal_voltage=24.0,
            profile_id="anenji_4_2kw_24v",
            profile_version="1.0.0",
            protocol_id="modbus_rtu",
            enabled=True,
            metadata={
                "test": True,
                "battery_capacity_ah": 60
            }
        )

        connection = DeviceConnection(
            connection_id=connection_id,
            device_id=device_id,
            user_id=user_id,
            connection_mode="cloud",
            provider_id="dessmonitor",
            cloud_account_id=f"cloud_{user_id}",
            transport_id="http",
            gateway_id=f"gateway_{user_id}",
            gateway_adapter_id="cloud",
            external_device_id=device_id,
            device_address="1",
            device_code="2376",
            parameters={
                "poll_interval": 10
            }
        )

        return device, connection

    async def run(self):

        self.passed = 0
        self.failed = 0

        suffix = uuid4().hex[:16]

        user_a = f"sta_{suffix}"
        user_b = f"stb_{suffix}"

        created_users = []

        stage = "initialization"

        print(
            "DEVICE STORAGE TEST STARTED",
            flush=True
        )

        try:

            stage = "database tables"

            await device_storage.create_tables()

            self.check(
                True,
                "Storage tables initialized"
            )

            stage = "test users"

            await self.create_test_user(user_a)
            created_users.append(user_a)

            await self.create_test_user(user_b)
            created_users.append(user_b)

            self.check(
                True,
                "Two test users created"
            )

            device_a, connection_a = (
                self.make_device(
                    user_a,
                    "device_1",
                    "connection_1"
                )
            )

            device_b, connection_b = (
                self.make_device(
                    user_a,
                    "device_2",
                    "connection_2"
                )
            )

            device_c, connection_c = (
                self.make_device(
                    user_b,
                    "device_1",
                    "connection_1"
                )
            )

            stage = "device registration"

            for device, connection in (
                (device_a, connection_a),
                (device_b, connection_b),
                (device_c, connection_c)
            ):

                saved = await device_storage.register_device(
                    user_id=device.user_id,
                    adapter_id="profiled",
                    device=device,
                    connection=connection
                )

                self.check(
                    saved == device,
                    "Device registration and readback"
                )

            stage = "configuration recovery"

            config = (
                await device_storage.get_device_configuration(
                    user_a,
                    "device_1"
                )
            )

            self.check(
                config["adapter_id"] == "profiled",
                "Adapter ID recovered"
            )

            self.check(
                config["device"] == device_a,
                "Complete device information recovered"
            )

            self.check(
                config["connection"] == connection_a,
                "Complete connection recovered"
            )

            self.check(
                await device_storage.get_adapter_id(
                    user_a,
                    "device_1"
                ) == "profiled",
                "Adapter lookup"
            )

            self.check(
                await device_storage.get_connection(
                    user_a,
                    "device_1"
                ) == connection_a,
                "Connection lookup"
            )

            stage = "user isolation"

            devices_a = await device_storage.list_devices(
                user_a
            )

            devices_b = await device_storage.list_devices(
                user_b
            )

            self.check(
                len(devices_a) == 2,
                "Multiple devices per user"
            )

            self.check(
                len(devices_b) == 1,
                "Separate user device list"
            )

            self.check(
                all(
                    item.user_id == user_a
                    for item in devices_a
                ),
                "Device ownership isolation"
            )

            self.check(
                devices_b[0].user_id == user_b,
                "Identical IDs isolated by user"
            )

            await self.expect_error(
                device_storage.get_device(
                    user_b,
                    "device_2"
                ),
                DeviceOwnershipError,
                "Foreign device access blocked"
            )

            await self.expect_error(
                device_storage.get_connection(
                    user_b,
                    "device_2"
                ),
                DeviceOwnershipError,
                "Foreign connection access blocked"
            )

            await self.expect_error(
                device_storage.get_device_configuration(
                    user_b,
                    "device_2"
                ),
                DeviceOwnershipError,
                "Foreign configuration blocked"
            )

            await self.expect_error(
                device_storage.rename_device(
                    user_b,
                    "device_2",
                    "Unauthorized rename"
                ),
                DeviceOwnershipError,
                "Foreign rename blocked"
            )

            await self.expect_error(
                device_storage.set_enabled(
                    user_b,
                    "device_2",
                    False
                ),
                DeviceOwnershipError,
                "Foreign status change blocked"
            )

            await self.expect_error(
                device_storage.remove_device(
                    user_b,
                    "device_2"
                ),
                DeviceOwnershipError,
                "Foreign removal blocked"
            )

            await self.expect_error(
                device_storage.register_device(
                    user_id=user_b,
                    adapter_id="profiled",
                    device=device_a,
                    connection=connection_a
                ),
                DeviceOwnershipError,
                "Invalid owner registration blocked"
            )

            stage = "duplicate protection"

            await self.expect_error(
                device_storage.register_device(
                    user_id=user_a,
                    adapter_id="profiled",
                    device=device_a,
                    connection=connection_a
                ),
                UniqueViolationError,
                "Duplicate device blocked"
            )

            duplicate_device, duplicate_connection = (
                self.make_device(
                    user_a,
                    "device_3",
                    "connection_1"
                )
            )

            await self.expect_error(
                device_storage.register_device(
                    user_id=user_a,
                    adapter_id="profiled",
                    device=duplicate_device,
                    connection=duplicate_connection
                ),
                UniqueViolationError,
                "Duplicate connection blocked"
            )

            await self.expect_error(
                device_storage.get_device(
                    user_a,
                    "device_3"
                ),
                DeviceOwnershipError,
                "Failed registration rolled back"
            )

            stage = "metadata protection"

            unsafe_device, unsafe_connection = (
                self.make_device(
                    user_a,
                    "device_4",
                    "connection_4"
                )
            )

            await self.expect_error(
                device_storage.register_device(
                    user_id=user_a,
                    adapter_id="profiled",
                    device=replace(
                        unsafe_device,
                        metadata={
                            "password": "dummy_value"
                        }
                    ),
                    connection=unsafe_connection
                ),
                DeviceCapabilityError,
                "Sensitive metadata key blocked"
            )

            await self.expect_error(
                device_storage.register_device(
                    user_id=user_a,
                    adapter_id="profiled",
                    device=unsafe_device,
                    connection=replace(
                        unsafe_connection,
                        parameters={
                            "nested": {
                                "access_token": "dummy"
                            }
                        }
                    )
                ),
                DeviceCapabilityError,
                "Nested sensitive parameter blocked"
            )

            stage = "device settings"

            renamed = await device_storage.rename_device(
                user_a,
                "device_1",
                "My test inverter"
            )

            self.check(
                renamed.name == "My test inverter",
                "Device renamed"
            )

            disabled = await device_storage.set_enabled(
                user_a,
                "device_1",
                False
            )

            self.check(
                disabled.enabled is False,
                "Device disabled"
            )

            enabled_devices = (
                await device_storage.list_devices(
                    user_a,
                    enabled_only=True
                )
            )

            self.check(
                len(enabled_devices) == 1
                and enabled_devices[0].device_id
                == "device_2",
                "Enabled device filtering"
            )

            summary = (
                await device_storage.get_user_summary(
                    user_a
                )
            )

            self.check(
                summary["registered_devices"] == 2
                and summary["enabled_devices"] == 1
                and summary["disabled_devices"] == 1,
                "User storage summary"
            )

            enabled = await device_storage.set_enabled(
                user_a,
                "device_1",
                True
            )

            self.check(
                enabled.enabled is True,
                "Device enabled again"
            )

            stage = "device removal"

            removed = await device_storage.remove_device(
                user_a,
                "device_1"
            )

            self.check(
                removed is True,
                "Device removed"
            )

            await self.expect_error(
                device_storage.get_device(
                    user_a,
                    "device_1"
                ),
                DeviceOwnershipError,
                "Removed device unavailable"
            )

            connection_exists = (
                await database.pool.fetchval("""
                    SELECT EXISTS (
                        SELECT 1
                        FROM device_connections
                        WHERE user_id = $1
                        AND device_id = $2
                    )
                """,
                    user_a,
                    "device_1"
                )
            )

            self.check(
                not connection_exists,
                "Connection cascade removal"
            )

            other_device = await device_storage.get_device(
                user_b,
                "device_1"
            )

            self.check(
                other_device == device_c,
                "Other user device preserved"
            )

            stage = "connection reuse"

            saved = await device_storage.register_device(
                user_id=user_a,
                adapter_id="profiled",
                device=device_a,
                connection=connection_a
            )

            self.check(
                saved == device_a,
                "Connection reusable after removal"
            )

        except Exception as error:

            self.failed += 1

            print(
                "STORAGE TEST ERROR"
                f" | Stage={stage}"
                f" | Type={type(error).__name__}",
                flush=True
            )

        finally:

            cleanup_errors = 0

            for user_id in created_users:

                try:

                    async with database.pool.acquire() as conn:

                        async with conn.transaction():

                            await conn.execute("""
                                DELETE FROM users
                                WHERE id = $1
                            """, user_id)

                            remaining = await conn.fetchval("""
                                SELECT
                                    (
                                        SELECT COUNT(*)
                                        FROM registered_devices
                                        WHERE user_id = $1
                                    )
                                    +
                                    (
                                        SELECT COUNT(*)
                                        FROM device_connections
                                        WHERE user_id = $1
                                    )
                                    +
                                    (
                                        SELECT COUNT(*)
                                        FROM users
                                        WHERE id = $1
                                    )
                            """, user_id)

                            if remaining != 0:

                                raise RuntimeError(
                                    "Test cleanup incomplete"
                                )

                except Exception as error:

                    cleanup_errors += 1

                    print(
                        "STORAGE TEST CLEANUP ERROR"
                        f" | Type={type(error).__name__}",
                        flush=True
                    )

            if cleanup_errors:

                self.failed += cleanup_errors

            elif len(created_users) == 2:

                self.check(
                    True,
                    "All test records removed"
                )

        success = self.failed == 0

        self.last_result = {
            "status": "passed" if success else "failed",
            "passed": self.passed,
            "failed": self.failed
        }

        print(
            "STORAGE TEST SUMMARY"
            f" | Passed={self.passed}"
            f" | Failed={self.failed}",
            flush=True
        )

        if success:

            print(
                "DEVICE STORAGE TEST COMPLETE: ALL PASSED",
                flush=True
            )

        else:

            print(
                "DEVICE STORAGE TEST COMPLETE: REVIEW REQUIRED",
                flush=True
            )

        return self.last_result


device_storage_test = DeviceStorageTest()
