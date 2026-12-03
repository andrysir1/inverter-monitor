from abc import ABC, abstractmethod

from dataclasses import dataclass, field

from datetime import datetime, timezone

from typing import Optional, List

import re


# ==========================================
# EXCEPTIONS
# ==========================================


class VaultError(RuntimeError):
    pass


class VaultValidationError(VaultError):
    pass


class VaultOwnershipError(VaultError):
    pass


class VaultAccessError(VaultError):
    pass


class VaultEncryptionError(VaultError):
    pass


class VaultDecryptionError(VaultError):
    pass


class VaultKeyError(VaultError):
    pass


class VaultStorageError(VaultError):
    pass


class VaultSecretNotFoundError(VaultError):
    pass


class VaultVersionError(VaultError):
    pass


class VaultExpiredError(VaultError):
    pass


# ==========================================
# SECRET REFERENCE
# ==========================================


@dataclass(frozen=True)
class SecretReference:

    secret_id: str

    user_id: str

    resource_type: str

    resource_id: str

    secret_type: str

    version: int = 1


# ==========================================
# SECRET INFORMATION
# ==========================================


@dataclass(frozen=True)
class SecretInfo:

    reference: SecretReference

    key_id: str

    encryption_algorithm: str

    created_at: datetime = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )

    updated_at: Optional[datetime] = None

    expires_at: Optional[datetime] = None

    enabled: bool = True


# ==========================================
# ENCRYPTED SECRET
# ==========================================


@dataclass(frozen=True)
class EncryptedSecret:

    reference: SecretReference

    key_id: str

    algorithm: str

    ciphertext: bytes = field(
        repr=False
    )

    nonce: bytes = field(
        repr=False
    )

    format_version: int = 1


# ==========================================
# ENCRYPTION KEY INFORMATION
# ==========================================


@dataclass(frozen=True)
class EncryptionKeyInfo:

    key_id: str

    algorithm: str

    active: bool = False


# ==========================================
# COMMON VALIDATION
# ==========================================


class VaultValidation:

    MAX_SECRET_BYTES = 65536

    MAX_IDENTIFIER_LENGTH = 255

    MAX_CIPHERTEXT_BYTES = 131072

    @classmethod
    def validate_identifier(
        cls,
        value,
        field_name
    ):

        if (
            not isinstance(value, str)
            or not value.strip()
            or value != value.strip()
            or len(value) > cls.MAX_IDENTIFIER_LENGTH
            or any(
                ord(char) < 32 or ord(char) == 127
                for char in value
            )
        ):

            raise VaultValidationError(
                f"Invalid {field_name}"
            )

    @classmethod
    def validate_type(
        cls,
        value,
        field_name
    ):

        cls.validate_identifier(
            value,
            field_name
        )

        if not re.fullmatch(
            r"[a-z][a-z0-9_.-]{0,63}",
            value
        ):

            raise VaultValidationError(
                f"Invalid {field_name}"
            )

    @staticmethod
    def validate_datetime(
        value,
        field_name
    ):

        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):

            raise VaultValidationError(
                f"Invalid {field_name}"
            )

    # --------------------------------------
    # SECRET REFERENCE
    # --------------------------------------

    @classmethod
    def validate_reference(cls, reference):

        if not isinstance(
            reference,
            SecretReference
        ):

            raise VaultValidationError(
                "Invalid secret reference"
            )

        cls.validate_identifier(
            reference.secret_id,
            "secret ID"
        )

        cls.validate_identifier(
            reference.user_id,
            "user ID"
        )

        cls.validate_type(
            reference.resource_type,
            "resource type"
        )

        cls.validate_identifier(
            reference.resource_id,
            "resource ID"
        )

        cls.validate_type(
            reference.secret_type,
            "secret type"
        )

        if (
            type(reference.version) is not int
            or reference.version < 1
            or reference.version > 2147483647
        ):

            raise VaultVersionError(
                "Invalid secret version"
            )

    # --------------------------------------
    # OWNERSHIP
    # --------------------------------------

    @classmethod
    def validate_ownership(
        cls,
        reference,
        user_id
    ):

        cls.validate_reference(reference)

        cls.validate_identifier(
            user_id,
            "user ID"
        )

        if reference.user_id != user_id:

            raise VaultOwnershipError(
                "Secret ownership mismatch"
            )

    # --------------------------------------
    # RESOURCE OWNERSHIP
    # --------------------------------------

    @classmethod
    def validate_resource(
        cls,
        reference,
        user_id,
        resource_type,
        resource_id
    ):

        cls.validate_ownership(
            reference,
            user_id
        )

        cls.validate_type(
            resource_type,
            "resource type"
        )

        cls.validate_identifier(
            resource_id,
            "resource ID"
        )

        if (
            reference.resource_type != resource_type
            or reference.resource_id != resource_id
        ):

            raise VaultOwnershipError(
                "Secret resource mismatch"
            )

    # --------------------------------------
    # SECRET PAYLOAD
    # --------------------------------------

    @classmethod
    def validate_plaintext(cls, plaintext):

        if (
            not isinstance(plaintext, bytes)
            or not plaintext
            or len(plaintext) > cls.MAX_SECRET_BYTES
        ):

            raise VaultValidationError(
                "Invalid secret payload"
            )

    # --------------------------------------
    # ENCRYPTED PAYLOAD
    # --------------------------------------

    @classmethod
    def validate_encrypted(cls, encrypted):

        if not isinstance(
            encrypted,
            EncryptedSecret
        ):

            raise VaultValidationError(
                "Invalid encrypted secret"
            )

        cls.validate_reference(
            encrypted.reference
        )

        cls.validate_identifier(
            encrypted.key_id,
            "encryption key ID"
        )

        cls.validate_identifier(
            encrypted.algorithm,
            "encryption algorithm"
        )

        if (
            not isinstance(
                encrypted.ciphertext,
                bytes
            )
            or not encrypted.ciphertext
            or len(encrypted.ciphertext)
                > cls.MAX_CIPHERTEXT_BYTES
        ):

            raise VaultValidationError(
                "Invalid encrypted payload"
            )

        if (
            not isinstance(
                encrypted.nonce,
                bytes
            )
            or not encrypted.nonce
            or len(encrypted.nonce) > 64
        ):

            raise VaultValidationError(
                "Invalid encryption nonce"
            )

        if (
            type(encrypted.format_version) is not int
            or encrypted.format_version < 1
        ):

            raise VaultValidationError(
                "Invalid encryption format"
            )

    # --------------------------------------
    # SECRET INFORMATION
    # --------------------------------------

    @classmethod
    def validate_secret_info(cls, info):

        if not isinstance(info, SecretInfo):

            raise VaultValidationError(
                "Invalid secret information"
            )

        cls.validate_reference(
            info.reference
        )

        cls.validate_identifier(
            info.key_id,
            "encryption key ID"
        )

        cls.validate_identifier(
            info.encryption_algorithm,
            "encryption algorithm"
        )

        if type(info.enabled) is not bool:

            raise VaultValidationError(
                "Invalid secret status"
            )

        cls.validate_datetime(
            info.created_at,
            "creation time"
        )

        if info.updated_at is not None:

            cls.validate_datetime(
                info.updated_at,
                "update time"
            )

            if info.updated_at < info.created_at:

                raise VaultValidationError(
                    "Invalid update time"
                )

        if info.expires_at is not None:

            cls.validate_datetime(
                info.expires_at,
                "expiration time"
            )

    # --------------------------------------
    # SECRET AVAILABILITY
    # --------------------------------------

    @classmethod
    def validate_availability(cls, info):

        cls.validate_secret_info(info)

        if not info.enabled:

            raise VaultAccessError(
                "Secret disabled"
            )

        if (
            info.expires_at is not None
            and info.expires_at
                <= datetime.now(timezone.utc)
        ):

            raise VaultExpiredError(
                "Secret expired"
            )

    # --------------------------------------
    # VERSION CONTROL
    # --------------------------------------

    @classmethod
    def validate_next_version(
        cls,
        current,
        replacement
    ):

        cls.validate_reference(current)

        cls.validate_reference(replacement)

        if (
            current.secret_id != replacement.secret_id
            or current.user_id != replacement.user_id
            or current.resource_type
                != replacement.resource_type
            or current.resource_id
                != replacement.resource_id
            or current.secret_type
                != replacement.secret_type
        ):

            raise VaultOwnershipError(
                "Secret identity mismatch"
            )

        if replacement.version != current.version + 1:

            raise VaultVersionError(
                "Invalid next secret version"
            )


# ==========================================
# ENCRYPTION INTERFACE
# ==========================================


class VaultEncryption(ABC):

    encryption_id = ""

    encryption_name = ""

    encryption_version = "1.0.0"

    @abstractmethod
    def encrypt(
        self,
        reference: SecretReference,
        plaintext: bytes
    ) -> EncryptedSecret:

        raise NotImplementedError

    @abstractmethod
    def decrypt(
        self,
        encrypted: EncryptedSecret,
        expected_reference: SecretReference
    ) -> bytes:

        raise NotImplementedError

    @abstractmethod
    def get_active_key_info(
        self
    ) -> EncryptionKeyInfo:

        raise NotImplementedError

    @abstractmethod
    def list_keys(
        self
    ) -> List[EncryptionKeyInfo]:

        raise NotImplementedError

    def reencrypt(
        self,
        encrypted: EncryptedSecret,
        expected_reference: SecretReference
    ) -> EncryptedSecret:

        raise VaultEncryptionError(
            "Key rotation unavailable"
        )

    def get_capabilities(self):

        return {

            "encryption": True,

            "decryption": True,

            "authenticated_encryption": False,

            "identity_binding": False,

            "multiple_keys": False,

            "key_rotation": False,

            "format_versioning": True

        }

    def get_encryption_info(self):

        return {

            "encryption_id":
                self.encryption_id,

            "encryption_name":
                self.encryption_name,

            "encryption_version":
                self.encryption_version,

            "capabilities":
                self.get_capabilities()

        }


# ==========================================
# STORAGE INTERFACE
# ==========================================


class VaultStorage(ABC):

    storage_id = ""

    storage_name = ""

    storage_version = "1.0.0"

    @abstractmethod
    async def initialize(self) -> None:

        raise NotImplementedError

    @abstractmethod
    async def create_secret(
        self,
        user_id: str,
        encrypted: EncryptedSecret,
        expires_at: Optional[datetime] = None
    ) -> SecretInfo:

        raise NotImplementedError

    @abstractmethod
    async def get_secret_info(
        self,
        user_id: str,
        reference: SecretReference
    ) -> SecretInfo:

        raise NotImplementedError

    @abstractmethod
    async def get_encrypted_secret(
        self,
        user_id: str,
        reference: SecretReference
    ) -> EncryptedSecret:

        raise NotImplementedError

    @abstractmethod
    async def replace_secret(
        self,
        user_id: str,
        current_reference: SecretReference,
        replacement: EncryptedSecret,
        expires_at: Optional[datetime] = None
    ) -> SecretInfo:

        raise NotImplementedError

    @abstractmethod
    async def list_secret_info(
        self,
        user_id: str,
        resource_type: str,
        resource_id: str
    ) -> List[SecretInfo]:

        raise NotImplementedError

    @abstractmethod
    async def set_enabled(
        self,
        user_id: str,
        reference: SecretReference,
        enabled: bool
    ) -> SecretInfo:

        raise NotImplementedError

    @abstractmethod
    async def delete_secret(
        self,
        user_id: str,
        reference: SecretReference
    ) -> bool:

        raise NotImplementedError

    async def rotate_encryption(
        self,
        user_id: str,
        reference: SecretReference,
        expected_key_id: str,
        replacement: EncryptedSecret
    ) -> SecretInfo:

        raise VaultStorageError(
            "Key rotation unavailable"
        )

    def get_capabilities(self):

        return {

            "encrypted_storage": True,

            "plaintext_storage": False,

            "ownership_validation": False,

            "resource_isolation": False,

            "version_control": False,

            "atomic_replacement": False,

            "expiration": False,

            "key_rotation": False

        }

    def get_storage_info(self):

        return {

            "storage_id":
                self.storage_id,

            "storage_name":
                self.storage_name,

            "storage_version":
                self.storage_version,

            "capabilities":
                self.get_capabilities()

        }
