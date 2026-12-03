import asyncio
import json
import tempfile

from pathlib import Path
from copy import deepcopy
from types import SimpleNamespace
from dataclasses import replace
from unittest.mock import AsyncMock

from app.discovery.base import (
    DiscoveryRequest,
    DiscoveryResult,
    DiscoveryValidation,
    DiscoveryCandidate
)

from app.discovery.registry import (
    DiscoveryRegistry
)

from app.discovery.loader import (
    DiscoveryLoader
)

from app.discovery.service import (
    DiscoveryService
)

from app.discovery.matcher import (
    DiscoveryMatcher
)

from app.discovery.verifier import (
    DiscoveryVerifier
)

from app.discovery.adapters.dessmonitor import (
    DessMonitorDiscoveryAdapter
)

from app.protocols.base import (
    ProtocolCommand
)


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
                "plant": [
                    {
                        "pid": 1001,
                        "uid": 2001,
                        "name": "Test plant"
                    }
                ]
            },

            "webQueryCollectorsEs": {
                "total": 1,
                "page": 0,
                "pagesize": 1,
                "collector": [
                    {
                        "pn": "TEST-PN-001",
                        "pid": 1001,
                        "alias": "Test gateway",
                        "status": 0,
                        "load": 1
                    }
                ]
            },

            "queryCollectorDevices": {
                "pn": "TEST-PN-001",
                "alias": "Test gateway",
                "dev": [
                    {
                        "sn": "TEST-SN-001",
                        "devcode": 2376,
                        "devaddr": 1,
                        "alias": "Test inverter"
                    }
                ]
            }
        }

    async def handle_request(
        self,
        action,
        parameters
    ):

        if action not in self.responses:

            raise RuntimeError(
                "Unexpected test action"
            )

        response = self.responses[action]

        if isinstance(response, Exception):

            raise response

        return deepcopy(response)


# ==========================================
# DISCOVERY TEST SUITE
# ==========================================


class DiscoveryTest:

    EXPECTED_TESTS = 70

    test_id = "discovery"

    def __init__(self):

        self.passed = 0

        self.failed = 0

        self.results = []

    # ======================================
    # TEST HELPERS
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
        function
    ):

        try:

            function()

        except Exception:

            self.check(name, True)

        else:

            self.check(name, False)

    async def expect_async_error(
        self,
        name,
        function
    ):

        try:

            await function()

        except Exception:

            self.check(name, True)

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

    # ======================================
    # BASE VALIDATION TESTS
    # 10 TESTS
    # ======================================

    async def test_base(self):

        request = self.make_request()

        DiscoveryValidation.validate_request(
            request
        )

        self.check(
            "01 Valid cloud request",
            True
        )

        self.expect_error(
            "02 Missing provider",
            lambda: DiscoveryValidation.validate_request(
                self.make_request(
                    provider_id=None
                )
            )
        )

        self.expect_error(
            "03 Missing cloud account",
            lambda: DiscoveryValidation.validate_request(
                self.make_request(
                    cloud_account_id=None
                )
            )
        )

        self.expect_error(
            "04 Invalid connection mode",
            lambda: DiscoveryValidation.validate_request(
                self.make_request(
                    connection_mode="invalid"
                )
            )
        )

        self.expect_error(
            "05 Empty user identifier",
            lambda: DiscoveryValidation.validate_request(
                self.make_request(
                    user_id=""
                )
            )
        )

        self.expect_error(
            "06 Foreign user rejected",
            lambda: DiscoveryValidation.validate_ownership(
                request,
                "other-user"
            )
        )

        self.expect_error(
            "07 Invalid request parameters",
            lambda: DiscoveryValidation.validate_request(
                self.make_request(
                    parameters=[]
                )
            )
        )

        self.expect_error(
            "08 Invalid identifier characters",
            lambda: DiscoveryValidation.validate_identifier(
                "invalid\nidentifier",
                "test"
            )
        )

        self.expect_error(
            "09 Missing direct transport",
            lambda: DiscoveryValidation.validate_request(
                self.make_request(
                    connection_mode="direct",
                    transport_id=None
                )
            )
        )

        self.expect_error(
            "10 Missing gateway identifier",
            lambda: DiscoveryValidation.validate_request(
                self.make_request(
                    connection_mode="gateway",
                    gateway_id=None
                )
            )
        )

    # ======================================
    # REGISTRY AND LOADER TESTS
    # 10 TESTS
    # ======================================

    async def test_registry(self):

        registry = DiscoveryRegistry()

        registry.register(
            DessMonitorDiscoveryAdapter
        )

        self.check(
            "11 Adapter registered",
            registry.exists("dessmonitor")
        )

        self.check(
            "12 Registry count",
            registry.count() == 1
        )

        self.expect_error(
            "13 Duplicate adapter rejected",
            lambda: registry.register(
                DessMonitorDiscoveryAdapter
            )
        )

        self.expect_error(
            "14 Unknown adapter rejected",
            lambda: registry.get(
                "unknown_adapter"
            )
        )

        self.expect_error(
            "15 Invalid adapter class",
            lambda: registry.register(object)
        )

        loader = DiscoveryLoader()

        configuration = (
            loader.read_configuration()
        )

        with tempfile.TemporaryDirectory() as directory:

            path = (
                Path(directory)
                / "registry.json"
            )

            data = deepcopy(configuration)

            for record in data["adapters"]:

                record["enabled"] = False

                record["available_for_users"] = False

            path.write_text(
                json.dumps(data),
                encoding="utf-8"
            )

            test_loader = DiscoveryLoader(path)

            self.check(
                "16 Disabled adapters not loaded",
                test_loader.load() == 0
            )

            self.check(
                "17 Disabled adapters not public",
                test_loader.list_adapters() == []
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
                test_loader.load
            )

            self.check(
                "19 Previous safe registry preserved",
                test_loader.get_policy()[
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
                test_loader.load
            )

    # ======================================
    # ADAPTER TESTS
    # 20 TESTS
    # ======================================

    async def test_adapter(self):

        request = self.make_request()

        provider = MockDiscoveryProvider()

        adapter = self.make_adapter(
            provider
        )

        try:

            self.check(
                "21 Supported request",
                adapter.supports(request)
            )

            self.check(
                "22 Foreign user unsupported",
                not adapter.supports(
                    self.make_request(
                        user_id="other-user"
                    )
                )
            )

            self.check(
                "23 Foreign account unsupported",
                not adapter.supports(
                    self.make_request(
                        cloud_account_id="other-account"
                    )
                )
            )

            result = await adapter.discover(
                request
            )

            self.check(
                "24 Discovery successful",
                result.successful
            )

            self.check(
                "25 Discovery complete",
                result.complete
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
                for call in provider.request.call_args_list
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
                )
            )

            self.check(
                "38 Write capability disabled",
                adapter.get_capabilities()[
                    "write_commands"
                ] is False
            )

        finally:

            await adapter.close()

        self.check(
            "39 Provider closed",
            provider.close.await_count == 1
        )

        self.check(
            "40 Closed adapter unsupported",
            not adapter.supports(request)
        )

    # ======================================
    # FAILURE AND PAGINATION TESTS
    # 10 TESTS
    # ======================================

    async def test_failures(self):

        request = self.make_request()

        provider = MockDiscoveryProvider()

        provider.authenticate.side_effect = (
            RuntimeError("Test authentication error")
        )

        adapter = self.make_adapter(provider)

        try:

            result = await adapter.discover(
                request
            )

            self.check(
                "41 Authentication failure handled",
                not result.successful
                and not result.complete
            )

        finally:

            await adapter.close()

        provider = MockDiscoveryProvider()

        provider.responses["queryPlants"] = {
            "total": 0,
            "page": 0,
            "pagesize": 0,
            "plant": []
        }

        adapter = self.make_adapter(provider)

        try:

            result = await adapter.discover(
                request
            )

            self.check(
                "42 Empty account handled",
                result.successful
                and result.complete
                and not result.devices
            )

        finally:

            await adapter.close()

        provider = MockDiscoveryProvider()

        provider.responses[
            "webQueryCollectorsEs"
        ] = RuntimeError(
            "Test collector failure"
        )

        adapter = self.make_adapter(provider)

        try:

            result = await adapter.discover(
                request
            )

            self.check(
                "43 Collector failure handled",
                not result.successful
                and not result.complete
            )

        finally:

            await adapter.close()

        provider = MockDiscoveryProvider()

        provider.responses[
            "queryCollectorDevices"
        ] = RuntimeError(
            "Test device failure"
        )

        adapter = self.make_adapter(provider)

        try:

            result = await adapter.discover(
                request
            )

            self.check(
                "44 Device query failure handled",
                not result.successful
                and len(result.gateways) == 1
            )

        finally:

            await adapter.close()

        provider = MockDiscoveryProvider()

        records = provider.responses[
            "queryCollectorDevices"
        ]["dev"]

        records.append(
            deepcopy(records[0])
        )

        adapter = self.make_adapter(provider)

        try:

            result = await adapter.discover(
                request
            )

            self.check(
                "45 Duplicate device excluded",
                len(result.devices) == 1
                and not result.complete
            )

        finally:

            await adapter.close()

        provider = MockDiscoveryProvider()

        provider.responses[
            "queryCollectorDevices"
        ]["pn"] = "OTHER-PN"

        adapter = self.make_adapter(provider)

        try:

            result = await adapter.discover(
                request
            )

            self.check(
                "46 Foreign collector response rejected",
                not result.successful
                and not result.devices
            )

        finally:

            await adapter.close()

        provider = MockDiscoveryProvider()

        provider.responses[
            "queryCollectorDevices"
        ]["dev"].append({
            "sn": "INVALID-DEVICE"
        })

        adapter = self.make_adapter(provider)

        try:

            result = await adapter.discover(
                request
            )

            self.check(
                "47 Partial result preserved",
                result.successful
                and not result.complete
                and len(result.devices) == 1
            )

        finally:

            await adapter.close()

        provider = MockDiscoveryProvider()

        async def paginated_response(
            action,
            parameters
        ):

            page = parameters["page"]

            return {
                "total": 2,
                "page": page,
                "pagesize": 1,
                "plant": [
                    {
                        "pid": 1001 + page,
                        "name": "Test plant"
                    }
                ]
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

            self.check(
                "49 Pagination requests correct",
                provider.request.await_count == 2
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
                adapter.discover_plants
            )

        finally:

            await adapter.close()

    # ======================================
    # SERVICE SECURITY TESTS
    # 10 TESTS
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

        self.check(
            "51 Discovery service initialized",
            service.get_status()[
                "initialized"
            ]
        )

        verified = (
            await service.verify_account_ownership(
                request
            )
        )

        self.check(
            "52 Account ownership accepted",
            verified is account
        )

        account_service.get_account.return_value = (
            None
        )

        await self.expect_async_error(
            "53 Missing account rejected",
            lambda: service.verify_account_ownership(
                request
            )
        )

        account_service.get_account.return_value = (
            account
        )

        account.enabled = False

        await self.expect_async_error(
            "54 Disabled account rejected",
            lambda: service.verify_account_ownership(
                request
            )
        )

        account.enabled = True

        account.user_id = "other-user"

        await self.expect_async_error(
            "55 Foreign account rejected",
            lambda: service.verify_account_ownership(
                request
            )
        )

        account.user_id = "test-user"

        self.expect_error(
            "56 Password field rejected",
            lambda: service.validate_safe_data({
                "password": "test-value"
            })
        )

        self.expect_error(
            "57 Nested token rejected",
            lambda: service.validate_safe_data({
                "metadata": {
                    "access_token": "test-value"
                }
            })
        )

        self.expect_error(
            "58 Signed URL rejected",
            lambda: service.validate_safe_data(
                "https://example.invalid/?token=test"
            )
        )

        self.expect_error(
            "59 Invalid timeout rejected",
            lambda: service.validate_timeout(0)
        )

        await service.shutdown()

        self.check(
            "60 Service shutdown completed",
            not service.get_status()[
                "initialized"
            ]
        )

    # ======================================
    # MATCHER AND VERIFIER TESTS
    # 10 TESTS
    # ======================================

    async def test_matching(self):

        request = self.make_request()

        adapter = self.make_adapter()

        try:

            result = await adapter.discover(
                request
            )

        finally:

            await adapter.close()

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

                for candidate
                in matched.candidates
            )
        )

        self.check(
            "63 Verification remains mandatory",
            matched.verification_required
            is True
        )

        unknown_device = replace(
            device,
            device_code="999999"
        )

        unknown = matcher.match(
            request,
            unknown_device
        )

        self.check(
            "64 Unknown device handled",
            unknown.status == "unknown"
        )

        manual = matcher.select_manual(
            request,
            device,
            "anenji_4_2kw_24v"
        )

        self.check(
            "65 Manual profile selection",
            manual.status == "manual"
        )

        self.check(
            "66 Manual selection requires verification",
            manual.verification_required
            is True
        )

        verifier = DiscoveryVerifier()

        self.expect_error(
            "67 Insufficient samples rejected",
            lambda: verifier.validate_parameters(
                1,
                10,
                120
            )
        )

        self.expect_error(
            "68 Invalid measurement rejected",
            lambda: verifier.validate_values({
                "power": float("nan")
            })
        )

        protocol = SimpleNamespace(
            protocol_id="modbus_rtu",
            validate_command=lambda command: True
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
                write_command
            )
        )

        self.check(
            "70 Automatic control prohibited",
            verifier.get_capabilities()[
                "automatic_control_activation"
            ] is False
        )

    # ======================================
    # RUN ALL DISCOVERY TESTS
    # ======================================

    async def run(self):

        self.passed = 0

        self.failed = 0

        self.results = []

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
            self.test_matching
        )

        for section in sections:

            try:

                await section()

            except Exception as error:

                print(
                    "SECTION ERROR:",
                    section.__name__,
                    type(error).__name__
                )

        total = self.passed + self.failed

        successful = (
            self.failed == 0
            and total == self.EXPECTED_TESTS
        )

        print("=" * 50)

        print(
            f"DISCOVERY TESTS: "
            f"{self.passed}/{self.EXPECTED_TESTS}"
        )

        print(f"FAILED: {self.failed}")

        print(f"EXECUTED: {total}")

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
