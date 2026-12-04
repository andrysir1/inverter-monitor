import asyncio

from uuid import uuid4
from dataclasses import replace

from app.database import database

from app.devices.storage import device_storage

from app.devices.base import DeviceOwnershipError

from app.cloud_accounts.storage import (
    cloud_account_storage
)

from app.cloud_accounts.base import (
    CloudAccountInfo
)

from app.discovery.base import (
    DiscoveryRequest,
    DiscoveredGateway,
    DiscoveredDevice,
    DiscoveryCandidate,
    DiscoveryVerification,
    DiscoveryResult,
    DiscoveryValidationError,
    DiscoveryOwnershipError
)

from app.discovery.registration import (
    discovery_registration
)


class RegistrationStorageTest:

    def __init__(self):

        self.passed = 0
        self.failed = 0

        self.created_users = []

        self.prefix = (
            "regtest_" + uuid4().hex
        )

    def check(self, name, condition):

        if condition:

            self.passed += 1

            print(
                "PASS:", name,
                flush=True
            )

        else:

            self.failed += 1

            print(
                "FAIL:", name,
                flush=True
            )

    async def expect_error(
        self,
        name,
        operation,
        expected_error
    ):

        try:

            await operation()

        except expected_error:

            self.check(name, True)

        else:

            self.check(name, False)

    async def create_user(self, suffix):

        user_id = (
            self.prefix + "_" + suffix
        )

        await database.pool.execute("""
            INSERT INTO users (
                id,
                username,
                email,
                password_hash,
                is_active
            )
            VALUES (
                $1, $2, $3, $4, TRUE
            )
        """,
            user_id,
            user_id,
            user_id + "@example.invalid",
            "disabled_test_password"
        )

        self.created_users.append(user_id)

        return user_id

    async def create_account(
        self,
        user_id,
        enabled=True,
        suffix="account"
    ):

        account = CloudAccountInfo(
            account_id=(
                self.prefix + "_" + suffix
            ),
            user_id=user_id,
            provider_id="dessmonitor",
            name="Temporary test account",
            enabled=enabled
        )

        return await (
            cloud_account_storage.register_account(
                user_id,
                account
            )
        )

    def build_discovery(
        self,
        user_id,
        account_id,
        address="1"
    ):

        request = DiscoveryRequest(
            request_id=uuid4().hex,
            user_id=user_id,
            connection_mode="cloud",
            provider_id="dessmonitor",
            cloud_account_id=account_id
        )

        gateway = DiscoveredGateway(
            external_gateway_id=(
                self.prefix + "_gateway"
            ),
            user_id=user_id,
            request_id=request.request_id,
            provider_id="dessmonitor",
            cloud_account_id=account_id
        )

        device = DiscoveredDevice(
            external_device_id=(
                self.prefix + "_inverter"
            ),
            user_id=user_id,
            request_id=request.request_id,
            connection_mode="cloud",
            provider_id="dessmonitor",
            cloud_account_id=account_id,
            external_gateway_id=(
                gateway.external_gateway_id
            ),
            device_type="hybrid_inverter",
            name="Temporary test inverter",
            device_code="2376",
            device_address=address,
            rated_power_w=4200,
            nominal_voltage=24,
            connection_parameters={
                "pn": gateway.external_gateway_id,
                "sn": self.prefix + "_inverter",
                "devcode": "2376",
                "devaddr": address
            }
        )

        candidate = DiscoveryCandidate(
            external_device_id=(
                device.external_device_id
            ),
            profile_id="anenji_4_2kw_24v",
            profile_version="1.0.0",
            protocol_id="modbus_rtu",
            manufacturer="ANENJI",
            model="4.2 kW 24 V",
            score=100
        )

        verification = DiscoveryVerification(
            external_device_id=(
                device.external_device_id
            ),
            user_id=user_id,
            request_id=request.request_id,
            profile_id=candidate.profile_id,
            protocol_id=candidate.protocol_id,
            compatible=True,
            verified=True,
            read_only=True,
            samples_checked=3
        )

        result = DiscoveryResult(
            request_id=request.request_id,
            user_id=user_id,
            adapter_id="dessmonitor",
            successful=True,
            complete=True,
            gateways=(gateway,),
            devices=(device,)
        )

        return {
            "user_id": user_id,
            "request": request,
            "result": result,
            "device": device,
            "candidate": candidate,
            "verification": verification,
            "confirmed": True
        }

    async def register(self, arguments):

        return await discovery_registration.register(
            **arguments
        )

    async def cleanup(self):

        for user_id in self.created_users:

            async with database.pool.acquire() as conn:

                async with conn.transaction():

                    await conn.execute("""
                        DELETE FROM device_connections
                        WHERE user_id = $1
                    """, user_id)

                    await conn.execute("""
                        DELETE FROM registered_devices
                        WHERE user_id = $1
                    """, user_id)

                    await conn.execute("""
                        DELETE FROM cloud_account_credential_refs
                        WHERE user_id = $1
                    """, user_id)

                    await conn.execute("""
                        DELETE FROM cloud_accounts
                        WHERE user_id = $1
                    """, user_id)

                    await conn.execute("""
                        DELETE FROM users
                        WHERE id = $1
                    """, user_id)

            remaining = await database.pool.fetchval("""
                SELECT
                    (SELECT COUNT(*) FROM users
                     WHERE id = $1)
                    +
                    (SELECT COUNT(*) FROM registered_devices
                     WHERE user_id = $1)
                    +
                    (SELECT COUNT(*) FROM device_connections
                     WHERE user_id = $1)
                    +
                    (SELECT COUNT(*) FROM cloud_accounts
                     WHERE user_id = $1)
                    +
                    (SELECT COUNT(*)
                     FROM cloud_account_credential_refs
                     WHERE user_id = $1)
            """, user_id)

            self.check(
                "Cleanup " + user_id,
                remaining == 0
            )

    async def run_tests(self):

        user_a = await self.create_user("a")

        user_b = await self.create_user("b")

        account_a = await self.create_account(
            user_a
        )

        account_b = await self.create_account(
            user_b
        )

        self.check(
            "01. Temporary users created",
            user_a != user_b
        )

        self.check(
            "02. Cloud account A saved",
            account_a.user_id == user_a
        )

        self.check(
            "03. Cloud account B saved",
            account_b.user_id == user_b
        )

        arguments_a = self.build_discovery(
            user_a,
            account_a.account_id
        )

        saved_a = await self.register(
            arguments_a
        )

        self.check(
            "04. Device registration",
            saved_a is not None
        )

        self.check(
            "05. Device ownership",
            saved_a.user_id == user_a
        )

        self.check(
            "06. Device initially disabled",
            saved_a.enabled is False
        )

        self.check(
            "07. Profile persisted",
            saved_a.profile_id
                == "anenji_4_2kw_24v"
        )

        self.check(
            "08. Profile version persisted",
            saved_a.profile_version == "1.0.0"
        )

        self.check(
            "09. Protocol persisted",
            saved_a.protocol_id == "modbus_rtu"
        )

        self.check(
            "10. Rated power persisted",
            saved_a.rated_power_w == 4200
        )

        self.check(
            "11. Nominal voltage persisted",
            saved_a.nominal_voltage == 24
        )

        self.check(
            "12. Verification persisted",
            saved_a.metadata.get(
                "discovery_verified"
            ) is True
        )

        self.check(
            "13. Control prohibited",
            saved_a.metadata.get(
                "control_allowed"
            ) is False
        )

        configuration = await (
            device_storage.get_device_configuration(
                user_a,
                saved_a.device_id
            )
        )

        connection = configuration["connection"]

        self.check(
            "14. Configuration restored",
            configuration["device"].device_id
                == saved_a.device_id
        )

        self.check(
            "15. Device adapter persisted",
            configuration["adapter_id"]
                == "profiled"
        )

        self.check(
            "16. Gateway adapter persisted",
            connection.gateway_adapter_id
                == "cloud"
        )

        self.check(
            "17. Cloud account reference",
            connection.cloud_account_id
                == account_a.account_id
        )

        self.check(
            "18. Connection ownership",
            connection.user_id == user_a
        )

        self.check(
            "19. Device address persisted",
            connection.device_address == "1"
        )

        self.check(
            "20. Device code persisted",
            connection.device_code == "2376"
        )

        self.check(
            "21. Connection parameters persisted",
            connection.parameters
                == arguments_a[
                    "device"
                ].connection_parameters
        )

        self.check(
            "22. No stored credential reference",
            connection.credential_reference is None
        )

        await self.expect_error(
            "23. Duplicate registration rejected",
            lambda: self.register(arguments_a),
            DiscoveryValidationError
        )

        devices = await device_storage.list_devices(
            user_a
        )

        self.check(
            "24. No duplicate device records",
            len(devices) == 1
        )

        await self.expect_error(
            "25. Foreign device access rejected",
            lambda: device_storage.get_device(
                user_b,
                saved_a.device_id
            ),
            DeviceOwnershipError
        )

        await self.expect_error(
            "26. Foreign connection access rejected",
            lambda: device_storage.get_connection(
                user_b,
                saved_a.device_id
            ),
            DeviceOwnershipError
        )

        await self.expect_error(
            "27. Foreign configuration rejected",
            lambda: (
                device_storage.get_device_configuration(
                    user_b,
                    saved_a.device_id
                )
            ),
            DeviceOwnershipError
        )

        arguments_b = self.build_discovery(
            user_b,
            account_b.account_id
        )

        saved_b = await self.register(
            arguments_b
        )

        self.check(
            "28. Second user registration",
            saved_b.user_id == user_b
        )

        self.check(
            "29. Separate device identities",
            saved_a.device_id != saved_b.device_id
        )

        devices_b = await (
            device_storage.list_devices(user_b)
        )

        self.check(
            "30. User device isolation",
            len(devices_b) == 1
            and devices_b[0].device_id
                == saved_b.device_id
        )

        second_arguments = self.build_discovery(
            user_a,
            account_a.account_id,
            address="2"
        )

        second_device = await self.register(
            second_arguments
        )

        self.check(
            "31. Multiple devices supported",
            second_device.device_id
                != saved_a.device_id
        )

        devices_a = await (
            device_storage.list_devices(user_a)
        )

        self.check(
            "32. Two devices stored",
            len(devices_a) == 2
        )

        enabled_devices = await (
            device_storage.list_devices(
                user_a,
                enabled_only=True
            )
        )

        self.check(
            "33. No automatic activation",
            len(enabled_devices) == 0
        )

        unconfirmed = dict(second_arguments)

        unconfirmed["confirmed"] = False

        await self.expect_error(
            "34. Confirmation required",
            lambda: self.register(unconfirmed),
            DiscoveryValidationError
        )

        unverified = dict(second_arguments)

        unverified["verification"] = replace(
            second_arguments["verification"],
            verified=False
        )

        await self.expect_error(
            "35. Unverified registration rejected",
            lambda: self.register(unverified),
            DiscoveryVerificationError
        )

        disabled_account = await self.create_account(
            user_a,
            enabled=False,
            suffix="disabled"
        )

        disabled_arguments = self.build_discovery(
            user_a,
            disabled_account.account_id,
            address="3"
        )

        await self.expect_error(
            "36. Disabled account rejected",
            lambda: self.register(
                disabled_arguments
            ),
            DiscoveryOwnershipError
        )

        renamed = await device_storage.rename_device(
            user_a,
            saved_a.device_id,
            "Renamed test inverter"
        )

        self.check(
            "37. Device rename supported",
            renamed.name == "Renamed test inverter"
        )

        restored = await (
            device_storage.get_device_configuration(
                user_a,
                saved_a.device_id
            )
        )

        self.check(
            "38. Renamed configuration restored",
            restored["device"].name
                == "Renamed test inverter"
        )

        self.check(
            "39. Connection unchanged after rename",
            restored["connection"].connection_id
                == connection.connection_id
        )

        summary = await (
            device_storage.get_user_summary(user_a)
        )

        self.check(
            "40. Final user summary",
            summary["registered_devices"] == 2
            and summary["enabled_devices"] == 0
            and summary["disabled_devices"] == 2
        )

    async def run(self):

        print(
            "REGISTRATION STORAGE TEST START",
            flush=True
        )

        try:

            await self.run_tests()

        except Exception as error:

            self.failed += 1

            print(
                "TEST ERROR:",
                type(error).__name__,
                str(error),
                flush=True
            )

        finally:

            await self.cleanup()

        total = self.passed + self.failed

        print(
            "REGISTRATION STORAGE TESTS:",
            self.passed,
            "/",
            total,
            flush=True
        )

        print(
            "FAILED:",
            self.failed,
            flush=True
        )

        return (
            self.failed == 0
            and self.passed == 42
        )


async def main():

    await database.connect()

    try:

        test = RegistrationStorageTest()

        return await test.run()

    finally:

        await database.close()


if __name__ == "__main__":

    from app.discovery.base import (
        DiscoveryVerificationError
    )

    raise SystemExit(
        0 if asyncio.run(main()) else 1
    )
