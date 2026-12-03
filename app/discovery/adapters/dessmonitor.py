from datetime import datetime, timezone
from copy import deepcopy

from app.discovery.base import (
    DiscoveryAdapter,
    DiscoveryRequest,
    DiscoveryResult,
    DiscoveredGateway,
    DiscoveredDevice,
    DiscoveryValidation,
    DiscoveryValidationError,
    DiscoveryOwnershipError,
    DiscoveryResponseError
)


# ==========================================
# DESSMONITOR DISCOVERY ADAPTER
# ==========================================


class DessMonitorDiscoveryAdapter(
    DiscoveryAdapter
):

    adapter_id = "dessmonitor"

    adapter_name = "DESSMonitor Discovery"

    adapter_version = "1.0.0"

    PROVIDER_ID = "dessmonitor"

    PAGE_SIZE = 50

    MAX_PAGES = 100

    MAX_PLANTS = 1000

    MAX_GATEWAYS = 1000

    MAX_DEVICES = 1000

    ALLOWED_ACTIONS = frozenset({
        "queryPlants",
        "webQueryCollectorsEs",
        "queryCollectorDevices"
    })

    # ======================================
    # INITIALIZATION
    # ======================================

    def __init__(
        self,
        provider,
        user_id,
        cloud_account_id
    ):

        if provider is None:

            raise DiscoveryValidationError(
                "Cloud provider required"
            )

        if getattr(
            provider,
            "provider_id",
            None
        ) != self.PROVIDER_ID:

            raise DiscoveryValidationError(
                "Invalid cloud provider"
            )

        for method_name in (
            "authenticate",
            "request",
            "close"
        ):

            if not callable(
                getattr(
                    provider,
                    method_name,
                    None
                )
            ):

                raise DiscoveryValidationError(
                    "Invalid provider interface"
                )

        DiscoveryValidation.validate_identifier(
            user_id,
            "user_id"
        )

        DiscoveryValidation.validate_identifier(
            cloud_account_id,
            "cloud_account_id"
        )

        self.provider = provider

        self.user_id = user_id

        self.cloud_account_id = cloud_account_id

        self._closed = False

    # ======================================
    # ADAPTER CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "automatic_discovery": True,

            "cloud_discovery": True,

            "local_discovery": False,

            "direct_discovery": False,

            "gateway_discovery": False,

            "gateway_identification": True,

            "device_identification": True,

            "multiple_devices": True,

            "protocol_detection": False,

            "profile_matching": False,

            "read_only_verification": False,

            "manual_fallback": True,

            "write_commands": False
        }

    # ======================================
    # REQUEST COMPATIBILITY
    # ======================================

    def supports(self, request):

        if not isinstance(
            request,
            DiscoveryRequest
        ):

            return False

        return (
            not self._closed
            and request.connection_mode == "cloud"
            and request.provider_id == self.PROVIDER_ID
            and request.user_id == self.user_id
            and request.cloud_account_id
                == self.cloud_account_id
            and request.transport_id in (
                None,
                "http"
            )
        )

    # ======================================
    # REQUEST OWNERSHIP
    # ======================================

    def validate_discovery_request(
        self,
        request
    ):

        DiscoveryValidation.validate_request(
            request
        )

        if request.user_id != self.user_id:

            raise DiscoveryOwnershipError(
                "Discovery user mismatch"
            )

        if (
            request.cloud_account_id
            != self.cloud_account_id
        ):

            raise DiscoveryOwnershipError(
                "Discovery account mismatch"
            )

        if not self.supports(request):

            raise DiscoveryValidationError(
                "Unsupported discovery request"
            )

    # ======================================
    # RESPONSE FIELD VALIDATION
    # ======================================

    @staticmethod
    def read_identifier(
        record,
        field_name
    ):

        value = record.get(field_name)

        if type(value) is int:

            if value < 0:

                raise DiscoveryResponseError(
                    "Invalid numeric identifier"
                )

            value = str(value)

        if not isinstance(value, str):

            raise DiscoveryResponseError(
                "Missing device identifier"
            )

        DiscoveryValidation.validate_identifier(
            value,
            field_name
        )

        return value

    @staticmethod
    def read_optional_text(
        record,
        field_name
    ):

        value = record.get(field_name)

        if not isinstance(value, str):

            return None

        value = value.strip()

        if not value or len(value) > 255:

            return None

        if any(
            ord(character) < 32
            or ord(character) == 127
            for character in value
        ):

            return None

        return value

    @staticmethod
    def read_nonnegative_integer(
        record,
        field_name
    ):

        value = record.get(field_name)

        if (
            type(value) is not int
            or value < 0
        ):

            raise DiscoveryResponseError(
                "Invalid numeric response field"
            )

        return value

    # ======================================
    # READ-ONLY CLOUD REQUEST
    # ======================================

    async def request(
        self,
        action,
        parameters
    ):

        if self._closed:

            raise DiscoveryValidationError(
                "Discovery adapter closed"
            )

        if action not in self.ALLOWED_ACTIONS:

            raise DiscoveryValidationError(
                "Discovery action prohibited"
            )

        if not isinstance(parameters, dict):

            raise DiscoveryValidationError(
                "Invalid cloud parameters"
            )

        result = await self.provider.request(
            action,
            deepcopy(parameters)
        )

        if not isinstance(result, dict):

            raise DiscoveryResponseError(
                "Invalid cloud response"
            )

        return result

    # ======================================
    # PAGINATED CLOUD REQUEST
    # ======================================

    async def read_pages(
        self,
        action,
        collection_name,
        identity_field,
        parameters,
        maximum_records
    ):

        records = []

        seen = set()

        expected_total = None

        for page in range(self.MAX_PAGES):

            query = dict(parameters)

            query["page"] = page

            query["pagesize"] = self.PAGE_SIZE

            result = await self.request(
                action,
                query
            )

            total = self.read_nonnegative_integer(
                result,
                "total"
            )

            returned_page = (
                self.read_nonnegative_integer(
                    result,
                    "page"
                )
            )

            if returned_page != page:

                raise DiscoveryResponseError(
                    "Unexpected cloud page"
                )

            if total > maximum_records:

                raise DiscoveryResponseError(
                    "Discovery record limit exceeded"
                )

            if expected_total is None:

                expected_total = total

            elif total != expected_total:

                raise DiscoveryResponseError(
                    "Cloud collection changed during discovery"
                )

            items = result.get(
                collection_name
            )

            if not isinstance(items, list):

                raise DiscoveryResponseError(
                    "Invalid cloud collection"
                )

            if not items:

                if len(records) == total:

                    return records

                raise DiscoveryResponseError(
                    "Incomplete cloud collection"
                )

            for item in items:

                if not isinstance(item, dict):

                    raise DiscoveryResponseError(
                        "Invalid cloud collection record"
                    )

                identity = self.read_identifier(
                    item,
                    identity_field
                )

                if identity in seen:

                    raise DiscoveryResponseError(
                        "Duplicate cloud collection record"
                    )

                seen.add(identity)

                records.append(item)

                if len(records) > maximum_records:

                    raise DiscoveryResponseError(
                        "Discovery record limit exceeded"
                    )

            if len(records) == total:

                return records

            if len(records) > total:

                raise DiscoveryResponseError(
                    "Unexpected cloud collection size"
                )

        raise DiscoveryResponseError(
            "Discovery pagination limit exceeded"
        )

    # ======================================
    # DISCOVER PLANTS
    # ======================================

    async def discover_plants(self):

        return await self.read_pages(
            action="queryPlants",
            collection_name="plant",
            identity_field="pid",
            parameters={},
            maximum_records=self.MAX_PLANTS
        )

    # ======================================
    # DISCOVER COLLECTORS
    # ======================================

    async def discover_collectors(
        self,
        plant_id
    ):

        return await self.read_pages(
            action="webQueryCollectorsEs",
            collection_name="collector",
            identity_field="pn",
            parameters={
                "plantid": plant_id
            },
            maximum_records=self.MAX_GATEWAYS
        )

    # ======================================
    # DISCOVER COLLECTOR DEVICES
    # ======================================

    async def discover_collector_devices(
        self,
        pn
    ):

        result = await self.request(
            "queryCollectorDevices",
            {
                "pn": pn
            }
        )

        returned_pn = self.read_identifier(
            result,
            "pn"
        )

        if returned_pn != pn:

            raise DiscoveryResponseError(
                "Collector identity mismatch"
            )

        devices = result.get("dev")

        if not isinstance(devices, list):

            raise DiscoveryResponseError(
                "Invalid collector device list"
            )

        if len(devices) > self.MAX_DEVICES:

            raise DiscoveryResponseError(
                "Device limit exceeded"
            )

        return devices

    # ======================================
    # BUILD NORMALIZED GATEWAY
    # ======================================

    def build_gateway(
        self,
        request,
        plant,
        collector
    ):

        pn = self.read_identifier(
            collector,
            "pn"
        )

        plant_id = self.read_identifier(
            plant,
            "pid"
        )

        collector_plant_id = (
            self.read_identifier(
                collector,
                "pid"
            )
        )

        if collector_plant_id != plant_id:

            raise DiscoveryResponseError(
                "Collector plant mismatch"
            )

        metadata = {
            "plant_id": plant_id
        }

        plant_name = self.read_optional_text(
            plant,
            "name"
        )

        if plant_name is not None:

            metadata["plant_name"] = plant_name

        alias = self.read_optional_text(
            collector,
            "alias"
        )

        if alias is not None:

            metadata["alias"] = alias

        for field_name in (
            "status",
            "load"
        ):

            value = collector.get(
                field_name
            )

            if type(value) is int:

                metadata[
                    "dess_" + field_name
                ] = value

        gateway = DiscoveredGateway(
            external_gateway_id=pn,

            user_id=request.user_id,

            request_id=request.request_id,

            gateway_type="unknown",

            provider_id=self.PROVIDER_ID,

            cloud_account_id=(
                request.cloud_account_id
            ),

            serial_number=pn,

            transport_id="http",

            connection_type="cloud",

            online=None,

            connection_parameters={
                "pn": pn
            },

            metadata=metadata
        )

        DiscoveryValidation.validate_gateway(
            request,
            gateway
        )

        return gateway

    # ======================================
    # BUILD NORMALIZED DEVICE
    # ======================================

    def build_device(
        self,
        request,
        gateway,
        record
    ):

        if not isinstance(record, dict):

            raise DiscoveryResponseError(
                "Invalid device record"
            )

        pn = gateway.external_gateway_id

        sn = self.read_identifier(
            record,
            "sn"
        )

        device_code = (
            self.read_nonnegative_integer(
                record,
                "devcode"
            )
        )

        device_address = (
            self.read_nonnegative_integer(
                record,
                "devaddr"
            )
        )

        alias = self.read_optional_text(
            record,
            "alias"
        )

        metadata = {
            "plant_id":
                gateway.metadata["plant_id"]
        }

        if alias is not None:

            metadata["alias"] = alias

        device = DiscoveredDevice(
            external_device_id=sn,

            user_id=request.user_id,

            request_id=request.request_id,

            connection_mode="cloud",

            provider_id=self.PROVIDER_ID,

            cloud_account_id=(
                request.cloud_account_id
            ),

            external_gateway_id=pn,

            transport_id="http",

            device_type=None,

            name=alias,

            manufacturer=None,

            model=None,

            serial_number=sn,

            firmware_version=None,

            hardware_version=None,

            device_code=str(device_code),

            device_address=str(device_address),

            protocol_hint=None,

            rated_power_w=None,

            nominal_voltage=None,

            online=None,

            connection_parameters={
                "pn": pn,
                "sn": sn,
                "devcode": device_code,
                "devaddr": device_address
            },

            metadata=metadata
        )

        DiscoveryValidation.validate_device(
            request,
            device
        )

        return device

    # ======================================
    # BUILD DISCOVERY RESULT
    # ======================================

    def build_result(
        self,
        request,
        started_at,
        successful,
        complete,
        gateways=(),
        devices=(),
        errors=(),
        warnings=()
    ):

        result = DiscoveryResult(
            request_id=request.request_id,

            user_id=request.user_id,

            adapter_id=self.adapter_id,

            successful=successful,

            complete=complete,

            gateways=tuple(gateways),

            devices=tuple(devices),

            errors=tuple(
                dict.fromkeys(errors)
            ),

            warnings=tuple(
                dict.fromkeys(warnings)
            ),

            started_at=started_at,

            completed_at=datetime.now(
                timezone.utc
            )
        )

        DiscoveryValidation.validate_result(
            request,
            result,
            adapter_id=self.adapter_id
        )

        return result

    # ======================================
    # MAIN DISCOVERY PROCESS
    # ======================================

    async def discover(self, request):

        self.validate_discovery_request(
            request
        )

        started_at = datetime.now(
            timezone.utc
        )

        gateways = []

        devices = []

        warnings = []

        seen_gateways = set()

        seen_devices = set()

        # Authenticate using this user's
        # dedicated cloud provider instance.

        try:

            await self.provider.authenticate()

        except Exception:

            return self.build_result(
                request,
                started_at,
                successful=False,
                complete=False,
                errors=(
                    "cloud_authentication_failed",
                )
            )

        # Step 1: Discover all plants.

        try:

            plants = await self.discover_plants()

        except Exception:

            return self.build_result(
                request,
                started_at,
                successful=False,
                complete=False,
                errors=(
                    "plant_discovery_failed",
                )
            )

        if not plants:

            return self.build_result(
                request,
                started_at,
                successful=True,
                complete=True,
                warnings=(
                    "no_plants_found",
                )
            )

        complete = True

        successful_plant_queries = 0

        successful_device_queries = 0

        # Step 2: Discover collectors
        # belonging to each plant.

        for plant in plants:

            plant_id = self.read_identifier(
                plant,
                "pid"
            )

            try:

                collectors = (
                    await self.discover_collectors(
                        plant_id
                    )
                )

                successful_plant_queries += 1

            except Exception:

                complete = False

                warnings.append(
                    "collector_discovery_failed"
                )

                continue

            for collector in collectors:

                try:

                    gateway = self.build_gateway(
                        request,
                        plant,
                        collector
                    )

                except Exception:

                    complete = False

                    warnings.append(
                        "invalid_collector_record"
                    )

                    continue

                pn = gateway.external_gateway_id

                if pn in seen_gateways:

                    complete = False

                    warnings.append(
                        "duplicate_collector"
                    )

                    continue

                if len(gateways) >= self.MAX_GATEWAYS:

                    return self.build_result(
                        request,
                        started_at,
                        successful=False,
                        complete=False,
                        gateways=gateways,
                        devices=devices,
                        errors=(
                            "gateway_limit_exceeded",
                        ),
                        warnings=warnings
                    )

                seen_gateways.add(pn)

                gateways.append(gateway)

                # Step 3: Discover devices
                # connected to this collector.

                try:

                    records = (
                        await self.discover_collector_devices(
                            pn
                        )
                    )

                    successful_device_queries += 1

                except Exception:

                    complete = False

                    warnings.append(
                        "device_discovery_failed"
                    )

                    continue

                for record in records:

                    try:

                        device = self.build_device(
                            request,
                            gateway,
                            record
                        )

                    except Exception:

                        complete = False

                        warnings.append(
                            "invalid_device_record"
                        )

                        continue

                    identity = (
                        device.external_gateway_id,
                        device.external_device_id,
                        device.device_address
                    )

                    if identity in seen_devices:

                        complete = False

                        warnings.append(
                            "duplicate_device"
                        )

                        continue

                    if len(devices) >= self.MAX_DEVICES:

                        return self.build_result(
                            request,
                            started_at,
                            successful=False,
                            complete=False,
                            gateways=gateways,
                            devices=devices,
                            errors=(
                                "device_limit_exceeded",
                            ),
                            warnings=warnings
                        )

                    seen_devices.add(identity)

                    devices.append(device)

        # Distinguish a valid empty result
        # from failed discovery requests.

        if successful_plant_queries == 0:

            return self.build_result(
                request,
                started_at,
                successful=False,
                complete=False,
                errors=(
                    "all_collector_queries_failed",
                ),
                warnings=warnings
            )

        if gateways and successful_device_queries == 0:

            return self.build_result(
                request,
                started_at,
                successful=False,
                complete=False,
                gateways=gateways,
                errors=(
                    "all_device_queries_failed",
                ),
                warnings=warnings
            )

        if not gateways:

            warnings.append(
                "no_collectors_found"
            )

        if not devices:

            warnings.append(
                "no_devices_found"
            )

        if devices:

            warnings.append(
                "device_profile_verification_required"
            )

        return self.build_result(
            request,
            started_at,
            successful=True,
            complete=complete,
            gateways=gateways,
            devices=devices,
            warnings=warnings
        )

    # ======================================
    # CLOSE PROVIDER CONNECTION
    # ======================================

    async def close(self):

        if self._closed:

            return

        await self.provider.close()

        self._closed = True
