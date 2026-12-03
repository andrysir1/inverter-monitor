from abc import ABC, abstractmethod

from dataclasses import dataclass, field

from datetime import datetime, timezone

from typing import Optional, Dict, List, Any


# ==========================================
# EXCEPTIONS
# ==========================================


class CloudAccountError(RuntimeError):
    pass


class CloudAccountOwnershipError(CloudAccountError):
    pass


class CloudAccountAuthenticationError(CloudAccountError):
    pass


class CloudAccountConnectionError(CloudAccountError):
    pass


class CloudAccountStorageError(CloudAccountError):
    pass


class CloudAccountValidationError(CloudAccountError):
    pass


class CloudAccountCredentialError(CloudAccountError):
    pass


class CloudAccountCapabilityError(CloudAccountError):
    pass


# ==========================================
# ACCOUNT INFORMATION
# ==========================================


@dataclass(frozen=True)
class CloudAccountInfo:

    account_id: str

    user_id: str

    provider_id: str

    name: str

    username: Optional[str] = None

    external_account_id: Optional[str] = None

    enabled: bool = True

    created_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )

    updated_at: Optional[datetime] = None

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


# ==========================================
# CREDENTIAL REFERENCE
# ==========================================


@dataclass(frozen=True)
class CloudAccountCredentialReference:

    credential_id: str

    account_id: str

    user_id: str

    credential_type: str

    version: int = 1

    created_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )

    updated_at: Optional[datetime] = None

    expires_at: Optional[datetime] = None


# ==========================================
# ACCOUNT STATUS
# ==========================================


@dataclass(frozen=True)
class CloudAccountStatus:

    account_id: str

    user_id: str

    connected: bool = False

    authenticated: bool = False

    available: Optional[bool] = None

    credentials_valid: Optional[bool] = None

    last_attempt: Optional[datetime] = None

    last_success: Optional[datetime] = None

    authorization_expires_at: Optional[datetime] = None

    consecutive_errors: int = 0

    error_code: Optional[str] = None


# ==========================================
# CONNECTION VERIFICATION
# ==========================================


@dataclass(frozen=True)
class CloudAccountVerification:

    account_id: str

    user_id: str

    successful: bool = False

    authenticated: bool = False

    verified_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )

    checks: Dict[str, Any] = field(
        default_factory=dict
    )

    errors: List[str] = field(
        default_factory=list
    )

    warnings: List[str] = field(
        default_factory=list
    )


# ==========================================
# DISCOVERED DEVICE REFERENCE
# ==========================================


@dataclass(frozen=True)
class CloudAccountDeviceReference:

    account_id: str

    user_id: str

    provider_id: str

    external_device_id: str

    device_type: Optional[str] = None

    manufacturer: Optional[str] = None

    model: Optional[str] = None

    name: Optional[str] = None

    gateway_id: Optional[str] = None

    device_code: Optional[str] = None

    device_address: Optional[str] = None

    online: Optional[bool] = None

    discovered_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )


# ==========================================
# BASE ACCOUNT INTERFACE
# ==========================================


class CloudAccount(ABC):

    account_adapter_id = ""

    account_adapter_name = ""

    account_adapter_version = "1.0.0"

    # --------------------------------------
    # CONNECTION
    # --------------------------------------

    @abstractmethod
    async def connect(self) -> None:

        raise NotImplementedError

    @abstractmethod
    async def disconnect(self) -> None:

        raise NotImplementedError

    # --------------------------------------
    # ACCOUNT INFORMATION
    # --------------------------------------

    @abstractmethod
    async def get_account_info(
        self
    ) -> CloudAccountInfo:

        raise NotImplementedError

    @abstractmethod
    async def get_status(
        self
    ) -> CloudAccountStatus:

        raise NotImplementedError

    # --------------------------------------
    # VERIFICATION
    # --------------------------------------

    @abstractmethod
    async def verify(
        self
    ) -> CloudAccountVerification:

        raise NotImplementedError

    # --------------------------------------
    # DEVICE DISCOVERY
    # --------------------------------------

    async def discover_devices(
        self
    ) -> List[CloudAccountDeviceReference]:

        raise CloudAccountCapabilityError(
            "Device discovery unavailable"
        )

    # --------------------------------------
    # AUTHORIZATION REFRESH
    # --------------------------------------

    async def refresh_authorization(
        self
    ) -> CloudAccountStatus:

        raise CloudAccountCapabilityError(
            "Authorization refresh unavailable"
        )

    # ======================================
    # VALIDATION
    # ======================================

    @staticmethod
    def validate_identifier(value, field_name):

        if (
            not isinstance(value, str)
            or not value.strip()
        ):

            raise CloudAccountValidationError(
                f"Invalid {field_name}"
            )

    @staticmethod
    def validate_datetime(value, field_name):

        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):

            raise CloudAccountValidationError(
                f"Invalid {field_name}"
            )

    def validate_account(self, account):

        if not isinstance(
            account,
            CloudAccountInfo
        ):

            raise CloudAccountValidationError(
                "Invalid account information"
            )

        self.validate_identifier(
            account.account_id,
            "account ID"
        )

        self.validate_identifier(
            account.user_id,
            "user ID"
        )

        self.validate_identifier(
            account.provider_id,
            "provider ID"
        )

        self.validate_identifier(
            account.name,
            "account name"
        )

        if len(account.name) > 120:

            raise CloudAccountValidationError(
                "Account name too long"
            )

        if type(account.enabled) is not bool:

            raise CloudAccountValidationError(
                "Invalid account status"
            )

        if not isinstance(account.metadata, dict):

            raise CloudAccountValidationError(
                "Invalid account metadata"
            )

        self.validate_datetime(
            account.created_at,
            "creation time"
        )

        if account.updated_at is not None:

            self.validate_datetime(
                account.updated_at,
                "update time"
            )

    # --------------------------------------
    # OWNERSHIP
    # --------------------------------------

    def validate_ownership(
        self,
        account,
        user_id
    ):

        self.validate_account(account)

        self.validate_identifier(
            user_id,
            "user ID"
        )

        if account.user_id != user_id:

            raise CloudAccountOwnershipError(
                "Cloud account ownership mismatch"
            )

    # --------------------------------------
    # CREDENTIAL REFERENCE
    # --------------------------------------

    def validate_credential_reference(
        self,
        account,
        reference
    ):

        self.validate_account(account)

        if not isinstance(
            reference,
            CloudAccountCredentialReference
        ):

            raise CloudAccountCredentialError(
                "Invalid credential reference"
            )

        if reference.user_id != account.user_id:

            raise CloudAccountOwnershipError(
                "Credential ownership mismatch"
            )

        if reference.account_id != account.account_id:

            raise CloudAccountOwnershipError(
                "Credential account mismatch"
            )

        self.validate_identifier(
            reference.credential_id,
            "credential ID"
        )

        self.validate_identifier(
            reference.credential_type,
            "credential type"
        )

        if (
            type(reference.version) is not int
            or reference.version < 1
        ):

            raise CloudAccountCredentialError(
                "Invalid credential version"
            )

        self.validate_datetime(
            reference.created_at,
            "credential creation time"
        )

        if reference.updated_at is not None:

            self.validate_datetime(
                reference.updated_at,
                "credential update time"
            )

        if reference.expires_at is not None:

            self.validate_datetime(
                reference.expires_at,
                "credential expiration time"
            )

    # --------------------------------------
    # ACCOUNT STATUS
    # --------------------------------------

    def validate_status(
        self,
        account,
        status
    ):

        self.validate_account(account)

        if not isinstance(
            status,
            CloudAccountStatus
        ):

            raise CloudAccountValidationError(
                "Invalid account status"
            )

        if (
            status.user_id != account.user_id
            or status.account_id != account.account_id
        ):

            raise CloudAccountOwnershipError(
                "Account status ownership mismatch"
            )

        for value in (
            status.connected,
            status.authenticated
        ):

            if type(value) is not bool:

                raise CloudAccountValidationError(
                    "Invalid connection status"
                )

        for value in (
            status.available,
            status.credentials_valid
        ):

            if (
                value is not None
                and type(value) is not bool
            ):

                raise CloudAccountValidationError(
                    "Invalid availability status"
                )

        if (
            type(status.consecutive_errors) is not int
            or status.consecutive_errors < 0
        ):

            raise CloudAccountValidationError(
                "Invalid error counter"
            )

        for value in (
            status.last_attempt,
            status.last_success,
            status.authorization_expires_at
        ):

            if value is not None:

                self.validate_datetime(
                    value,
                    "status timestamp"
                )

    # --------------------------------------
    # VERIFICATION RESULT
    # --------------------------------------

    def validate_verification(
        self,
        account,
        result
    ):

        self.validate_account(account)

        if not isinstance(
            result,
            CloudAccountVerification
        ):

            raise CloudAccountValidationError(
                "Invalid verification result"
            )

        if (
            result.user_id != account.user_id
            or result.account_id != account.account_id
        ):

            raise CloudAccountOwnershipError(
                "Verification ownership mismatch"
            )

        if (
            type(result.successful) is not bool
            or type(result.authenticated) is not bool
        ):

            raise CloudAccountValidationError(
                "Invalid verification status"
            )

        if result.successful and not result.authenticated:

            raise CloudAccountValidationError(
                "Authentication not confirmed"
            )

        self.validate_datetime(
            result.verified_at,
            "verification time"
        )

        if not isinstance(result.checks, dict):

            raise CloudAccountValidationError(
                "Invalid verification checks"
            )

        for items in (
            result.errors,
            result.warnings
        ):

            if (
                not isinstance(items, list)
                or not all(
                    isinstance(item, str)
                    for item in items
                )
            ):

                raise CloudAccountValidationError(
                    "Invalid verification messages"
                )

    # --------------------------------------
    # DISCOVERED DEVICE
    # --------------------------------------

    def validate_device_reference(
        self,
        account,
        device
    ):

        self.validate_account(account)

        if not isinstance(
            device,
            CloudAccountDeviceReference
        ):

            raise CloudAccountValidationError(
                "Invalid discovered device"
            )

        if device.user_id != account.user_id:

            raise CloudAccountOwnershipError(
                "Device owner mismatch"
            )

        if device.account_id != account.account_id:

            raise CloudAccountOwnershipError(
                "Device account mismatch"
            )

        if device.provider_id != account.provider_id:

            raise CloudAccountValidationError(
                "Device provider mismatch"
            )

        self.validate_identifier(
            device.external_device_id,
            "external device ID"
        )

        if (
            device.online is not None
            and type(device.online) is not bool
        ):

            raise CloudAccountValidationError(
                "Invalid device availability"
            )

        self.validate_datetime(
            device.discovered_at,
            "discovery time"
        )

    # ======================================
    # CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {

            "authentication": True,

            "connection_test": True,

            "account_verification": True,

            "authorization_refresh": False,

            "automatic_reconnect": False,

            "device_discovery": False,

            "gateway_discovery": False,

            "multiple_devices": None,

            "multiple_gateways": None,

            "live_monitoring": False,

            "historical_data": False,

            "device_control": False,

            "password_authentication": None,

            "token_authentication": None,

            "api_key_authentication": None,

            "oauth_authentication": None,

            "multi_factor_authentication": None

        }

    def get_adapter_info(self):

        return {

            "account_adapter_id":
                self.account_adapter_id,

            "account_adapter_name":
                self.account_adapter_name,

            "account_adapter_version":
                self.account_adapter_version,

            "capabilities":
                self.get_capabilities()

        }
