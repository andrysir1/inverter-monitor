import asyncio
import json
import tempfile
import struct

from pathlib import Path
from copy import deepcopy
from types import SimpleNamespace
from dataclasses import replace
from unittest.mock import AsyncMock, patch

from app.discovery.base import (
    DiscoveryRequest,
    DiscoveryResult,
    DiscoveryValidation,
    DiscoveryCandidate,
    DiscoveryValidationError,
    DiscoveryOwnershipError,
    DiscoveryResponseError,
    DiscoveryVerificationError,
    DiscoveryCapabilityError
)

from app.discovery.registry import (
    DiscoveryRegistry,
    DiscoveryRegistrationError,
    DiscoveryAdapterNotFoundError
)

from app.discovery.loader import (
    DiscoveryLoader,
    DiscoveryLoaderError,
    DiscoveryConfigurationError
)

from app.discovery.service import (
    DiscoveryService,
    DiscoverySecurityError
)

from app.discovery.matcher import DiscoveryMatcher

from app.discovery.verifier import (
    DiscoveryVerifier,
    VerificationConfigurationError,
    VerificationSecurityError
)

from app.discovery.adapters.dessmonitor import (
    DessMonitorDiscoveryAdapter
)

from app.protocols.base import ProtocolCommand
from app.protocols.loader import protocol_loader
from app.profile_loader import profile_loader


# ==========================================
# TEST CLOUD PROVIDER
# ==========================================


class MockDiscoveryProvider:

    provider_id = "dessmonitor"

    def __init__(self):

        self.authenticate = AsyncMock(
            return_value=True
        )

        self.close = AsyncMock()

        self.request = AsyncMock(
            side_effect=self.handle_request
        )

        self.responses = {
            "queryPlants": {
                "total": 1,
                "page": 0,
                "pagesize": 1,
                "plant": [{
                    "pid": 1001,
                    "uid": 2001,
                    "name": "Test plant"
                }]
            },

            "webQueryCollectorsEs": {
                "total": 1,
                "page": 0,
                "pagesize": 1,
                "collector": [{
                    "pn": "TEST-PN-001",
                    "pid": 1001,
                    "alias": "Test gateway",
                    "status": 0,
                    "load": 1
                }]
            },

            "queryCollectorDevices": {
                "pn": "TEST-PN-001",
                "alias": "Test gateway",
                "dev": [{
                    "sn": "TEST-SN-001",
                    "devcode": 2376,
                    "devaddr": 1,
                    "alias": "Test inverter"
                }]
            }
        }

    async def handle_request(
        self,
        action,
        parameters
    ):

        if action not in self.responses:
            raise AssertionError(
                "Unexpected discovery action"
            )

        response = self.responses[action]

        if isinstance(response, Exception):
            raise response

        return deepcopy(response)


# ==========================================
# INDEPENDENT MODBUS TEST FIXTURE
# ==========================================


class ModbusTestFixture:

    READ_COMMAND = bytes.fromhex(
        "01 03 00 C9 00 1F D4 3C"
    )

    @staticmethod
    def crc16(data):

        crc = 0xFFFF

        for byte in data:

            crc ^= byte

            for _ in range(8):

                if crc & 1:
                    crc = (crc >> 1) ^ 0xA001
                else:
                    crc >>= 1

        return crc.to_bytes(2, "little")

    @classmethod
    def response(
        cls,
        address=1,
        changes=None
    ):

        registers = [0] * 31

        values = {
            201: 3,
            202: 2430,
            203: 5000,
            204: 0,
            205: 2300,
            206: 30,
            207: 5000,
            208: 690,
            210: 2300,
            211: 30,
            212: 5000,
            213: 690,
            215: 267,
            216: -30,
            217: -80,
            219: 1500,
            220: 45,
            223: 675,
            225: 16,
            226: 25,
            227: 30
        }

        if changes:
            values.update(changes)

        for register, value in values.items():

            registers[register - 201] = (
                value & 0xFFFF
            )

        body = bytes([
            address,
            3,
            62
        ]) + struct.pack(
            ">31H",
            *registers
        )

        return body + cls.crc16(body)

    @classmethod
    def damaged_crc(cls):

        response = cls.response()

        return (
            response[:-1]
            + bytes([response[-1] ^ 0x01])
        )


# ==========================================
# DISCOVERY TEST SUITE
# ==========================================


class DiscoveryTest:

    EXPECTED_TESTS = 100

    test_id = "discovery"

    def __init__(self):

        self.passed = 0
        self.failed = 0
        self.results = []

    # ======================================
    # STRICT TEST HELPERS
    # ======================================

    def check(self, name, condition):

        successful = bool(condition)

        if successful:

            self.passed += 1
            print(f"PASS: {name}")

        else:

            self.failed += 1
            print(f"FAIL: {name}")

        self.results.append({
            "name": name,
            "passed": successful
        })

    def expect_error(
        self,
        name,
        function,
        expected_error
    ):

        try:

            function()

        except Exception as error:

            correct = (
                type(error) is expected_error
            )

            if not correct:

                print(
                    "UNEXPECTED EXCEPTION:",
                    type(error).__name__,
                    "EXPECTED:",
                    expected_error.__name__
                )

            self.check(name, correct)

        else:

            self.check(name, False)

    async def expect_async_error(
        self,
        name,
        function,
        expected_error
    ):

        try:

            await function()

        except Exception as error:

            correct = (
                type(error) is expected_error
            )

            if not correct:

                print(
                    "UNEXPECTED EXCEPTION:",
                    type(error).__name__,
                    "EXPECTED:",
                    expected_error.__name__
                )

            self.check(name, correct)

        else:

            self.check(name, False)

    @staticmethod
    def make_request(**changes):

        values = {
            "request_id": "test-request",
            "user_id": "test-user",
            "connection_mode": "cloud",
            "provider_id": "dessmonitor",
            "cloud_account_id": "test-account"
        }

        values.update(changes)

        return DiscoveryRequest(**values)

    @staticmethod
    def make_adapter(provider=None):

        return DessMonitorDiscoveryAdapter(
            provider=(
                provider
                if provider is not None
                else MockDiscoveryProvider()
            ),
            user_id="test-user",
            cloud_account_id="test-account"
        )

    async def discover_fixture(
        self,
        provider=None
    ):

        request = self.make_request()

        adapter = self.make_adapter(provider)

        try:

            result = await adapter.discover(
                request
            )

            DiscoveryValidation.validate_result(
                request,
                result
            )

            return request, result

        finally:

            await adapter.close()

    # ======================================
    # BASE VALIDATION
    # TESTS 01-10
    # ======================================

    async def test_base(self):

        request = self.make_request()

        DiscoveryValidation.validate_request(
            request
        )

        self.check(
            "01 Valid cloud request",
            request.connection_mode == "cloud"
            and request.provider_id == "dessmonitor"
            and request.user_id == "test-user"
        )

        cases = [
            (
                "02 Missing provider",
                {"provider_id": None}
            ),
            (
                "03 Missing cloud account",
                {"cloud_account_id": None}
            ),
            (
                "04 Invalid connection mode",
                {"connection_mode": "invalid"}
            ),
            (
                "05 Empty user identifier",
                {"user_id": ""}
            )
        ]

        for name, changes in cases:

            self.expect_error(
                name,
                lambda: (
                    DiscoveryValidation.validate_request(
                        self.make_request(**changes)
                    )
                ),
                DiscoveryValidationError
            )

        self.expect_error(
            "06 Foreign user rejected",
            lambda: (
                DiscoveryValidation.validate_ownership(
                    request,
                    "other-user"
                )
            ),
            DiscoveryOwnershipError
        )

        self.expect_error(
            "07 Invalid request parameters",
            lambda: (
                DiscoveryValidation.validate_request(
                    self.make_request(parameters=[])
                )
            ),
            DiscoveryValidationError
        )

        self.expect_error(
            "08 Invalid identifier characters",
            lambda: (
                DiscoveryValidation.validate_identifier(
                    "invalid\nidentifier",
                    "test"
                )
            ),
            DiscoveryValidationError
        )

        self.expect_error(
            "09 Missing direct transport",
            lambda: (
                DiscoveryValidation.validate_request(
                    self.make_request(
                        connection_mode="direct",
                        transport_id=None
                    )
                )
            ),
            DiscoveryValidationError
        )

        self.expect_error(
            "10 Missing gateway identifier",
            lambda: (
                DiscoveryValidation.validate_request(
                    self.make_request(
                        connection_mode="gateway",
                        gateway_id=None
                    )
                )
            ),
            DiscoveryValidationError
        )

    # ======================================
    # REGISTRY AND LOADER
    # TESTS 11-20
    # ======================================

    async def test_registry(self):

        registry = DiscoveryRegistry()

        registry.register(
            DessMonitorDiscoveryAdapter
        )

        self.check(
            "11 Adapter registered",
            registry.exists("dessmonitor")
            and registry.get("dessmonitor")
            is DessMonitorDiscoveryAdapter
        )

        self.check(
            "12 Registry count",
            registry.count() == 1
        )

        self.expect_error(
            "13 Duplicate adapter rejected",
            lambda: registry.register(
                DessMonitorDiscoveryAdapter
            ),
            DiscoveryRegistrationError
        )

        self.expect_error(
            "14 Unknown adapter rejected",
            lambda: registry.get(
                "unknown_adapter"
            ),
            DiscoveryAdapterNotFoundError
        )

        self.expect_error(
            "15 Invalid adapter class",
            lambda: registry.register(object),
            DiscoveryRegistrationError
        )

        configuration = (
            DiscoveryLoader().read_configuration()
        )

        with tempfile.TemporaryDirectory() as directory:

            path = Path(directory) / "registry.json"

            data = deepcopy(configuration)

            for record in data["adapters"]:

                record["enabled"] = False
                record["available_for_users"] = False

            path.write_text(
                json.dumps(data),
                encoding="utf-8"
            )

            loader = DiscoveryLoader(path)

            self.check(
                "16 Disabled adapters not loaded",
                loader.load() == 0
            )

            self.check(
                "17 Disabled adapters not public",
                loader.list_adapters() == []
            )

            data["policy"][
                "allow_write_commands"
            ] = True

            path.write_text(
                json.dumps(data),
                encoding="utf-8"
            )

            self.expect_error(
                "18 Unsafe policy rejected",
                loader.load,
                DiscoveryConfigurationError
            )

            self.check(
                "19 Previous safe registry preserved",
                loader.get_policy()[
                    "allow_write_commands"
                ] is False
            )

            path.write_text(
                '{"schema_version":1,'
                '"schema_version":2}',
                encoding="utf-8"
            )

            self.expect_error(
                "20 Duplicate JSON keys rejected",
                loader.load,
                DiscoveryConfigurationError
            )

    # ======================================
    # DISCOVERY ADAPTER
    # TESTS 21-40
    # ======================================

    async def test_adapter(self):

        request = self.make_request()

        provider = MockDiscoveryProvider()

        adapter = self.make_adapter(provider)

        try:

            self.check(
                "21 Supported request",
                adapter.supports(request) is True
            )

            self.check(
                "22 Foreign user unsupported",
                adapter.supports(
                    self.make_request(
                        user_id="other-user"
                    )
                ) is False
            )

            self.check(
                "23 Foreign account unsupported",
                adapter.supports(
                    self.make_request(
                        cloud_account_id="other-account"
                    )
                ) is False
            )

            result = await adapter.discover(request)

            self.check(
                "24 Discovery successful",
                result.successful is True
                and not result.errors
            )

            self.check(
                "25 Discovery complete",
                result.complete is True
            )

            self.check(
                "26 One gateway discovered",
                len(result.gateways) == 1
            )

            self.check(
                "27 One device discovered",
                len(result.devices) == 1
            )

            gateway = result.gateways[0]
            device = result.devices[0]

            self.check(
                "28 Gateway identity correct",
                gateway.external_gateway_id
                == "TEST-PN-001"
            )

            self.check(
                "29 Device identity correct",
                device.external_device_id
                == "TEST-SN-001"
            )

            self.check(
                "30 Device code correct",
                device.device_code == "2376"
            )

            self.check(
                "31 Device address correct",
                device.device_address == "1"
            )

            self.check(
                "32 Device gateway relationship",
                device.external_gateway_id
                == gateway.external_gateway_id
            )

            self.check(
                "33 Unknown manufacturer preserved",
                device.manufacturer is None
            )

            self.check(
                "34 Unknown model preserved",
                device.model is None
            )

            self.check(
                "35 Unknown online state preserved",
                device.online is None
            )

            actions = [
                call.args[0]
                for call in provider.request.await_args_list
            ]

            self.check(
                "36 Only expected discovery actions",
                actions == [
                    "queryPlants",
                    "webQueryCollectorsEs",
                    "queryCollectorDevices"
                ]
            )

            await self.expect_async_error(
                "37 Write action prohibited",
                lambda: adapter.request(
                    "ctrlDevice",
                    {}
                ),
                DiscoveryValidationError
            )

            self.check(
                "38 Write capability disabled",
                adapter.get_capabilities()[
                    "write_commands"
                ] is False
                and provider.request.await_count == 3
            )

        finally:

            await adapter.close()

        self.check(
            "39 Provider closed",
            provider.close.await_count == 1
        )

        self.check(
            "40 Closed adapter unsupported",
            adapter.supports(request) is False
        )

    # ======================================
    # FAILURES AND PAGINATION
    # TESTS 41-50
    # ======================================

    async def test_failures(self):

        provider = MockDiscoveryProvider()

        provider.authenticate.side_effect = (
            RuntimeError("Test authentication error")
        )

        _, result = await self.discover_fixture(
            provider
        )

        self.check(
            "41 Authentication failure handled",
            not result.successful
            and not result.complete
            and not result.devices
            and bool(result.errors)
            and provider.request.await_count == 0
        )

        provider = MockDiscoveryProvider()

        provider.responses["queryPlants"] = {
            "total": 0,
            "page": 0,
            "pagesize": 0,
            "plant": []
        }

        _, result = await self.discover_fixture(
            provider
        )

        self.check(
            "42 Empty account handled",
            result.successful
            and result.complete
            and not result.devices
            and not result.gateways
            and not result.errors
        )

        provider = MockDiscoveryProvider()

        provider.responses[
            "webQueryCollectorsEs"
        ] = RuntimeError("Test collector failure")

        _, result = await self.discover_fixture(
            provider
        )

        self.check(
            "43 Collector failure handled",
            not result.successful
            and not result.complete
            and not result.devices
        )

        provider = MockDiscoveryProvider()

        provider.responses[
            "queryCollectorDevices"
        ] = RuntimeError("Test device failure")

        _, result = await self.discover_fixture(
            provider
        )

        self.check(
            "44 Device query failure handled",
            not result.successful
            and not result.complete
            and len(result.gateways) == 1
            and not result.devices
        )

        provider = MockDiscoveryProvider()

        records = provider.responses[
            "queryCollectorDevices"
        ]["dev"]

        records.append(deepcopy(records[0]))

        _, result = await self.discover_fixture(
            provider
        )

        self.check(
            "45 Duplicate device excluded",
            len(result.devices) == 1
            and not result.complete
        )

        provider = MockDiscoveryProvider()

        provider.responses[
            "queryCollectorDevices"
        ]["pn"] = "OTHER-PN"

        _, result = await self.discover_fixture(
            provider
        )

        self.check(
            "46 Foreign collector response rejected",
            not result.successful
            and not result.devices
        )

        provider = MockDiscoveryProvider()

        provider.responses[
            "queryCollectorDevices"
        ]["dev"].append({
            "sn": "INVALID-DEVICE"
        })

        _, result = await self.discover_fixture(
            provider
        )

        self.check(
            "47 Partial result preserved",
            result.successful
            and not result.complete
            and len(result.devices) == 1
        )

        provider = MockDiscoveryProvider()

        async def paginated_response(
            action,
            parameters
        ):

            if action != "queryPlants":
                raise AssertionError(
                    "Unexpected pagination action"
                )

            page = parameters["page"]

            return {
                "total": 2,
                "page": page,
                "pagesize": 1,
                "plant": [{
                    "pid": 1001 + page,
                    "name": "Test plant"
                }]
            }

        provider.request.side_effect = (
            paginated_response
        )

        adapter = self.make_adapter(provider)

        try:

            plants = await adapter.discover_plants()

            self.check(
                "48 Multiple pages collected",
                len(plants) == 2
            )

            calls = provider.request.await_args_list

            self.check(
                "49 Pagination requests correct",
                len(calls) == 2
                and [
                    call.args[1]["page"]
                    for call in calls
                ] == [0, 1]
                and all(
                    call.args[0] == "queryPlants"
                    for call in calls
                )
            )

        finally:

            await adapter.close()

        provider = MockDiscoveryProvider()

        provider.responses[
            "queryPlants"
        ]["total"] = 2

        adapter = self.make_adapter(provider)

        try:

            await self.expect_async_error(
                "50 Invalid pagination rejected",
                adapter.discover_plants,
                DiscoveryResponseError
            )

        finally:

            await adapter.close()

    # ======================================
    # SERVICE SECURITY
    # TESTS 51-60
    # ======================================

    async def test_service(self):

        request = self.make_request()

        account = SimpleNamespace(
            user_id="test-user",
            account_id="test-account",
            provider_id="dessmonitor",
            enabled=True
        )

        account_service = SimpleNamespace(
            get_account=AsyncMock(
                return_value=account
            )
        )

        service = DiscoveryService(
            cloud_account_service=account_service
        )

        await service.initialize()

        try:

            self.check(
                "51 Discovery service initialized",
                service.get_status()[
                    "initialized"
                ] is True
            )

            verified = (
                await service.verify_account_ownership(
                    request
                )
            )

            self.check(
                "52 Account ownership accepted",
                verified is account
                and verified.user_id == request.user_id
                and verified.account_id
                == request.cloud_account_id
            )

            account_service.get_account.return_value = None

            await self.expect_async_error(
                "53 Missing account rejected",
                lambda: (
                    service.verify_account_ownership(
                        request
                    )
                ),
                DiscoveryOwnershipError
            )

            account_service.get_account.return_value = account

            account.enabled = False

            await self.expect_async_error(
                "54 Disabled account rejected",
                lambda: (
                    service.verify_account_ownership(
                        request
                    )
                ),
                DiscoveryCapabilityError
            )

            account.enabled = True
            account.user_id = "other-user"

            await self.expect_async_error(
                "55 Foreign account rejected",
                lambda: (
                    service.verify_account_ownership(
                        request
                    )
                ),
                DiscoveryOwnershipError
            )

            account.user_id = "test-user"

            self.expect_error(
                "56 Password field rejected",
                lambda: service.validate_safe_data({
                    "password": "test-value"
                }),
                DiscoverySecurityError
            )

            self.expect_error(
                "57 Nested token rejected",
                lambda: service.validate_safe_data({
                    "metadata": {
                        "access_token": "test-value"
                    }
                }),
                DiscoverySecurityError
            )

            self.expect_error(
                "58 Signed URL rejected",
                lambda: service.validate_safe_data(
                    "https://example.invalid/?token=test"
                ),
                DiscoverySecurityError
            )

            self.expect_error(
                "59 Invalid timeout rejected",
                lambda: service.validate_timeout(0),
                DiscoveryValidationError
            )

        finally:

            await service.shutdown()

        self.check(
            "60 Service shutdown completed",
            not service.get_status()[
                "initialized"
            ]
        )

    # ======================================
    # MATCHER AND VERIFIER
    # TESTS 61-70
    # ======================================

    async def test_matching(self):

        request, result = (
            await self.discover_fixture()
        )

        device = result.devices[0]

        matcher = DiscoveryMatcher()

        matched = matcher.match(
            request,
            device
        )

        self.check(
            "61 Profile candidate found",
            len(matched.candidates) >= 1
        )

        self.check(
            "62 ANENJI profile candidate present",
            any(
                candidate.profile_id
                == "anenji_4_2kw_24v"
                and candidate.protocol_id
                == "modbus_rtu"
                for candidate in matched.candidates
            )
        )

        self.check(
            "63 Verification remains mandatory",
            matched.verification_required is True
        )

        unknown = matcher.match(
            request,
            replace(
                device,
                device_code="999999"
            )
        )

        self.check(
            "64 Unknown device handled",
            unknown.status == "unknown"
            and unknown.selected_candidate is None
        )

        manual = matcher.select_manual(
            request,
            device,
            "anenji_4_2kw_24v"
        )

        self.check(
            "65 Manual profile selection",
            manual.status == "manual"
            and manual.selected_candidate is not None
            and manual.selected_candidate.profile_id
            == "anenji_4_2kw_24v"
        )

        self.check(
            "66 Manual selection requires verification",
            manual.verification_required is True
        )

        verifier = DiscoveryVerifier()

        self.expect_error(
            "67 Insufficient samples rejected",
            lambda: verifier.validate_parameters(
                1, 10, 120
            ),
            VerificationConfigurationError
        )

        self.expect_error(
            "68 Invalid measurement rejected",
            lambda: verifier.validate_values({
                "power": float("nan")
            }),
            DiscoveryVerificationError
        )

        protocol = protocol_loader.get_protocol(
            "modbus_rtu"
        )

        profile = profile_loader.get_profile(
            "anenji_4_2kw_24v"
        )

        write_command = ProtocolCommand(
            protocol_id="modbus_rtu",
            operation="write",
            payload=b"\x01\x06",
            read_only=False
        )

        self.expect_error(
            "69 Write command rejected",
            lambda: verifier.validate_command(
                protocol,
                write_command,
                {"device_address": 1},
                profile
            ),
            VerificationSecurityError
        )

        self.check(
            "70 Automatic control prohibited",
            verifier.get_capabilities()[
                "automatic_control_activation"
            ] is False
        )

    # ======================================
    # CONNECTION DATA REGRESSION
    # TESTS 71-80
    # ======================================

    async def test_connection_regression(self):

        provider = MockDiscoveryProvider()

        request, result = (
            await self.discover_fixture(provider)
        )

        device = result.devices[0]
        gateway = result.gateways[0]

        parameters = device.connection_parameters

        self.check(
            "71 Exact PN preserved",
            parameters.get("pn") == "TEST-PN-001"
        )

        self.check(
            "72 Exact SN preserved",
            parameters.get("sn") == "TEST-SN-001"
        )

        self.check(
            "73 Numeric device code preserved",
            type(parameters.get("devcode")) is int
            and parameters["devcode"] == 2376
        )

        self.check(
            "74 Numeric device address preserved",
            type(parameters.get("devaddr")) is int
            and parameters["devaddr"] == 1
        )

        self.check(
            "75 Gateway PN preserved",
            gateway.connection_parameters.get("pn")
            == "TEST-PN-001"
        )

        calls = provider.request.await_args_list

        self.check(
            "76 Plant query parameters",
            calls[0].args[0] == "queryPlants"
            and calls[0].args[1].get("page") == 0
            and calls[0].args[1].get("pagesize", 0) > 0
        )

        self.check(
            "77 Collector query uses plant ID",
            calls[1].args[0] == "webQueryCollectorsEs"
            and str(
                calls[1].args[1].get("plantid")
            ) == "1001"
        )

        self.check(
            "78 Device query uses discovered PN",
            calls[2].args[0] == "queryCollectorDevices"
            and calls[2].args[1].get("pn")
            == "TEST-PN-001"
        )

        self.check(
            "79 Device ownership preserved",
            device.user_id == request.user_id
            and device.cloud_account_id
            == request.cloud_account_id
            and device.request_id == request.request_id
        )

        self.check(
            "80 Gateway ownership preserved",
            gateway.user_id == request.user_id
            and gateway.cloud_account_id
            == request.cloud_account_id
            and gateway.request_id == request.request_id
        )

    # ======================================
    # REAL PROTOCOL VERIFICATION HELPER
    # ======================================

    async def verify_fixture(
        self,
        responses,
        address=1,
        candidate_changes=None
    ):

        request, result = (
            await self.discover_fixture()
        )

        device = result.devices[0]

        matched = DiscoveryMatcher().match(
            request,
            device
        )

        candidate = matched.selected_candidate

        if candidate is None:
            raise AssertionError(
                "Expected profile candidate missing"
            )

        if candidate_changes:

            candidate = replace(
                candidate,
                **candidate_changes
            )

        sent_commands = []

        async def exchange(payload):

            sent_commands.append(payload)

            if payload != ModbusTestFixture.READ_COMMAND:

                raise AssertionError(
                    "Unexpected Modbus command"
                )

            index = len(sent_commands) - 1

            return responses[
                min(index, len(responses) - 1)
            ]

        verifier = DiscoveryVerifier()

        # Remove waiting only inside this test.
        # Protocol and decoder remain real.

        with patch(
            "app.discovery.verifier.asyncio.sleep",
            new=AsyncMock()
        ):

            verification = await verifier.verify(
                user_id=request.user_id,
                request=request,
                device=device,
                candidate=candidate,
                connection={
                    "device_address": address
                },
                exchange=exchange,
                samples=3,
                interval=10,
                timeout=120
            )

        return verification, sent_commands

    # ======================================
    # REAL MODBUS INTEGRATION
    # TESTS 81-90
    # ======================================

    async def test_protocol_integration(self):

        fixture = ModbusTestFixture

        responses = [
            fixture.response(),
            fixture.response(
                changes={213: 700}
            ),
            fixture.response(
                changes={213: 710}
            )
        ]

        verification, commands = (
            await self.verify_fixture(responses)
        )

        self.check(
            "81 Real Modbus verification succeeds",
            verification.verified is True
            and verification.compatible is True
            and not verification.errors
            and not verification.warnings
        )

        self.check(
            "82 Three samples actually verified",
            verification.samples_checked == 3
        )

        self.check(
            "83 Exactly three read commands sent",
            commands == [
                fixture.READ_COMMAND
            ] * 3
        )

        self.check(
            "84 Measurement limits checked",
            verification.checks[
                "profile_limits_checked"
            ] is True
        )

        self.check(
            "85 Changing measurements detected",
            verification.checks[
                "data_changes"
            ] == 2
        )

        self.check(
            "86 Verification completed",
            verification.checks[
                "stage"
            ] == "completed"
        )

        self.check(
            "87 Correct profile and protocol",
            verification.profile_id
            == "anenji_4_2kw_24v"
            and verification.protocol_id
            == "modbus_rtu"
        )

        self.check(
            "88 Verification remains read only",
            verification.read_only is True
        )

        self.check(
            "89 Control remains prohibited",
            verification.checks[
                "control_allowed"
            ] is False
            and verification.checks[
                "control_verified"
            ] is False
        )

        protocol = protocol_loader.get_protocol(
            "modbus_rtu"
        )

        profile = profile_loader.get_profile(
            "anenji_4_2kw_24v"
        )

        connection = {"device_address": 1}

        command = protocol.build_read_commands(
            connection,
            profile
        )[0]

        decoded = protocol.decode_response(
            fixture.response(),
            command,
            connection,
            profile
        )

        values = decoded.values

        self.check(
            "90 Real decoder produces expected values",
            abs(values["battery_voltage"] - 26.7)
            < 0.000001
            and values["battery_current"] == -3
            and values["battery_power"] == -80
            and values["load_power"] == 690
            and values["solar_power"] == 675
        )

    # ======================================
    # NEGATIVE INTEGRATION REGRESSION
    # TESTS 91-100
    # ======================================

    async def test_negative_integration(self):

        fixture = ModbusTestFixture

        verification, commands = (
            await self.verify_fixture([
                fixture.damaged_crc()
            ])
        )

        self.check(
            "91 Invalid CRC rejected",
            not verification.verified
            and not verification.compatible
            and verification.samples_checked == 0
            and len(commands) == 1
            and "failed_stage:protocol_verification"
            in verification.errors
        )

        verification, commands = (
            await self.verify_fixture([
                fixture.response(address=2)
            ])
        )

        self.check(
            "92 Wrong response address rejected",
            not verification.verified
            and verification.samples_checked == 0
            and len(commands) == 1
            and "failed_stage:protocol_verification"
            in verification.errors
        )

        verification, commands = (
            await self.verify_fixture([
                fixture.response()[:-4]
            ])
        )

        self.check(
            "93 Truncated response rejected",
            not verification.verified
            and verification.samples_checked == 0
            and len(commands) == 1
            and "failed_stage:protocol_verification"
            in verification.errors
        )

        verification, commands = (
            await self.verify_fixture([b""])
        )

        self.check(
            "94 Empty response rejected",
            not verification.verified
            and verification.samples_checked == 0
            and "failed_stage:response_validation"
            in verification.errors
        )

        verification, commands = (
            await self.verify_fixture([
                fixture.response(
                    changes={215: 600}
                )
            ])
        )

        self.check(
            "95 Invalid battery voltage rejected",
            not verification.verified
            and verification.samples_checked == 0
            and "failed_stage:profile_range_validation"
            in verification.errors
            and "measurement_above_limit:battery_voltage"
            in verification.errors
        )

        verification, commands = (
            await self.verify_fixture(
                [fixture.response()],
                address=0
            )
        )

        self.check(
            "96 Invalid connection address rejected",
            not verification.verified
            and not commands
            and "failed_stage:command_building"
            in verification.errors
        )

        verification, commands = (
            await self.verify_fixture(
                [fixture.response()],
                candidate_changes={
                    "profile_version": "999.0.0"
                }
            )
        )

        self.check(
            "97 Wrong profile version rejected",
            not verification.verified
            and not commands
            and "verification_configuration_error"
            in verification.errors
            and "failed_stage:profile_loading"
            in verification.errors
        )

        verification, commands = (
            await self.verify_fixture([
                fixture.response(),
                fixture.damaged_crc()
            ])
        )

        self.check(
            "98 Second sample failure detected",
            not verification.verified
            and verification.samples_checked == 1
            and len(commands) == 2
            and "failed_stage:protocol_verification"
            in verification.errors
        )

        verification, commands = (
            await self.verify_fixture([
                fixture.response()
            ])
        )

        self.check(
            "99 Unchanged measurements reported",
            verification.samples_checked == 3
            and verification.checks[
                "data_changes"
            ] == 0
            and "measurements_unchanged"
            in verification.warnings
        )

        self.check(
            "100 Unchanged data never enables control",
            verification.read_only is True
            and verification.checks[
                "control_allowed"
            ] is False
        )

    # ======================================
    # RUN ALL DISCOVERY TESTS
    # ======================================

    async def run(self):

        self.passed = 0
        self.failed = 0
        self.results = []

        section_errors = 0

        print("")
        print("=" * 50)
        print("DISCOVERY TEST SUITE")
        print("=" * 50)

        sections = (
            self.test_base,
            self.test_registry,
            self.test_adapter,
            self.test_failures,
            self.test_service,
            self.test_matching,
            self.test_connection_regression,
            self.test_protocol_integration,
            self.test_negative_integration
        )

        for section in sections:

            try:

                await section()

            except Exception as error:

                section_errors += 1

                print(
                    "SECTION ERROR:",
                    section.__name__,
                    type(error).__name__
                )

        total = self.passed + self.failed

        successful = (
            self.failed == 0
            and section_errors == 0
            and total == self.EXPECTED_TESTS
        )

        print("=" * 50)

        print(
            f"DISCOVERY TESTS: "
            f"{self.passed}/{self.EXPECTED_TESTS}"
        )

        print(f"FAILED: {self.failed}")
        print(f"EXECUTED: {total}")
        print(f"SECTION ERRORS: {section_errors}")

        print("=" * 50)

        return {
            "successful": successful,
            "passed": self.passed,
            "failed": self.failed,
            "total": total,
            "expected": self.EXPECTED_TESTS,
            "results": self.results
        }


# ==========================================
# GLOBAL TEST INSTANCE
# ==========================================


discovery_test = DiscoveryTest()
