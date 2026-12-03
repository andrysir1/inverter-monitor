from abc import ABC, abstractmethod

from dataclasses import dataclass, field

from datetime import datetime, timezone

from typing import Optional


# ==========================================
# DISCOVERY EXCEPTIONS
# ==========================================


class DiscoveryError(RuntimeError):
    pass


class DiscoveryValidationError(DiscoveryError):
    pass


class DiscoveryOwnershipError(DiscoveryError):
    pass


class DiscoveryAuthenticationError(DiscoveryError):
    pass


class DiscoveryConnectionError(DiscoveryError):
    pass


class DiscoveryResponseError(DiscoveryError):
    pass


class DiscoveryCapabilityError(DiscoveryError):
    pass


class DiscoveryVerificationError(DiscoveryError):
    pass


# ==========================================
# DISCOVERY REQUEST
# ==========================================


@dataclass(frozen=True)
class DiscoveryRequest:

    request_id: str

    user_id: str

    connection_mode: str

    provider_id: Optional[str] = None

    cloud_account_id: Optional[str] = None

    transport_id: Optional[str] = None

    gateway_id: Optional[str] = None

    device_type: Optional[str] = None

    manufacturer: Optional[str] = None

    model: Optional[str] = None

    parameters: dict = field(
        default_factory=dict,
        repr=False
    )

    created_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )


# ==========================================
# DISCOVERED GATEWAY
# ==========================================


@dataclass(frozen=True)
class DiscoveredGateway:

    external_gateway_id: str

    user_id: str

    request_id: str

    gateway_type: Optional[str] = None

    provider_id: Optional[str] = None

    cloud_account_id: Optional[str] = None

    manufacturer: Optional[str] = None

    model: Optional[str] = None

    serial_number: Optional[str] = None

    firmware_version: Optional[str] = None

    hardware_version: Optional[str] = None

    transport_id: Optional[str] = None

    connection_type: Optional[str] = None

    device_connection_type: Optional[str] = None

    integrated: Optional[bool] = None

    online: Optional[bool] = None

    supported_protocols: tuple = field(
        default_factory=tuple
    )

    connection_parameters: dict = field(
        default_factory=dict,
        repr=False
    )

    metadata: dict = field(
        default_factory=dict,
        repr=False
    )


# ==========================================
# DISCOVERED DEVICE
# ==========================================


@dataclass(frozen=True)
class DiscoveredDevice:

    external_device_id: str

    user_id: str

    request_id: str

    connection_mode: str

    provider_id: Optional[str] = None

    cloud_account_id: Optional[str] = None

    external_gateway_id: Optional[str] = None

    transport_id: Optional[str] = None

    device_type: Optional[str] = None

    name: Optional[str] = None

    manufacturer: Optional[str] = None

    model: Optional[str] = None

    serial_number: Optional[str] = None

    firmware_version: Optional[str] = None

    hardware_version: Optional[str] = None

    device_code: Optional[str] = None

    device_address: Optional[str] = None

    protocol_hint: Optional[str] = None

    rated_power_w: Optional[float] = None

    nominal_voltage: Optional[float] = None

    online: Optional[bool] = None

    connection_parameters: dict = field(
        default_factory=dict,
        repr=False
    )

    metadata: dict = field(
        default_factory=dict,
        repr=False
    )

    discovered_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )


# ==========================================
# DEVICE PROFILE CANDIDATE
# ==========================================


@dataclass(frozen=True)
class DiscoveryCandidate:

    external_device_id: str

    profile_id: str

    protocol_id: str

    profile_version: Optional[str] = None

    manufacturer: Optional[str] = None

    model: Optional[str] = None

    score: float = 0.0

    verification_required: bool = True

    reasons: tuple = field(
        default_factory=tuple
    )

    warnings: tuple = field(
        default_factory=tuple
    )


# ==========================================
# DEVICE VERIFICATION RESULT
# ==========================================


@dataclass(frozen=True)
class DiscoveryVerification:

    external_device_id: str

    user_id: str

    request_id: str

    profile_id: str

    protocol_id: str

    compatible: bool = False

    verified: bool = False

    read_only: bool = True

    samples_checked: int = 0

    confidence: Optional[float] = None

    checks: dict = field(
        default_factory=dict
    )

    errors: tuple = field(
        default_factory=tuple
    )

    warnings: tuple = field(
        default_factory=tuple
    )

    verified_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )


# ==========================================
# DISCOVERY RESULT
# ==========================================


@dataclass(frozen=True)
class DiscoveryResult:

    request_id: str

    user_id: str

    adapter_id: str

    successful: bool = False

    complete: bool = False

    gateways: tuple = field(
        default_factory=tuple
    )

    devices: tuple = field(
        default_factory=tuple
    )

    errors: tuple = field(
        default_factory=tuple
    )

    warnings: tuple = field(
        default_factory=tuple
    )

    started_at: Optional[datetime] = None

    completed_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )


# ==========================================
# UNIVERSAL DISCOVERY VALIDATION
# ==========================================


class DiscoveryValidation:

    MAX_IDENTIFIER_LENGTH = 255

    CONNECTION_MODES = (
        "cloud",
        "local",
        "direct",
        "gateway"
    )

    @classmethod
    def validate_identifier(
        cls,
        value,
        field_name
    ):

        if not isinstance(value, str):

            raise DiscoveryValidationError(
                f"Invalid {field_name}"
            )

        if (
            not value
            or value != value.strip()
            or len(value)
                > cls.MAX_IDENTIFIER_LENGTH
            or any(
                ord(character) < 32
                or ord(character) == 127
                for character in value
            )
        ):

            raise DiscoveryValidationError(
                f"Invalid {field_name}"
            )

        return value

    @classmethod
    def validate_optional_identifier(
        cls,
        value,
        field_name
    ):

        if value is not None:

            cls.validate_identifier(
                value,
                field_name
            )

        return value

    @staticmethod
    def validate_datetime(value):

        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):

            raise DiscoveryValidationError(
                "Timezone-aware datetime required"
            )

        return value

    @classmethod
    def validate_request(cls, request):

        if not isinstance(
            request,
            DiscoveryRequest
        ):

            raise DiscoveryValidationError(
                "Invalid discovery request"
            )

        cls.validate_identifier(
            request.request_id,
            "request_id"
        )

        cls.validate_identifier(
            request.user_id,
            "user_id"
        )

        if (
            request.connection_mode
            not in cls.CONNECTION_MODES
        ):

            raise DiscoveryValidationError(
                "Unsupported connection mode"
            )

        for field_name in (
            "provider_id",
            "cloud_account_id",
            "transport_id",
            "gateway_id",
            "device_type",
            "manufacturer",
            "model"
        ):

            cls.validate_optional_identifier(
                getattr(request, field_name),
                field_name
            )

        if request.connection_mode == "cloud":

            if (
                not request.provider_id
                or not request.cloud_account_id
            ):

                raise DiscoveryValidationError(
                    "Cloud account required"
                )

        if request.connection_mode == "direct":

            if not request.transport_id:

                raise DiscoveryValidationError(
                    "Transport required"
                )

        if request.connection_mode == "gateway":

            if not request.gateway_id:

                raise DiscoveryValidationError(
                    "Gateway required"
                )

        if not isinstance(
            request.parameters,
            dict
        ):

            raise DiscoveryValidationError(
                "Invalid discovery parameters"
            )

        cls.validate_datetime(
            request.created_at
        )

        return request

    @classmethod
    def validate_ownership(
        cls,
        request,
        user_id
    ):

        cls.validate_request(request)

        cls.validate_identifier(
            user_id,
            "user_id"
        )

        if request.user_id != user_id:

            raise DiscoveryOwnershipError(
                "Discovery ownership mismatch"
            )

        return request

    @classmethod
    def validate_gateway(
        cls,
        request,
        gateway
    ):

        cls.validate_request(request)

        if not isinstance(
            gateway,
            DiscoveredGateway
        ):

            raise DiscoveryValidationError(
                "Invalid discovered gateway"
            )

        cls.validate_identifier(
            gateway.external_gateway_id,
            "external_gateway_id"
        )

        if (
            gateway.user_id != request.user_id
            or gateway.request_id
                != request.request_id
        ):

            raise DiscoveryOwnershipError(
                "Gateway ownership mismatch"
            )

        if request.connection_mode == "cloud":

            if (
                gateway.provider_id
                    != request.provider_id
                or gateway.cloud_account_id
                    != request.cloud_account_id
            ):

                raise DiscoveryOwnershipError(
                    "Gateway cloud account mismatch"
                )

        if (
            gateway.online is not None
            and type(gateway.online) is not bool
        ):

            raise DiscoveryValidationError(
                "Invalid gateway online status"
            )

        if (
            gateway.integrated is not None
            and type(gateway.integrated) is not bool
        ):

            raise DiscoveryValidationError(
                "Invalid integrated gateway status"
            )

        if not isinstance(
            gateway.supported_protocols,
            tuple
        ):

            raise DiscoveryValidationError(
                "Invalid supported protocols"
            )

        for protocol_id in gateway.supported_protocols:

            cls.validate_identifier(
                protocol_id,
                "protocol_id"
            )

        if (
            not isinstance(
                gateway.connection_parameters,
                dict
            )
            or not isinstance(
                gateway.metadata,
                dict
            )
        ):

            raise DiscoveryValidationError(
                "Invalid gateway data"
            )

        return gateway

    @classmethod
    def validate_device(
        cls,
        request,
        device
    ):

        cls.validate_request(request)

        if not isinstance(
            device,
            DiscoveredDevice
        ):

            raise DiscoveryValidationError(
                "Invalid discovered device"
            )

        cls.validate_identifier(
            device.external_device_id,
            "external_device_id"
        )

        if (
            device.user_id != request.user_id
            or device.request_id
                != request.request_id
        ):

            raise DiscoveryOwnershipError(
                "Device ownership mismatch"
            )

        if (
            device.connection_mode
            != request.connection_mode
        ):

            raise DiscoveryValidationError(
                "Device connection mode mismatch"
            )

        if request.connection_mode == "cloud":

            if (
                device.provider_id
                    != request.provider_id
                or device.cloud_account_id
                    != request.cloud_account_id
            ):

                raise DiscoveryOwnershipError(
                    "Device cloud account mismatch"
                )

        if (
            device.online is not None
            and type(device.online) is not bool
        ):

            raise DiscoveryValidationError(
                "Invalid device online status"
            )

        for field_name in (
            "external_gateway_id",
            "transport_id",
            "device_type",
            "manufacturer",
            "model",
            "serial_number",
            "device_code",
            "device_address",
            "protocol_hint"
        ):

            cls.validate_optional_identifier(
                getattr(device, field_name),
                field_name
            )

        if (
            not isinstance(
                device.connection_parameters,
                dict
            )
            or not isinstance(
                device.metadata,
                dict
            )
        ):

            raise DiscoveryValidationError(
                "Invalid device data"
            )

        cls.validate_datetime(
            device.discovered_at
        )

        return device

    @classmethod
    def validate_candidate(
        cls,
        device,
        candidate
    ):

        import math

        if not isinstance(
            candidate,
            DiscoveryCandidate
        ):

            raise DiscoveryValidationError(
                "Invalid profile candidate"
            )

        if (
            candidate.external_device_id
            != device.external_device_id
        ):

            raise DiscoveryValidationError(
                "Candidate device mismatch"
            )

        cls.validate_identifier(
            candidate.profile_id,
            "profile_id"
        )

        cls.validate_identifier(
            candidate.protocol_id,
            "protocol_id"
        )

        if (
            type(candidate.score)
                not in (int, float)
            or not math.isfinite(candidate.score)
            or candidate.score < 0
        ):

            raise DiscoveryValidationError(
                "Invalid candidate score"
            )

        if candidate.verification_required is not True:

            raise DiscoveryVerificationError(
                "Profile verification required"
            )

        return candidate

    @classmethod
    def validate_verification(
        cls,
        request,
        device,
        candidate,
        verification
    ):

        import math

        cls.validate_device(
            request,
            device
        )

        cls.validate_candidate(
            device,
            candidate
        )

        if not isinstance(
            verification,
            DiscoveryVerification
        ):

            raise DiscoveryVerificationError(
                "Invalid verification result"
            )

        if (
            verification.user_id
                != request.user_id
            or verification.request_id
                != request.request_id
            or verification.external_device_id
                != device.external_device_id
        ):

            raise DiscoveryOwnershipError(
                "Verification ownership mismatch"
            )

        if (
            verification.profile_id
                != candidate.profile_id
            or verification.protocol_id
                != candidate.protocol_id
        ):

            raise DiscoveryVerificationError(
                "Verification profile mismatch"
            )

        if verification.read_only is not True:

            raise DiscoveryVerificationError(
                "Write commands are prohibited"
            )

        if (
            type(verification.samples_checked)
                is not int
            or verification.samples_checked < 0
        ):

            raise DiscoveryVerificationError(
                "Invalid verification sample count"
            )

        if (
            type(verification.verified) is not bool
            or type(verification.compatible) is not bool
        ):

            raise DiscoveryVerificationError(
                "Invalid verification status"
            )

        if verification.verified:

            if (
                not verification.compatible
                or verification.samples_checked < 1
                or verification.errors
            ):

                raise DiscoveryVerificationError(
                    "Inconsistent verification result"
                )

        confidence = verification.confidence

        if confidence is not None:

            if (
                type(confidence)
                    not in (int, float)
                or not math.isfinite(confidence)
                or not 0 <= confidence <= 1
            ):

                raise DiscoveryVerificationError(
                    "Invalid verification confidence"
                )

        cls.validate_datetime(
            verification.verified_at
        )

        return verification

    @classmethod
    def validate_result(
        cls,
        request,
        result,
        adapter_id=None
    ):

        cls.validate_request(request)

        if not isinstance(
            result,
            DiscoveryResult
        ):

            raise DiscoveryResponseError(
                "Invalid discovery result"
            )

        if (
            result.user_id != request.user_id
            or result.request_id
                != request.request_id
        ):

            raise DiscoveryOwnershipError(
                "Discovery result ownership mismatch"
            )

        cls.validate_identifier(
            result.adapter_id,
            "adapter_id"
        )

        if (
            adapter_id is not None
            and result.adapter_id != adapter_id
        ):

            raise DiscoveryResponseError(
                "Discovery adapter mismatch"
            )

        if (
            type(result.successful) is not bool
            or type(result.complete) is not bool
        ):

            raise DiscoveryResponseError(
                "Invalid discovery status"
            )

        if result.successful and result.errors:

            raise DiscoveryResponseError(
                "Inconsistent discovery status"
            )

        if (
            not isinstance(result.gateways, tuple)
            or not isinstance(result.devices, tuple)
        ):

            raise DiscoveryResponseError(
                "Invalid discovery collections"
            )

        gateway_ids = set()

        for gateway in result.gateways:

            cls.validate_gateway(
                request,
                gateway
            )

            gateway_id = (
                gateway.external_gateway_id
            )

            if gateway_id in gateway_ids:

                raise DiscoveryResponseError(
                    "Duplicate discovered gateway"
                )

            gateway_ids.add(gateway_id)

        device_ids = set()

        for device in result.devices:

            cls.validate_device(
                request,
                device
            )

            device_key = (
                device.external_gateway_id,
                device.external_device_id,
                device.device_address
            )

            if device_key in device_ids:

                raise DiscoveryResponseError(
                    "Duplicate discovered device"
                )

            device_ids.add(device_key)

            if (
                result.complete
                and device.external_gateway_id
                    is not None
                and device.external_gateway_id
                    not in gateway_ids
            ):

                raise DiscoveryResponseError(
                    "Discovered gateway missing"
                )

        cls.validate_datetime(
            result.completed_at
        )

        if result.started_at is not None:

            cls.validate_datetime(
                result.started_at
            )

            if result.completed_at < result.started_at:

                raise DiscoveryResponseError(
                    "Invalid discovery timestamps"
                )

        return result


# ==========================================
# UNIVERSAL DISCOVERY ADAPTER
# ==========================================


class DiscoveryAdapter(ABC):

    adapter_id = None

    adapter_name = None

    adapter_version = "1.0.0"

    @abstractmethod
    def supports(self, request):

        raise NotImplementedError

    @abstractmethod
    async def discover(self, request):

        raise NotImplementedError

    async def close(self):

        return None

    def validate_request(self, request):

        return DiscoveryValidation.validate_request(
            request
        )

    def validate_result(
        self,
        request,
        result
    ):

        return DiscoveryValidation.validate_result(
            request,
            result,
            adapter_id=self.adapter_id
        )

    def get_capabilities(self):

        return {
            "automatic_discovery": False,
            "cloud_discovery": False,
            "local_discovery": False,
            "direct_discovery": False,
            "gateway_discovery": False,
            "gateway_identification": False,
            "device_identification": False,
            "multiple_devices": False,
            "protocol_detection": False,
            "profile_matching": False,
            "read_only_verification": False,
            "manual_fallback": False,
            "write_commands": False
        }

    def get_info(self):

        return {
            "adapter_id": self.adapter_id,
            "name": self.adapter_name,
            "version": self.adapter_version,
            "capabilities":
                self.get_capabilities()
        }
