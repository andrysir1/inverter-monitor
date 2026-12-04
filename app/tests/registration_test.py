import unittest

from dataclasses import replace
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from app.discovery.base import (
    DiscoveryRequest,
    DiscoveredGateway,
    DiscoveredDevice,
    DiscoveryCandidate,
    DiscoveryVerification,
    DiscoveryResult,
    DiscoveryError
)

from app.discovery.registration import (
    DiscoveryRegistration
)


class RegistrationTests(
    unittest.IsolatedAsyncioTestCase
):

    def setUp(self):

        self.registration = DiscoveryRegistration()

        self.user_id = "registration_test_user"

        self.request = DiscoveryRequest(
            request_id="registration_test_request",
            user_id=self.user_id,
            connection_mode="cloud",
            provider_id="dessmonitor",
            cloud_account_id="test_account"
        )

        self.gateway = DiscoveredGateway(
            external_gateway_id="test_gateway",
            user_id=self.user_id,
            request_id=self.request.request_id,
            provider_id="dessmonitor",
            cloud_account_id="test_account"
        )

        self.device = DiscoveredDevice(
            external_device_id="test_inverter",
            user_id=self.user_id,
            request_id=self.request.request_id,
            connection_mode="cloud",
            provider_id="dessmonitor",
            cloud_account_id="test_account",
            external_gateway_id="test_gateway",
            device_type="hybrid_inverter",
            name="Test inverter",
            device_code="2376",
            device_address="1",
            connection_parameters={
                "pn": "test_gateway",
                "sn": "test_inverter",
                "devcode": "2376",
                "devaddr": "1"
            }
        )

        self.candidate = DiscoveryCandidate(
            external_device_id="test_inverter",
            profile_id="anenji_4_2kw_24v",
            protocol_id="modbus_rtu",
            profile_version="1.0.0",
            manufacturer="ANENJI",
            model="4.2 kW 24 V",
            score=100
        )

        self.verification = DiscoveryVerification(
            external_device_id="test_inverter",
            user_id=self.user_id,
            request_id=self.request.request_id,
            profile_id=self.candidate.profile_id,
            protocol_id=self.candidate.protocol_id,
            compatible=True,
            verified=True,
            read_only=True,
            samples_checked=3
        )

        self.result = DiscoveryResult(
            request_id=self.request.request_id,
            user_id=self.user_id,
            adapter_id="dessmonitor",
            successful=True,
            complete=True,
            gateways=(self.gateway,),
            devices=(self.device,)
        )

    def validate(self, **changes):

        arguments = {
            "user_id": self.user_id,
            "request": self.request,
            "result": self.result,
            "device": self.device,
            "candidate": self.candidate,
            "verification": self.verification,
            "confirmed": True
        }

        arguments.update(changes)

        return self.registration.validate_registration(
            **arguments
        )

    def build_device(self, **changes):

        arguments = {
            "user_id": self.user_id,
            "device": self.device,
            "candidate": self.candidate,
            "verification": self.verification
        }

        arguments.update(changes)

        return self.registration.build_device(
            **arguments
        )

    async def register(self, **changes):

        arguments = {
            "user_id": self.user_id,
            "request": self.request,
            "result": self.result,
            "device": self.device,
            "candidate": self.candidate,
            "verification": self.verification,
            "confirmed": True
        }

        arguments.update(changes)

        return await self.registration.register(
            **arguments
        )

    def test_01_valid_registration(self):

        self.validate()

    def test_02_confirmation_required(self):

        with self.assertRaises(DiscoveryError):

            self.validate(confirmed=False)

    def test_03_invalid_confirmation(self):

        with self.assertRaises(DiscoveryError):

            self.validate(confirmed=1)

    def test_04_wrong_user(self):

        with self.assertRaises(DiscoveryError):

            self.validate(user_id="another_user")

    def test_05_wrong_result_owner(self):

        result = replace(
            self.result,
            user_id="another_user"
        )

        with self.assertRaises(DiscoveryError):

            self.validate(result=result)

    def test_06_unsuccessful_discovery(self):

        result = replace(
            self.result,
            successful=False
        )

        with self.assertRaises(DiscoveryError):

            self.validate(result=result)

    def test_07_missing_device(self):

        result = replace(
            self.result,
            devices=()
        )

        with self.assertRaises(DiscoveryError):

            self.validate(result=result)

    def test_08_unverified_device(self):

        verification = replace(
            self.verification,
            verified=False
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_09_incompatible_device(self):

        verification = replace(
            self.verification,
            compatible=False
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_10_insufficient_samples(self):

        verification = replace(
            self.verification,
            samples_checked=2
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_11_write_verification_rejected(self):

        verification = replace(
            self.verification,
            read_only=False
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_12_expired_verification(self):

        verification = replace(
            self.verification,
            verified_at=(
                datetime.now(timezone.utc)
                - timedelta(minutes=16)
            )
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_13_future_verification(self):

        verification = replace(
            self.verification,
            verified_at=(
                datetime.now(timezone.utc)
                + timedelta(minutes=5)
            )
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_14_wrong_verification_owner(self):

        verification = replace(
            self.verification,
            user_id="another_user"
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_15_wrong_verification_request(self):

        verification = replace(
            self.verification,
            request_id="another_request"
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_16_wrong_verification_device(self):

        verification = replace(
            self.verification,
            external_device_id="another_device"
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_17_wrong_profile(self):

        verification = replace(
            self.verification,
            profile_id="another_profile"
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_18_wrong_protocol(self):

        verification = replace(
            self.verification,
            protocol_id="another_protocol"
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_19_missing_profile_version(self):

        candidate = replace(
            self.candidate,
            profile_version=None
        )

        with self.assertRaises(DiscoveryError):

            self.validate(candidate=candidate)

    def test_20_missing_gateway(self):

        result = replace(
            self.result,
            complete=False,
            gateways=()
        )

        with self.assertRaises(DiscoveryError):

            self.validate(result=result)

    def test_21_missing_address(self):

        device = replace(
            self.device,
            device_address=None
        )

        result = replace(
            self.result,
            devices=(device,)
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                device=device,
                result=result
            )

    def test_22_stable_device_id(self):

        first = self.registration.build_device_id(
            self.user_id,
            self.device
        )

        second = self.registration.build_device_id(
            self.user_id,
            self.device
        )

        self.assertEqual(first, second)

    def test_23_separate_user_ids(self):

        first = self.registration.build_device_id(
            self.user_id,
            self.device
        )

        second = self.registration.build_device_id(
            "another_user",
            self.device
        )

        self.assertNotEqual(first, second)

    def test_24_separate_device_ids(self):

        first = self.registration.build_device_id(
            self.user_id,
            self.device
        )

        second = self.registration.build_device_id(
            self.user_id,
            replace(
                self.device,
                external_device_id="second_inverter"
            )
        )

        self.assertNotEqual(first, second)

    def test_25_separate_addresses(self):

        first = self.registration.build_device_id(
            self.user_id,
            self.device
        )

        second = self.registration.build_device_id(
            self.user_id,
            replace(
                self.device,
                device_address="2"
            )
        )

        self.assertNotEqual(first, second)

    def test_26_account_change_stable_id(self):

        first = self.registration.build_device_id(
            self.user_id,
            self.device
        )

        second = self.registration.build_device_id(
            self.user_id,
            replace(
                self.device,
                cloud_account_id="second_account"
            )
        )

        self.assertEqual(first, second)

    def test_27_device_disabled(self):

        device = self.build_device()

        self.assertFalse(device.enabled)

    def test_28_control_disabled(self):

        device = self.build_device()

        self.assertFalse(
            device.metadata["control_allowed"]
        )

    def test_29_read_only(self):

        device = self.build_device()

        self.assertTrue(
            device.metadata["read_only"]
        )

    def test_30_profile_saved(self):

        device = self.build_device()

        self.assertEqual(
            device.profile_id,
            self.candidate.profile_id
        )

        self.assertEqual(
            device.profile_version,
            self.candidate.profile_version
        )

    def test_31_protocol_saved(self):

        device = self.build_device()

        self.assertEqual(
            device.protocol_id,
            "modbus_rtu"
        )

    def test_32_custom_name(self):

        device = self.build_device(
            name="Home inverter"
        )

        self.assertEqual(
            device.name,
            "Home inverter"
        )

    def test_33_invalid_name(self):

        with self.assertRaises(DiscoveryError):

            self.build_device(name="   ")

    def test_34_long_name(self):

        with self.assertRaises(DiscoveryError):

            self.build_device(name="A" * 121)

    def test_35_connection_parameters(self):

        connection = (
            self.registration.build_connection(
                self.user_id,
                self.device,
                self.build_device()
            )
        )

        self.assertEqual(
            connection.parameters,
            self.device.connection_parameters
        )

        self.assertEqual(
            connection.device_address,
            "1"
        )

        self.assertEqual(
            connection.device_code,
            "2376"
        )

    def test_36_sensitive_parameters_removed(self):

        source = replace(
            self.device,
            connection_parameters={
                **self.device.connection_parameters,
                "password": "synthetic_password",
                "token": "synthetic_token",
                "secret": "synthetic_secret"
            }
        )

        connection = (
            self.registration.build_connection(
                self.user_id,
                source,
                self.build_device()
            )
        )

        for key in (
            "password",
            "token",
            "secret"
        ):

            self.assertNotIn(
                key,
                connection.parameters
            )

    def test_37_invalid_parameter_type(self):

        source = replace(
            self.device,
            connection_parameters={
                "pn": ["invalid"]
            }
        )

        with self.assertRaises(DiscoveryError):

            self.registration.build_connection(
                self.user_id,
                source,
                self.build_device()
            )

    def test_38_connection_ownership(self):

        device = self.build_device()

        connection = (
            self.registration.build_connection(
                self.user_id,
                self.device,
                device
            )
        )

        self.assertEqual(
            connection.user_id,
            device.user_id
        )

        self.assertEqual(
            connection.device_id,
            device.device_id
        )

    async def test_39_valid_cloud_account(self):

        account = SimpleNamespace(
            user_id=self.user_id,
            provider_id="dessmonitor",
            enabled=True
        )

        with patch(
            "app.discovery.registration."
            "cloud_account_storage.get_account",
            new=AsyncMock(return_value=account)
        ):

            result = await (
                self.registration.validate_cloud_account(
                    self.user_id,
                    self.request
                )
            )

        self.assertIs(result, account)

    async def test_40_disabled_cloud_account(self):

        account = SimpleNamespace(
            user_id=self.user_id,
            provider_id="dessmonitor",
            enabled=False
        )

        with patch(
            "app.discovery.registration."
            "cloud_account_storage.get_account",
            new=AsyncMock(return_value=account)
        ):

            with self.assertRaises(DiscoveryError):

                await (
                    self.registration.validate_cloud_account(
                        self.user_id,
                        self.request
                    )
                )

    async def test_41_wrong_account_provider(self):

        account = SimpleNamespace(
            user_id=self.user_id,
            provider_id="another_provider",
            enabled=True
        )

        with patch(
            "app.discovery.registration."
            "cloud_account_storage.get_account",
            new=AsyncMock(return_value=account)
        ):

            with self.assertRaises(DiscoveryError):

                await (
                    self.registration.validate_cloud_account(
                        self.user_id,
                        self.request
                    )
                )

    async def test_42_wrong_account_owner(self):

        account = SimpleNamespace(
            user_id="another_user",
            provider_id="dessmonitor",
            enabled=True
        )

        with patch(
            "app.discovery.registration."
            "cloud_account_storage.get_account",
            new=AsyncMock(return_value=account)
        ):

            with self.assertRaises(DiscoveryError):

                await (
                    self.registration.validate_cloud_account(
                        self.user_id,
                        self.request
                    )
                )

    async def test_43_registration_storage_call(self):

        saved = self.build_device()

        account_check = AsyncMock()

        storage = AsyncMock(
            return_value=saved
        )

        with patch.object(
            self.registration,
            "validate_cloud_account",
            new=account_check
        ):

            with patch(
                "app.discovery.registration."
                "device_storage.register_device",
                new=storage
            ):

                result = await self.register()

        self.assertIs(result, saved)

        account_check.assert_awaited_once()

        storage.assert_awaited_once()

        arguments = storage.call_args.kwargs

        self.assertEqual(
            arguments["user_id"],
            self.user_id
        )

        self.assertFalse(
            arguments["device"].enabled
        )

    async def test_44_duplicate_rejected(self):

        from asyncpg import UniqueViolationError

        with patch.object(
            self.registration,
            "validate_cloud_account",
            new=AsyncMock()
        ):

            with patch(
                "app.discovery.registration."
                "device_storage.register_device",
                new=AsyncMock(
                    side_effect=UniqueViolationError(
                        "Synthetic duplicate"
                    )
                )
            ):

                with self.assertRaises(DiscoveryError):

                    await self.register()

    async def test_45_invalid_registration_not_saved(self):

        storage = AsyncMock()

        account_check = AsyncMock()

        with patch.object(
            self.registration,
            "validate_cloud_account",
            new=account_check
        ):

            with patch(
                "app.discovery.registration."
                "device_storage.register_device",
                new=storage
            ):

                with self.assertRaises(DiscoveryError):

                    await self.register(
                        confirmed=False
                    )

        storage.assert_not_awaited()

        account_check.assert_not_awaited()

    async def test_46_account_failure_not_saved(self):

        from app.discovery.base import (
            DiscoveryOwnershipError
        )

        storage = AsyncMock()

        with patch.object(
            self.registration,
            "validate_cloud_account",
            new=AsyncMock(
                side_effect=DiscoveryOwnershipError(
                    "Synthetic account failure"
                )
            )
        ):

            with patch(
                "app.discovery.registration."
                "device_storage.register_device",
                new=storage
            ):

                with self.assertRaises(DiscoveryError):

                    await self.register()

        storage.assert_not_awaited()

    def test_47_capabilities(self):

        capabilities = (
            self.registration.get_capabilities()
        )

        self.assertTrue(
            capabilities["cloud_registration"]
        )

        self.assertFalse(
            capabilities["control_allowed"]
        )

        self.assertFalse(
            capabilities["automatic_activation"]
        )

    def test_48_device_name_not_identity(self):

        first = self.registration.build_device_id(
            self.user_id,
            self.device
        )

        second = self.registration.build_device_id(
            self.user_id,
            replace(
                self.device,
                name="Renamed inverter"
            )
        )

        self.assertEqual(first, second)

    def test_49_verification_errors_rejected(self):

        verification = replace(
            self.verification,
            errors=("synthetic_error",)
        )

        with self.assertRaises(DiscoveryError):

            self.validate(
                verification=verification
            )

    def test_50_storage_validation(self):

        from app.devices.storage import (
            device_storage
        )

        device = self.build_device()

        connection = (
            self.registration.build_connection(
                self.user_id,
                self.device,
                device
            )
        )

        device_storage.validate_connection(
            self.user_id,
            device,
            connection
        )

        device_storage.encode_json(
            device.metadata
        )

        device_storage.encode_json(
            connection.parameters
        )


def run_registration_tests():

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(
        RegistrationTests
    )

    result = unittest.TextTestRunner(
        verbosity=2
    ).run(suite)

    print(
        "REGISTRATION TESTS:",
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
        0 if run_registration_tests() else 1
    )
