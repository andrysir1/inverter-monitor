import hashlib
import json

from datetime import datetime, timezone

from asyncpg import UniqueViolationError

from app.discovery.base import (
    DiscoveryValidation,
    DiscoveryValidationError,
    DiscoveryOwnershipError,
    DiscoveryVerificationError,
    DiscoveryCapabilityError
)

from app.devices.base import (
    DeviceInfo,
    DeviceConnection
)

from app.devices.storage import device_storage

from app.cloud_accounts.storage import (
    cloud_account_storage
)


class DiscoveryRegistration:

    version = "1.0.0"

    MAX_VERIFICATION_AGE = 900

    MIN_VERIFICATION_SAMPLES = 3

    def validate_registration(
        self,
        user_id,
        request,
        result,
        device,
        candidate,
        verification,
        confirmed
    ):

        DiscoveryValidation.validate_ownership(
            request,
            user_id
        )

        DiscoveryValidation.validate_result(
            request,
            result
        )

        if not result.successful:

            raise DiscoveryValidationError(
                "Discovery unsuccessful"
            )

        if device not in result.devices:

            raise DiscoveryValidationError(
                "Device missing from discovery result"
            )

        DiscoveryValidation.validate_verification(
            request,
            device,
            candidate,
            verification
        )

        if confirmed is not True:

            raise DiscoveryValidationError(
                "User confirmation required"
            )

        if request.connection_mode != "cloud":

            raise DiscoveryCapabilityError(
                "Only cloud registration supported"
            )

        if (
            verification.verified is not True
            or verification.compatible is not True
            or verification.samples_checked
                < self.MIN_VERIFICATION_SAMPLES
        ):

            raise DiscoveryVerificationError(
                "Device verification incomplete"
            )

        age = (
            datetime.now(timezone.utc)
            - verification.verified_at
        ).total_seconds()

        if (
            age < 0
            or age > self.MAX_VERIFICATION_AGE
            or verification.verified_at
                < device.discovered_at
        ):

            raise DiscoveryVerificationError(
                "Device verification expired or invalid"
            )

        if not candidate.profile_version:

            raise DiscoveryVerificationError(
                "Profile version required"
            )

        if not device.device_address:

            raise DiscoveryValidationError(
                "Device address required"
            )

        if not device.external_gateway_id:

            raise DiscoveryValidationError(
                "Gateway identification required"
            )

        if not any(
            gateway.external_gateway_id
                == device.external_gateway_id
            for gateway in result.gateways
        ):

            raise DiscoveryValidationError(
                "Device gateway unavailable"
            )

    def build_device_id(
        self,
        user_id,
        device
    ):

        identity = [
            user_id,
            device.provider_id,
            device.external_gateway_id,
            device.external_device_id,
            device.device_address
        ]

        encoded = json.dumps(
            identity,
            ensure_ascii=False,
            separators=(",", ":")
        ).encode("utf-8")

        return (
            "dev_"
            + hashlib.sha256(encoded).hexdigest()
        )

    async def validate_cloud_account(
        self,
        user_id,
        request
    ):

        account = await cloud_account_storage.get_account(
            user_id,
            request.cloud_account_id
        )

        if (
            account.user_id != user_id
            or account.provider_id != request.provider_id
            or account.enabled is not True
        ):

            raise DiscoveryOwnershipError(
                "Cloud account unavailable"
            )

        return account

    def build_device(
        self,
        user_id,
        device,
        candidate,
        verification,
        name=None
    ):

        device_id = self.build_device_id(
            user_id,
            device
        )

        selected_name = (
            name
            or device.name
            or candidate.model
            or "Inverter"
        )

        if (
            not isinstance(selected_name, str)
            or not selected_name.strip()
            or len(selected_name.strip()) > 120
        ):

            raise DiscoveryValidationError(
                "Invalid device name"
            )

        return DeviceInfo(
            device_id=device_id,
            user_id=user_id,
            device_type=(
                device.device_type
                or "inverter"
            ),
            name=selected_name.strip(),
            manufacturer=(
                device.manufacturer
                or candidate.manufacturer
            ),
            model=(
                device.model
                or candidate.model
            ),
            serial_number=device.serial_number,
            firmware_version=device.firmware_version,
            hardware_version=device.hardware_version,
            rated_power_w=(
                int(device.rated_power_w)
                if device.rated_power_w is not None
                else None
            ),
            nominal_voltage=device.nominal_voltage,
            profile_id=candidate.profile_id,
            profile_version=candidate.profile_version,
            protocol_id=candidate.protocol_id,
            enabled=False,
            metadata={
                "registration_version": self.version,
                "discovery_verified": True,
                "verification_samples":
                    verification.samples_checked,
                "verified_at":
                    verification.verified_at.isoformat(),
                "read_only": True,
                "control_allowed": False,
                "model_reported_by_device":
                    device.model is not None
            }
        )

    def build_connection(
        self,
        user_id,
        device,
        device_info
    ):

        parameters = {}

        allowed_parameters = (
            "pn",
            "sn",
            "devcode",
            "devaddr",
            "device_address",
            "device_code",
            "plant_id"
        )

        for key in allowed_parameters:

            if key in device.connection_parameters:

                value = device.connection_parameters[key]

                if type(value) not in (str, int):

                    raise DiscoveryValidationError(
                        "Invalid connection parameter"
                    )

                parameters[key] = value

        return DeviceConnection(
            connection_id=(
                "conn_"
                + device_info.device_id[4:]
            ),
            device_id=device_info.device_id,
            user_id=user_id,
            connection_mode="cloud",
            provider_id=device.provider_id,
            cloud_account_id=device.cloud_account_id,
            transport_id=device.transport_id,
            gateway_id=device.external_gateway_id,
            gateway_adapter_id="cloud",
            external_device_id=device.external_device_id,
            device_address=device.device_address,
            device_code=device.device_code,
            credential_reference=None,
            parameters=parameters
        )

    async def register(
        self,
        user_id,
        request,
        result,
        device,
        candidate,
        verification,
        confirmed=False,
        name=None
    ):

        self.validate_registration(
            user_id,
            request,
            result,
            device,
            candidate,
            verification,
            confirmed
        )

        await self.validate_cloud_account(
            user_id,
            request
        )

        device_info = self.build_device(
            user_id,
            device,
            candidate,
            verification,
            name
        )

        connection = self.build_connection(
            user_id,
            device,
            device_info
        )

        try:

            saved = await device_storage.register_device(
                user_id=user_id,
                adapter_id="profiled",
                device=device_info,
                connection=connection
            )

        except UniqueViolationError:

            raise DiscoveryValidationError(
                "Device already registered"
            ) from None

        return saved

    def get_capabilities(self):

        return {
            "cloud_registration": True,
            "direct_registration": False,
            "ownership_validation": True,
            "profile_verification_required": True,
            "user_confirmation_required": True,
            "duplicate_protection": True,
            "automatic_activation": False,
            "control_allowed": False,
            "minimum_verification_samples":
                self.MIN_VERIFICATION_SAMPLES,
            "verification_valid_seconds":
                self.MAX_VERIFICATION_AGE
        }

    def get_info(self):

        return {
            "version": self.version,
            "capabilities": self.get_capabilities()
        }


discovery_registration = DiscoveryRegistration()

