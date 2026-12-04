import asyncio
import unittest

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app.devices.restore import (
    DeviceRestore,
    DeviceRestoreError
)

from app.devices.base import DeviceOwnershipError


class RestoreTests(unittest.IsolatedAsyncioTestCase):

    def setUp(self):

        self.user_id = "test_user"
        self.device_id = "test_inverter"

        self.account = SimpleNamespace(
            user_id=self.user_id,
            provider_id="dessmonitor",
            enabled=True
        )

        self.device = SimpleNamespace(
            user_id=self.user_id,
            device_id=self.device_id,
            enabled=True,
            device_type="hybrid_inverter",
            profile_id="anenji_4_2kw_24v",
            profile_version="1.0.0",
            protocol_id="modbus_rtu",
            metadata={
                "discovery_verified": True,
                "control_allowed": False
            }
        )

        self.connection = SimpleNamespace(
            user_id=self.user_id,
            device_id=self.device_id,
            cloud_account_id="test_account",
            provider_id="dessmonitor",
            connection_mode="cloud",
            gateway_id="test_gateway",
            gateway_adapter_id="cloud",
            external_device_id="external_inverter",
            device_address="1",
            device_code="2376",
            parameters={
                "pn": "test_gateway",
                "sn": "external_inverter",
                "devaddr": "1",
                "devcode": "2376"
            }
        )

        self.configuration = {
            "device": self.device,
            "connection": self.connection,
            "adapter_id": "profiled"
        }

        self.account_service = SimpleNamespace(
            get_account=AsyncMock(
                return_value=self.account
            ),
            read_credential=AsyncMock(
                side_effect=self.read_credential
            )
        )

        self.storage = SimpleNamespace(
            get_device_configuration=AsyncMock(
                return_value=self.configuration
            ),
            list_devices=AsyncMock(
                return_value=[self.device]
            )
        )

        self.manager = SimpleNamespace(
            get_device_info=AsyncMock(
                side_effect=DeviceOwnershipError(
                    "Device unavailable"
                )
            ),
            register_device=AsyncMock(),
            unregister_device=AsyncMock(
                return_value=True
            ),
            verify_device=AsyncMock(
                return_value=SimpleNamespace(
                    compatible=True
                )
            ),
            get_device_status=AsyncMock(
                return_value=SimpleNamespace(
                    connected=True,
                    verified=True
                )
            )
        )

        self.provider = SimpleNamespace(
            authenticate=AsyncMock(
                return_value=True
            ),
            close=AsyncMock()
        )

        self.gateway = SimpleNamespace(
            register_device=Mock(),
            disconnect=AsyncMock()
        )

        self.restore = DeviceRestore(
            account_service=self.account_service,
            manager=self.manager,
            storage=self.storage
        )

    async def read_credential(
        self,
        user_id,
        account_id,
        credential_type
    ):

        credentials = {
            "username": "synthetic_user",
            "password_hash": "a" * 40
        }

        return credentials[credential_type]

    def validate(self):

        return self.restore.validate_configuration(
            self.user_id,
            self.device_id,
            self.configuration
        )

    async def get_provider(self):

        return await self.restore.get_provider(
            self.user_id,
            self.connection
        )

    async def restore_device(self):

        with patch(
            "app.devices.restore."
            "profile_loader.get_profile",
            return_value={
                "profile_version": "1.0.0"
            }
        ), patch(
            "app.devices.restore."
            "protocol_loader.get_protocol",
            return_value=Mock()
        ), patch(
            "app.devices.restore."
            "cloud_loader.create_provider",
            return_value=self.provider
        ), patch.object(
            self.restore,
            "build_route",
            return_value=(
                self.gateway,
                Mock()
            )
        ):

            return await self.restore.restore_device(
                self.user_id,
                self.device_id
            )

    # CONFIGURATION VALIDATION

    def test_01_valid_configuration(self):

        device, connection = self.validate()

        self.assertIs(device, self.device)
        self.assertIs(connection, self.connection)

    def test_02_wrong_device_owner(self):

        self.device.user_id = "another_user"

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_03_wrong_connection_owner(self):

        self.connection.user_id = "another_user"

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_04_wrong_device_identity(self):

        self.device.device_id = "another_device"

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_05_wrong_connection_identity(self):

        self.connection.device_id = "another_device"

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_06_disabled_device(self):

        self.device.enabled = False

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_07_unknown_adapter(self):

        self.configuration["adapter_id"] = "unknown"

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_08_unsupported_connection(self):

        self.connection.connection_mode = "direct"

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_09_missing_account(self):

        self.connection.cloud_account_id = None

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_10_missing_gateway(self):

        self.connection.gateway_id = None

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_11_wrong_gateway_adapter(self):

        self.connection.gateway_adapter_id = "unknown"

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_12_unverified_device(self):

        self.device.metadata["discovery_verified"] = False

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_13_control_enabled(self):

        self.device.metadata["control_allowed"] = True

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    def test_14_control_flag_missing(self):

        self.device.metadata.pop("control_allowed")

        with self.assertRaises(DeviceRestoreError):
            self.validate()

    # CLOUD AUTHORIZATION

    async def test_15_cloud_authorization(self):

        with patch(
            "app.devices.restore."
            "cloud_loader.create_provider",
            return_value=self.provider
        ) as factory:

            result = await self.get_provider()

        self.assertIs(result, self.provider)

        factory.assert_called_once_with(
            "dessmonitor",
            username="synthetic_user",
            password_hash="a" * 40
        )

        self.provider.authenticate.assert_awaited_once()

    async def test_16_credentials_from_vault(self):

        with patch(
            "app.devices.restore."
            "cloud_loader.create_provider",
            return_value=self.provider
        ):

            await self.get_provider()

        self.assertEqual(
            self.account_service.read_credential.await_count,
            2
        )

        self.account_service.read_credential.assert_any_await(
            self.user_id,
            "test_account",
            "username"
        )

        self.account_service.read_credential.assert_any_await(
            self.user_id,
            "test_account",
            "password_hash"
        )

    async def test_17_provider_reuse(self):

        with patch(
            "app.devices.restore."
            "cloud_loader.create_provider",
            return_value=self.provider
        ) as factory:

            first = await self.get_provider()
            second = await self.get_provider()

        self.assertIs(first, second)
        factory.assert_called_once()

        self.provider.authenticate.assert_awaited_once()

    async def test_18_disabled_account(self):

        self.account.enabled = False

        with self.assertRaises(DeviceRestoreError):
            await self.get_provider()

    async def test_19_wrong_account_owner(self):

        self.account.user_id = "another_user"

        with self.assertRaises(DeviceRestoreError):
            await self.get_provider()

    async def test_20_wrong_account_provider(self):

        self.account.provider_id = "another_provider"

        with self.assertRaises(DeviceRestoreError):
            await self.get_provider()

    async def test_21_unsupported_provider(self):

        self.account.provider_id = "unknown"
        self.connection.provider_id = "unknown"

        with self.assertRaises(DeviceRestoreError):
            await self.get_provider()

    async def test_22_vault_failure(self):

        self.account_service.read_credential.side_effect = (
            RuntimeError("Synthetic vault error")
        )

        with self.assertRaises(RuntimeError):
            await self.get_provider()

        self.assertEqual(len(self.restore.providers), 0)

    async def test_23_authentication_failure(self):

        self.provider.authenticate.side_effect = (
            RuntimeError("Synthetic authentication error")
        )

        with patch(
            "app.devices.restore."
            "cloud_loader.create_provider",
            return_value=self.provider
        ):

            with self.assertRaises(RuntimeError):
                await self.get_provider()

        self.provider.close.assert_awaited_once()

        self.assertEqual(len(self.restore.providers), 0)

    async def test_24_account_disabled_after_cache(self):

        with patch(
            "app.devices.restore."
            "cloud_loader.create_provider",
            return_value=self.provider
        ):

            await self.get_provider()

            self.account.enabled = False

            with self.assertRaises(DeviceRestoreError):
                await self.get_provider()

    async def test_25_separate_accounts(self):

        second_provider = SimpleNamespace(
            authenticate=AsyncMock(),
            close=AsyncMock()
        )

        with patch(
            "app.devices.restore."
            "cloud_loader.create_provider",
            side_effect=[
                self.provider,
                second_provider
            ]
        ):

            first = await self.get_provider()

            self.connection.cloud_account_id = (
                "second_account"
            )

            second = await self.get_provider()

        self.assertIsNot(first, second)
        self.assertEqual(len(self.restore.providers), 2)

    async def test_26_separate_users(self):

        second_provider = SimpleNamespace(
            authenticate=AsyncMock(),
            close=AsyncMock()
        )

        with patch(
            "app.devices.restore."
            "cloud_loader.create_provider",
            side_effect=[
                self.provider,
                second_provider
            ]
        ):

            first = await self.get_provider()

            self.account.user_id = "second_user"

            second = await self.restore.get_provider(
                "second_user",
                self.connection
            )

        self.assertIsNot(first, second)
        self.assertEqual(len(self.restore.providers), 2)

    # DEVICE ROUTING

    def build_route(self):

        return self.restore.build_route(
            self.device,
            self.connection,
            self.provider
        )

    def test_27_missing_pn(self):

        self.connection.parameters.pop("pn")

        with self.assertRaises(DeviceRestoreError):
            self.build_route()

    def test_28_missing_sn(self):

        self.connection.parameters.pop("sn")

        with self.assertRaises(DeviceRestoreError):
            self.build_route()

    def test_29_invalid_address(self):

        self.connection.device_address = "0"

        with self.assertRaises(DeviceRestoreError):
            self.build_route()

    def test_30_address_out_of_range(self):

        self.connection.device_address = "248"

        with self.assertRaises(DeviceRestoreError):
            self.build_route()

    def test_31_invalid_device_code(self):

        self.connection.device_code = "0"

        with self.assertRaises(DeviceRestoreError):
            self.build_route()

    def test_32_address_mismatch(self):

        self.connection.parameters["devaddr"] = "2"

        with self.assertRaises(DeviceRestoreError):
            self.build_route()

    def test_33_code_mismatch(self):

        self.connection.parameters["devcode"] = "999"

        with self.assertRaises(DeviceRestoreError):
            self.build_route()

    # RESTORE OPERATIONS

    async def test_34_successful_restore(self):

        result = await self.restore_device()

        self.assertTrue(result["restored"])
        self.assertFalse(result["already_restored"])
        self.assertFalse(result["control_allowed"])

        self.manager.register_device.assert_awaited_once()
        self.manager.verify_device.assert_awaited_once()

        self.assertEqual(len(self.restore.restored), 1)

    async def test_35_duplicate_restore(self):

        await self.restore_device()

        result = await self.restore_device()

        self.assertTrue(result["already_restored"])

        self.manager.register_device.assert_awaited_once()

    async def test_36_concurrent_restore(self):

        results = await asyncio.gather(
            self.restore_device(),
            self.restore_device()
        )

        self.assertTrue(
            all(item["restored"] for item in results)
        )

        self.manager.register_device.assert_awaited_once()

    async def test_37_existing_managed_device(self):

        self.manager.get_device_info.side_effect = None

        self.manager.get_device_info.return_value = (
            self.device
        )

        with self.assertRaises(DeviceRestoreError):
            await self.restore_device()

        self.manager.register_device.assert_not_awaited()

    async def test_38_profile_version_mismatch(self):

        self.device.profile_version = "99.0.0"

        with self.assertRaises(DeviceRestoreError):
            await self.restore_device()

        self.manager.register_device.assert_not_awaited()

    async def test_39_verification_failure(self):

        self.manager.verify_device.return_value = (
            SimpleNamespace(compatible=False)
        )

        with self.assertRaises(DeviceRestoreError):
            await self.restore_device()

        self.manager.unregister_device.assert_awaited_once()

        self.assertEqual(len(self.restore.restored), 0)

    async def test_40_registration_failure(self):

        self.manager.register_device.side_effect = (
            RuntimeError("Synthetic registration error")
        )

        with self.assertRaises(RuntimeError):
            await self.restore_device()

        self.gateway.disconnect.assert_awaited_once()

        self.manager.unregister_device.assert_not_awaited()

    async def test_41_verification_exception(self):

        self.manager.verify_device.side_effect = (
            RuntimeError("Synthetic verification error")
        )

        with self.assertRaises(RuntimeError):
            await self.restore_device()

        self.manager.unregister_device.assert_awaited_once()

        self.assertEqual(len(self.restore.restored), 0)

    async def test_42_existing_offline_device(self):

        await self.restore_device()

        self.manager.get_device_status.return_value = (
            SimpleNamespace(
                connected=False,
                verified=False
            )
        )

        with self.assertRaises(DeviceRestoreError):
            await self.restore_device()

        self.manager.register_device.assert_awaited_once()

    async def test_43_restore_after_close(self):

        await self.restore.close()

        with self.assertRaises(DeviceRestoreError):
            await self.restore_device()

    # MULTIPLE DEVICES

    async def test_44_restore_user(self):

        with patch.object(
            self.restore,
            "restore_device",
            new=AsyncMock(
                return_value={
                    "device_id": self.device_id,
                    "restored": True
                }
            )
        ):

            result = await self.restore.restore_user(
                self.user_id
            )

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["restored"], 1)
        self.assertEqual(result["failed"], 0)

        self.storage.list_devices.assert_awaited_once_with(
            self.user_id,
            enabled_only=True
        )

    async def test_45_device_failure_isolation(self):

        second = SimpleNamespace(
            device_id="second_device"
        )

        self.storage.list_devices.return_value = [
            self.device,
            second
        ]

        with patch.object(
            self.restore,
            "restore_device",
            new=AsyncMock(
                side_effect=[
                    RuntimeError("Synthetic failure"),
                    {
                        "device_id": "second_device",
                        "restored": True
                    }
                ]
            )
        ):

            result = await self.restore.restore_user(
                self.user_id
            )

        self.assertEqual(result["total"], 2)
        self.assertEqual(result["restored"], 1)
        self.assertEqual(result["failed"], 1)

    async def test_46_empty_user(self):

        self.storage.list_devices.return_value = []

        result = await self.restore.restore_user(
            self.user_id
        )

        self.assertEqual(result["total"], 0)
        self.assertEqual(result["failed"], 0)

    # RESOURCE CLEANUP

    async def test_47_close_restored_device(self):

        await self.restore_device()

        result = await self.restore.close()

        self.assertTrue(result["closed"])
        self.assertEqual(result["errors"], 0)

        self.manager.unregister_device.assert_awaited_once()
        self.provider.close.assert_awaited_once()

        self.assertEqual(len(self.restore.restored), 0)
        self.assertEqual(len(self.restore.providers), 0)

    async def test_48_close_twice(self):

        await self.restore_device()

        await self.restore.close()
        result = await self.restore.close()

        self.assertTrue(result["closed"])

        self.provider.close.assert_awaited_once()

    async def test_49_provider_close_failure(self):

        await self.restore_device()

        self.provider.close.side_effect = (
            RuntimeError("Synthetic close error")
        )

        result = await self.restore.close()

        self.assertFalse(result["closed"])
        self.assertEqual(result["errors"], 1)

    def test_50_initial_status(self):

        info = self.restore.get_info()

        self.assertEqual(info["version"], "1.1.0")
        self.assertEqual(info["restored_devices"], 0)
        self.assertEqual(info["cloud_connections"], 0)
        self.assertFalse(info["closed"])
        self.assertFalse(info["control_allowed"])


    def test_51_internal_test_default(self):
        self.assertIs(self.restore.internal_test, False)
        self.assertIs(self.restore.get_info()["internal_test"], False)

    def test_52_internal_test_enabled(self):
        service = DeviceRestore(
            account_service=self.account_service,
            manager=self.manager,
            storage=self.storage,
            internal_test=True
        )
        self.assertIs(service.internal_test, True)
        self.assertIs(service.get_info()["internal_test"], True)

    def test_53_invalid_internal_test_flag(self):
        for value in (None, 0, 1, "true", []):
            with self.subTest(value=value):
                with self.assertRaises(DeviceRestoreError):
                    DeviceRestore(
                        account_service=self.account_service,
                        internal_test=value
                    )

    async def test_54_internal_test_forwarded(self):
        for flag in (False, True):
            with self.subTest(flag=flag):
                self.restore = DeviceRestore(
                    account_service=self.account_service,
                    manager=self.manager,
                    storage=self.storage,
                    internal_test=flag
                )
                try:
                    await self.restore_device()
                    self.assertIs(
                        self.manager.register_device.await_args.kwargs[
                            "internal_test"
                        ], flag
                    )
                finally:
                    await self.restore.close()

    async def test_55_missing_profile_version(self):
        with patch(
            "app.devices.restore.profile_loader.get_profile",
            return_value={"version": "1.0.0"}
        ):
            with self.assertRaisesRegex(
                DeviceRestoreError, "Profile version mismatch"
            ):
                await self.restore.restore_device(
                    self.user_id, self.device_id
                )
        self.manager.register_device.assert_not_awaited()
        self.account_service.read_credential.assert_not_awaited()


def run_restore_tests():

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(
        RestoreTests
    )

    result = unittest.TextTestRunner(
        verbosity=2
    ).run(suite)

    print(
        "RESTORE TESTS:",
        result.testsRun
        - len(result.failures)
        - len(result.errors),
        "/",
        result.testsRun,
        flush=True
    )

    return result.wasSuccessful()


if __name__ == "__main__":

    raise SystemExit(
        0 if run_restore_tests() else 1
    )
