import asyncio
import time

from copy import deepcopy
from datetime import datetime, timezone

from app.devices.base import (
    Device,
    DeviceInfo,
    DeviceConnection,
    DeviceMeasurement,
    DeviceStatus,
    DeviceVerification,
    DeviceError,
    DeviceConnectionError,
    DeviceCompatibilityError,
    DeviceResponseError,
    DeviceCapabilityError
)

from app.protocols.base import (
    DeviceProtocol,
    ProtocolCommand
)

from app.gateways.base import (
    Gateway,
    GatewayDevice
)

from app.clouds.base import (
    CloudProvider,
    CloudDevice
)


class ProfiledDevice(Device):

    device_adapter_id = "profiled"

    device_adapter_name = "Profile Based Device"

    device_adapter_version = "1.0.0"

    def __init__(
        self,
        device: DeviceInfo,
        connection: DeviceConnection,
        profile: dict,
        protocol: DeviceProtocol,
        gateway=None,
        gateway_device=None,
        provider=None,
        cloud_device=None
    ):

        self.validate_device(device)

        self.validate_connection(
            device,
            connection
        )

        if not isinstance(profile, dict):

            raise DeviceCompatibilityError(
                "Invalid device profile"
            )

        if not isinstance(
            protocol,
            DeviceProtocol
        ):

            raise DeviceCompatibilityError(
                "Invalid device protocol"
            )

        if profile.get("protocol") != protocol.protocol_id:

            raise DeviceCompatibilityError(
                "Profile protocol mismatch"
            )

        if device.protocol_id != protocol.protocol_id:

            raise DeviceCompatibilityError(
                "Device protocol mismatch"
            )

        if (
            not device.profile_id
            or device.profile_id != profile.get("profile_id")
        ):

            raise DeviceCompatibilityError(
                "Device profile mismatch"
            )

        if (
            device.profile_version is not None
            and device.profile_version != profile.get("profile_version")
        ):

            raise DeviceCompatibilityError(
                "Device profile version mismatch"
            )

        if connection.connection_mode != "cloud":

            raise DeviceCapabilityError(
                "Connection mode not implemented"
            )

        if (
            profile.get("cloud") is not None
            and profile["cloud"] != connection.provider_id
        ):

            raise DeviceCompatibilityError(
                "Profile cloud mismatch"
            )

        if (
            profile.get("device_code") is not None
            and str(profile["device_code"])
            != str(connection.device_code)
        ):

            raise DeviceCompatibilityError(
                "Profile device code mismatch"
            )

        self.device = deepcopy(device)

        self.connection = deepcopy(connection)

        self.profile = deepcopy(profile)

        self.protocol = protocol

        self.gateway = gateway

        self.gateway_device = deepcopy(
            gateway_device
        )

        self.provider = provider

        self.cloud_device = deepcopy(
            cloud_device
        )

        self.lock = asyncio.Lock()

        self.connected = False

        self.verified = False

        self.online = None

        self.last_success = None

        self.last_attempt = None

        self.last_measurement = None

        self.last_verification = None

        self.consecutive_errors = 0

        self.error_code = None

        self.validate_route()

    def validate_route(self):

        if self.connection.gateway_id is not None:

            if not isinstance(
                self.gateway,
                Gateway
            ):

                raise DeviceConnectionError(
                    "Gateway adapter required"
                )

            if not isinstance(
                self.gateway_device,
                GatewayDevice
            ):

                raise DeviceConnectionError(
                    "Gateway device required"
                )

            if (
                self.gateway.gateway_adapter_id
                != self.connection.gateway_adapter_id
            ):

                raise DeviceConnectionError(
                    "Gateway adapter mismatch"
                )

            if (
                self.gateway_device.gateway_id
                != self.connection.gateway_id
            ):

                raise DeviceConnectionError(
                    "Gateway ID mismatch"
                )

            if (
                self.gateway_device.device_id
                != self.connection.external_device_id
            ):

                raise DeviceConnectionError(
                    "Gateway device mismatch"
                )

            if (
                str(self.gateway_device.device_address)
                != str(self.connection.device_address)
            ):

                raise DeviceConnectionError(
                    "Gateway device address mismatch"
                )

            if (
                str(self.gateway_device.device_code)
                != str(self.connection.device_code)
            ):

                raise DeviceConnectionError(
                    "Gateway device code mismatch"
                )

            if (
                self.provider is not None
                or self.cloud_device is not None
            ):

                raise DeviceConnectionError(
                    "Ambiguous device route"
                )

        else:

            if (
                self.gateway is not None
                or self.gateway_device is not None
            ):

                raise DeviceConnectionError(
                    "Unexpected gateway configuration"
                )

            if not isinstance(
                self.provider,
                CloudProvider
            ):

                raise DeviceConnectionError(
                    "Cloud provider required"
                )

            if not isinstance(
                self.cloud_device,
                CloudDevice
            ):

                raise DeviceConnectionError(
                    "Cloud device required"
                )

            self.provider.validate_device(
                self.cloud_device
            )

            if (
                self.provider.provider_id
                != self.connection.provider_id
            ):

                raise DeviceConnectionError(
                    "Cloud provider mismatch"
                )

            if (
                self.cloud_device.device_id
                != self.connection.external_device_id
            ):

                raise DeviceConnectionError(
                    "Cloud device mismatch"
                )

            if (
                str(self.cloud_device.device_address)
                != str(self.connection.device_address)
            ):

                raise DeviceConnectionError(
                    "Cloud device address mismatch"
                )

            if (
                str(self.cloud_device.device_code)
                != str(self.connection.device_code)
            ):

                raise DeviceConnectionError(
                    "Cloud device code mismatch"
                )

    def get_protocol_connection(self):

        parameters = deepcopy(
            self.connection.parameters
        )

        parameters.update({

            "device_address":
                self.connection.device_address,

            "device_code":
                self.connection.device_code,

            "provider_id":
                self.connection.provider_id,

            "transport_id":
                self.connection.transport_id,

            "gateway_id":
                self.connection.gateway_id
        })

        return parameters

    def ensure_enabled(self):

        if not self.device.enabled:

            raise DeviceCapabilityError(
                "Device disabled"
            )

    async def _connect(self):

        self.ensure_enabled()

        self.validate_route()

        if self.connected:

            return

        if self.gateway is not None:

            info = await self.gateway.get_gateway_info()

            if (
                info.gateway_id
                != self.connection.gateway_id
            ):

                raise DeviceConnectionError(
                    "Gateway information mismatch"
                )

            if (
                info.provider_id
                != self.connection.provider_id
            ):

                raise DeviceConnectionError(
                    "Gateway provider mismatch"
                )

            await self.gateway.connect()

        else:

            await self.provider.authenticate()

        self.connected = True

    async def connect(self):

        async with self.lock:

            try:

                await self._connect()

            except Exception:

                self.connected = False

                raise DeviceConnectionError(
                    "Device connection failed"
                ) from None

    async def disconnect(self):

        async with self.lock:

            self.connected = False

            self.online = None

            self.verified = False

    async def get_device_info(self):

        return deepcopy(self.device)

    async def get_status(self):

        return DeviceStatus(

            device_id=self.device.device_id,

            online=self.online,

            connected=self.connected,

            verified=self.verified,

            last_success=self.last_success,

            last_attempt=self.last_attempt,

            consecutive_errors=self.consecutive_errors,

            error_code=self.error_code
        )

    def build_read_commands(self):

        connection = self.get_protocol_connection()

        commands = self.protocol.build_read_commands(

            connection,

            self.profile
        )

        if not isinstance(commands, list) or not commands:

            raise DeviceCompatibilityError(
                "No device read commands"
            )

        for command in commands:

            if not isinstance(
                command,
                ProtocolCommand
            ):

                raise DeviceCompatibilityError(
                    "Invalid protocol command"
                )

            if command.read_only is not True:

                raise DeviceCapabilityError(
                    "Non-read command blocked"
                )

            if (
                command.protocol_id
                != self.protocol.protocol_id
            ):

                raise DeviceCompatibilityError(
                    "Command protocol mismatch"
                )

            self.protocol.validate_command(

                command,

                connection,

                self.profile
            )

        return commands

    async def _exchange(self, command):

        if command.read_only is not True:

            raise DeviceCapabilityError(
                "Device write command blocked"
            )

        self.protocol.validate_command(

            command,

            self.get_protocol_connection(),

            self.profile
        )

        if self.gateway is not None:

            response = await self.gateway.exchange(

                self.gateway_device,

                command.payload
            )

        else:

            response = await self.provider.exchange(

                self.cloud_device,

                command.payload
            )

        if (
            not isinstance(response, bytes)
            or not response
        ):

            raise DeviceResponseError(
                "Invalid device response"
            )

        return response

    def record_success(self):

        self.online = True

        self.connected = True

        self.last_success = datetime.now(
            timezone.utc
        )

        self.consecutive_errors = 0

        self.error_code = None

    def record_failure(self, error):

        self.online = None

        self.connected = False

        self.consecutive_errors += 1

        self.error_code = type(error).__name__

    async def verify(self):

        async with self.lock:

            self.ensure_enabled()

            self.verified = False

            self.last_attempt = datetime.now(
                timezone.utc
            )

            checks = {}

            errors = []

            warnings = []

            try:

                await self._connect()

                commands = self.build_read_commands()

                connection = (
                    self.get_protocol_connection()
                )

                for index, command in enumerate(
                    commands,
                    start=1
                ):

                    response = await self._exchange(
                        command
                    )

                    result = self.protocol.verify_response(

                        response,

                        command,

                        connection,

                        self.profile
                    )

                    checks[f"command_{index}"] = {

                        "operation":
                            command.operation,

                        "compatible":
                            result.compatible,

                        "checks":
                            deepcopy(result.checks)
                    }

                    errors.extend(
                        result.errors
                    )

                    warnings.extend(
                        result.warnings
                    )

                    if not result.compatible:

                        errors.append(
                            f"Command {index} verification failed"
                        )

                self.verified = (
                    not errors
                    and not warnings
                )

                if self.verified:

                    self.record_success()

                else:

                    self.error_code = (
                        "CompatibilityReviewRequired"
                    )

            except Exception as error:

                self.record_failure(error)

                errors.append(
                    type(error).__name__
                )

            verification = DeviceVerification(

                device_id=self.device.device_id,

                compatible=self.verified,

                profile_id=self.device.profile_id,

                protocol_id=self.protocol.protocol_id,

                checks=checks,

                errors=errors,

                warnings=warnings
            )

            self.last_verification = deepcopy(
                verification
            )

            return verification

    async def read(self):

        async with self.lock:

            self.ensure_enabled()

            if not self.verified:

                raise DeviceCompatibilityError(
                    "Device verification required"
                )

            self.last_attempt = datetime.now(
                timezone.utc
            )

            started = time.monotonic()

            try:

                await self._connect()

                commands = self.build_read_commands()

                connection = (
                    self.get_protocol_connection()
                )

                values = {}

                warnings = []

                for command in commands:

                    response = await self._exchange(
                        command
                    )

                    result = self.protocol.decode_response(

                        response,

                        command,

                        connection,

                        self.profile
                    )

                    if (
                        result.protocol_id
                        != self.protocol.protocol_id
                    ):

                        raise DeviceResponseError(
                            "Response protocol mismatch"
                        )

                    if not isinstance(
                        result.values,
                        dict
                    ):

                        raise DeviceResponseError(
                            "Invalid decoded values"
                        )

                    for key, value in result.values.items():

                        if (
                            key in values
                            and values[key] != value
                        ):

                            raise DeviceResponseError(
                                "Conflicting measurement values"
                            )

                        values[key] = value

                    warnings.extend(
                        result.warnings
                    )

                elapsed = round(

                    (time.monotonic() - started)

                    * 1000
                )

                measurement = DeviceMeasurement(

                    device_id=self.device.device_id,

                    user_id=self.device.user_id,

                    values=values,

                    measured_at=datetime.now(
                        timezone.utc
                    ),

                    response_ms=elapsed,

                    profile_id=self.device.profile_id,

                    protocol_id=self.protocol.protocol_id,

                    warnings=warnings
                )

                self.validate_measurement(

                    self.device,

                    measurement
                )

                self.last_measurement = deepcopy(
                    measurement
                )

                self.record_success()

                return measurement

            except Exception as error:

                self.record_failure(error)

                raise DeviceResponseError(
                    "Device reading failed: "
                    + type(error).__name__
                ) from None

    def get_capabilities(self):

        capabilities = self.profile.get(
            "capabilities",
            {}
        )

        result = super().get_capabilities()

        result.update({

            "live_monitoring": True,

            "device_verification": True,

            "cloud_connection": True,

            "direct_connection": False,

            "gateway_connection":
                self.gateway is not None,

            "solar_monitoring":
                capabilities.get("solar"),

            "grid_monitoring":
                capabilities.get("grid"),

            "battery_monitoring":
                capabilities.get("battery"),

            "load_monitoring":
                capabilities.get("load"),

            "temperature_monitoring":
                capabilities.get("temperature"),

            "energy_counters":
                capabilities.get("energy_counters"),

            "device_control": False,

            "automatic_control": False
        })

        return result
