from abc import ABC, abstractmethod

from dataclasses import dataclass, field

from datetime import datetime, timezone

from typing import Any, Dict, List, Optional


class DeviceError(RuntimeError):
    pass


class DeviceConnectionError(DeviceError):
    pass


class DeviceOwnershipError(DeviceError):
    pass


class DeviceCompatibilityError(DeviceError):
    pass


class DeviceResponseError(DeviceError):
    pass


class DeviceCapabilityError(DeviceError):
    pass


@dataclass(frozen=True)
class DeviceInfo:

    device_id: str

    user_id: str

    device_type: str

    name: Optional[str] = None

    manufacturer: Optional[str] = None

    model: Optional[str] = None

    serial_number: Optional[str] = None

    firmware_version: Optional[str] = None

    hardware_version: Optional[str] = None

    rated_power_w: Optional[int] = None

    nominal_voltage: Optional[float] = None

    profile_id: Optional[str] = None

    profile_version: Optional[str] = None

    protocol_id: Optional[str] = None

    enabled: bool = True

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class DeviceConnection:

    connection_id: str

    device_id: str

    user_id: str

    connection_mode: str

    provider_id: Optional[str] = None

    cloud_account_id: Optional[str] = None

    transport_id: Optional[str] = None

    gateway_id: Optional[str] = None

    gateway_adapter_id: Optional[str] = None

    external_device_id: Optional[str] = None

    device_address: Optional[str] = None

    device_code: Optional[str] = None

    credential_reference: Optional[str] = None

    parameters: Dict[str, Any] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class DeviceMeasurement:

    device_id: str

    user_id: str

    values: Dict[str, Any]

    measured_at: datetime = field(
        default_factory=lambda:
        datetime.now(timezone.utc)
    )

    response_ms: Optional[int] = None

    profile_id: Optional[str] = None

    protocol_id: Optional[str] = None

    warnings: List[str] = field(
        default_factory=list
    )


@dataclass(frozen=True)
class DeviceStatus:

    device_id: str

    online: Optional[bool] = None

    connected: bool = False

    verified: bool = False

    last_success: Optional[datetime] = None

    last_attempt: Optional[datetime] = None

    consecutive_errors: int = 0

    error_code: Optional[str] = None


@dataclass(frozen=True)
class DeviceVerification:

    device_id: str

    compatible: bool = False

    profile_id: Optional[str] = None

    protocol_id: Optional[str] = None

    checks: Dict[str, Any] = field(
        default_factory=dict
    )

    errors: List[str] = field(
        default_factory=list
    )

    warnings: List[str] = field(
        default_factory=list
    )


class Device(ABC):

    device_adapter_id = ""

    device_adapter_name = ""

    device_adapter_version = "1.0.0"

    @abstractmethod
    async def connect(self) -> None:
        pass

    @abstractmethod
    async def disconnect(self) -> None:
        pass

    @abstractmethod
    async def get_device_info(
        self
    ) -> DeviceInfo:
        pass

    @abstractmethod
    async def get_status(
        self
    ) -> DeviceStatus:
        pass

    @abstractmethod
    async def verify(
        self
    ) -> DeviceVerification:
        pass

    @abstractmethod
    async def read(
        self
    ) -> DeviceMeasurement:
        pass

    async def execute_control(
        self,
        operation: str,
        parameters: Dict[str, Any]
    ):

        raise DeviceCapabilityError(
            "Device control disabled"
        )

    @staticmethod
    def validate_identifier(
        value,
        field_name
    ):

        if (
            not isinstance(value, str)
            or not value.strip()
        ):

            raise DeviceError(
                f"Invalid identifier: {field_name}"
            )

    def validate_device(
        self,
        device: DeviceInfo
    ):

        if not isinstance(
            device,
            DeviceInfo
        ):

            raise DeviceError(
                "Invalid device information"
            )

        self.validate_identifier(
            device.device_id,
            "device_id"
        )

        self.validate_identifier(
            device.user_id,
            "user_id"
        )

        self.validate_identifier(
            device.device_type,
            "device_type"
        )

        if type(device.enabled) is not bool:

            raise DeviceError(
                "Invalid device enabled status"
            )

    def validate_ownership(
        self,
        device: DeviceInfo,
        user_id: str
    ):

        self.validate_device(device)

        self.validate_identifier(
            user_id,
            "user_id"
        )

        if device.user_id != user_id:

            raise DeviceOwnershipError(
                "Device ownership mismatch"
            )

    def validate_connection(
        self,
        device: DeviceInfo,
        connection: DeviceConnection
    ):

        self.validate_device(device)

        if not isinstance(
            connection,
            DeviceConnection
        ):

            raise DeviceConnectionError(
                "Invalid device connection"
            )

        self.validate_identifier(
            connection.connection_id,
            "connection_id"
        )

        self.validate_identifier(
            connection.connection_mode,
            "connection_mode"
        )

        if connection.device_id != device.device_id:

            raise DeviceConnectionError(
                "Connection device mismatch"
            )

        if connection.user_id != device.user_id:

            raise DeviceOwnershipError(
                "Connection ownership mismatch"
            )

        if connection.connection_mode == "cloud":

            self.validate_identifier(
                connection.provider_id,
                "provider_id"
            )

            self.validate_identifier(
                connection.cloud_account_id,
                "cloud_account_id"
            )

        if connection.connection_mode == "direct":

            self.validate_identifier(
                connection.transport_id,
                "transport_id"
            )

        if connection.gateway_id is not None:

            self.validate_identifier(
                connection.gateway_id,
                "gateway_id"
            )

            self.validate_identifier(
                connection.gateway_adapter_id,
                "gateway_adapter_id"
            )

        if (
            connection.gateway_id is None
            and connection.gateway_adapter_id is not None
        ):

            raise DeviceConnectionError(
                "Gateway ID missing"
            )

    def validate_measurement(
        self,
        device: DeviceInfo,
        measurement: DeviceMeasurement
    ):

        self.validate_device(device)

        if not isinstance(
            measurement,
            DeviceMeasurement
        ):

            raise DeviceResponseError(
                "Invalid device measurement"
            )

        if measurement.device_id != device.device_id:

            raise DeviceResponseError(
                "Measurement device mismatch"
            )

        if measurement.user_id != device.user_id:

            raise DeviceOwnershipError(
                "Measurement ownership mismatch"
            )

        if (
            not isinstance(
                measurement.values,
                dict
            )
            or not measurement.values
        ):

            raise DeviceResponseError(
                "Empty measurement values"
            )

        if (
            not isinstance(
                measurement.measured_at,
                datetime
            )
            or measurement.measured_at.tzinfo is None
            or measurement.measured_at.utcoffset() is None
        ):

            raise DeviceResponseError(
                "Invalid measurement timestamp"
            )

    def get_capabilities(self):

        return {

            "live_monitoring": False,

            "historical_data": False,

            "energy_statistics": False,

            "device_verification": False,

            "device_control": False,

            "automatic_control": False,

            "automatic_discovery": False,

            "cloud_connection": None,

            "direct_connection": None,

            "gateway_connection": None,

            "solar_monitoring": None,

            "grid_monitoring": None,

            "battery_monitoring": None,

            "load_monitoring": None,

            "temperature_monitoring": None,

            "fault_monitoring": None,

            "energy_counters": None
        }

    def get_adapter_info(self):

        return {

            "device_adapter_id":
                self.device_adapter_id,

            "device_adapter_name":
                self.device_adapter_name,

            "device_adapter_version":
                self.device_adapter_version,

            "capabilities":
                self.get_capabilities()
        }
