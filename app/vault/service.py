from dataclasses import replace

from datetime import datetime, timezone

from typing import Optional, List, Awaitable, Callable

from uuid import uuid4

from app.vault.base import (
    SecretReference,
    SecretInfo,
    EncryptedSecret,
    EncryptionKeyInfo,
    VaultEncryption,
    VaultStorage,
    VaultValidation,
    VaultValidationError,
    VaultOwnershipError,
    VaultAccessError,
    VaultStorageError,
    VaultEncryptionError,
    VaultVersionError
)


# ==========================================
# UNIVERSAL VAULT SERVICE
# ==========================================


class VaultService:

    service_id = "vault"

    service_version = "1.0.0"

    # ======================================
    # INITIALIZATION
    # ======================================

    def __init__(
        self,
        encryption: VaultEncryption,
        storage: VaultStorage,
        resource_authorizer: Callable[
            [str, str, str, str],
            Awaitable[bool]
        ]
    ):

        if not isinstance(
            encryption,
            VaultEncryption
        ):

            raise VaultValidationError(
                "Invalid encryption component"
            )

        if not isinstance(
            storage,
            VaultStorage
        ):

            raise VaultValidationError(
                "Invalid storage component"
            )

        if not callable(resource_authorizer):

            raise VaultValidationError(
                "Resource authorizer required"
            )

        self._encryption = encryption

        self._storage = storage

        self._resource_authorizer = (
            resource_authorizer
        )

        self._initialized = False

    # ======================================
    # SERVICE INITIALIZATION
    # ======================================

    async def initialize(self):

        if self._initialized:

            return

        self._encryption.get_active_key_info()

        await self._storage.initialize()

        self._initialized = True

    def ensure_initialized(self):

        if not self._initialized:

            raise VaultStorageError(
                "Vault service not initialized"
            )

    # ======================================
    # RESOURCE AUTHORIZATION
    # ======================================

    async def authorize_resource(
        self,
        user_id,
        resource_type,
        resource_id,
        operation
    ):

        self.ensure_initialized()

        VaultValidation.validate_identifier(
            user_id,
            "user ID"
        )

        VaultValidation.validate_type(
            resource_type,
            "resource type"
        )

        VaultValidation.validate_identifier(
            resource_id,
            "resource ID"
        )

        allowed_operations = {

            "create",

            "read",

            "replace",

            "list",

            "metadata",

            "enable",

            "disable",

            "delete",

            "rotate"
        }

        if operation not in allowed_operations:

            raise VaultAccessError(
                "Unsupported vault operation"
            )

        try:

            allowed = await self._resource_authorizer(

                user_id,

                resource_type,

                resource_id,

                operation
            )

        except Exception:

            raise VaultAccessError(
                "Resource authorization failed"
            ) from None

        if allowed is not True:

            raise VaultAccessError(
                "Resource access denied"
            )

    # ======================================
    # REFERENCE AUTHORIZATION
    # ======================================

    async def authorize_reference(
        self,
        user_id,
        reference,
        operation
    ):

        VaultValidation.validate_ownership(
            reference,
            user_id
        )

        await self.authorize_resource(

            user_id=user_id,

            resource_type=reference.resource_type,

            resource_id=reference.resource_id,

            operation=operation
        )

    # ======================================
    # EXPIRATION VALIDATION
    # ======================================

    def validate_expiration(
        self,
        expires_at
    ):

        if expires_at is None:

            return

        VaultValidation.validate_datetime(
            expires_at,
            "expiration time"
        )

        if expires_at <= datetime.now(
            timezone.utc
        ):

            raise VaultValidationError(
                "Expiration must be in the future"
            )

    # ======================================
    # ENCRYPTION RESULT VALIDATION
    # ======================================

    def validate_encryption_result(
        self,
        encrypted,
        reference
    ):

        VaultValidation.validate_encrypted(
            encrypted
        )

        if encrypted.reference != reference:

            raise VaultOwnershipError(
                "Encryption result identity mismatch"
            )

    # ======================================
    # STORAGE RESULT VALIDATION
    # ======================================

    def validate_storage_result(
        self,
        info,
        reference
    ):

        VaultValidation.validate_secret_info(
            info
        )

        if info.reference != reference:

            raise VaultOwnershipError(
                "Storage result identity mismatch"
            )

        return info

    # ======================================
    # CREATE SECRET REFERENCE
    # ======================================

    def create_reference(
        self,
        user_id,
        resource_type,
        resource_id,
        secret_type
    ):

        reference = SecretReference(

            secret_id=uuid4().hex,

            user_id=user_id,

            resource_type=resource_type,

            resource_id=resource_id,

            secret_type=secret_type,

            version=1
        )

        VaultValidation.validate_reference(
            reference
        )

        return reference

    # ======================================
    # CREATE SECRET
    # ======================================

    async def create_secret(
        self,
        user_id: str,
        resource_type: str,
        resource_id: str,
        secret_type: str,
        plaintext: bytes,
        expires_at: Optional[datetime] = None
    ) -> SecretInfo:

        await self.authorize_resource(

            user_id=user_id,

            resource_type=resource_type,

            resource_id=resource_id,

            operation="create"
        )

        VaultValidation.validate_plaintext(
            plaintext
        )

        self.validate_expiration(
            expires_at
        )

        reference = self.create_reference(

            user_id=user_id,

            resource_type=resource_type,

            resource_id=resource_id,

            secret_type=secret_type
        )

        encrypted = self._encryption.encrypt(

            reference,

            plaintext
        )

        self.validate_encryption_result(

            encrypted,

            reference
        )

        info = await self._storage.create_secret(

            user_id=user_id,

            encrypted=encrypted,

            expires_at=expires_at
        )

        return self.validate_storage_result(

            info,

            reference
        )

    # ======================================
    # CREATE TEXT SECRET
    # ======================================

    async def create_text_secret(
        self,
        user_id: str,
        resource_type: str,
        resource_id: str,
        secret_type: str,
        value: str,
        expires_at: Optional[datetime] = None
    ) -> SecretInfo:

        if (
            not isinstance(value, str)
            or not value
        ):

            raise VaultValidationError(
                "Invalid text secret"
            )

        try:

            plaintext = value.encode("utf-8")

        except UnicodeError:

            raise VaultValidationError(
                "Secret encoding failed"
            ) from None

        try:

            return await self.create_secret(

                user_id=user_id,

                resource_type=resource_type,

                resource_id=resource_id,

                secret_type=secret_type,

                plaintext=plaintext,

                expires_at=expires_at
            )

        finally:

            del plaintext

    # ======================================
    # READ SECRET INFORMATION
    # ======================================

    async def get_secret_info(
        self,
        user_id: str,
        reference: SecretReference
    ) -> SecretInfo:

        await self.authorize_reference(

            user_id,

            reference,

            "metadata"
        )

        info = await self._storage.get_secret_info(

            user_id,

            reference
        )

        return self.validate_storage_result(

            info,

            reference
        )

    # ======================================
    # READ AND DECRYPT SECRET
    # ======================================

    async def read_secret(
        self,
        user_id: str,
        reference: SecretReference
    ) -> bytes:

        await self.authorize_reference(

            user_id,

            reference,

            "read"
        )

        encrypted = (
            await self._storage.get_encrypted_secret(

                user_id,

                reference
            )
        )

        self.validate_encryption_result(

            encrypted,

            reference
        )

        plaintext = self._encryption.decrypt(

            encrypted,

            reference
        )

        VaultValidation.validate_plaintext(
            plaintext
        )

        return plaintext

    # ======================================
    # READ TEXT SECRET
    # ======================================

    async def read_text_secret(
        self,
        user_id: str,
        reference: SecretReference
    ) -> str:

        plaintext = await self.read_secret(

            user_id,

            reference
        )

        try:

            return plaintext.decode("utf-8")

        except UnicodeError:

            raise VaultValidationError(
                "Secret is not valid UTF-8 text"
            ) from None

        finally:

            del plaintext

    # ======================================
    # REPLACE SECRET
    # ======================================

    async def replace_secret(
        self,
        user_id: str,
        reference: SecretReference,
        plaintext: bytes,
        expires_at: Optional[datetime] = None,
        preserve_expiration: bool = True
    ) -> SecretInfo:

        await self.authorize_reference(

            user_id,

            reference,

            "replace"
        )

        VaultValidation.validate_plaintext(
            plaintext
        )

        if type(preserve_expiration) is not bool:

            raise VaultValidationError(
                "Invalid expiration policy"
            )

        current_info = (
            await self._storage.get_secret_info(

                user_id,

                reference
            )
        )

        self.validate_storage_result(

            current_info,

            reference
        )

        if (
            expires_at is None
            and preserve_expiration
        ):

            expires_at = current_info.expires_at

        self.validate_expiration(
            expires_at
        )

        if reference.version >= 2147483647:

            raise VaultVersionError(
                "Secret version limit reached"
            )

        next_reference = replace(

            reference,

            version=reference.version + 1
        )

        VaultValidation.validate_next_version(

            reference,

            next_reference
        )

        encrypted = self._encryption.encrypt(

            next_reference,

            plaintext
        )

        self.validate_encryption_result(

            encrypted,

            next_reference
        )

        info = await self._storage.replace_secret(

            user_id=user_id,

            current_reference=reference,

            replacement=encrypted,

            expires_at=expires_at
        )

        return self.validate_storage_result(

            info,

            next_reference
        )

    # ======================================
    # REPLACE TEXT SECRET
    # ======================================

    async def replace_text_secret(
        self,
        user_id: str,
        reference: SecretReference,
        value: str,
        expires_at: Optional[datetime] = None,
        preserve_expiration: bool = True
    ) -> SecretInfo:

        if (
            not isinstance(value, str)
            or not value
        ):

            raise VaultValidationError(
                "Invalid text secret"
            )

        try:

            plaintext = value.encode("utf-8")

        except UnicodeError:

            raise VaultValidationError(
                "Secret encoding failed"
            ) from None

        try:

            return await self.replace_secret(

                user_id=user_id,

                reference=reference,

                plaintext=plaintext,

                expires_at=expires_at,

                preserve_expiration=(
                    preserve_expiration
                )
            )

        finally:

            del plaintext

    # ======================================
    # LIST RESOURCE SECRETS
    # ======================================

    async def list_secret_info(
        self,
        user_id: str,
        resource_type: str,
        resource_id: str
    ) -> List[SecretInfo]:

        await self.authorize_resource(

            user_id=user_id,

            resource_type=resource_type,

            resource_id=resource_id,

            operation="list"
        )

        records = await self._storage.list_secret_info(

            user_id,

            resource_type,

            resource_id
        )

        if not isinstance(records, list):

            raise VaultStorageError(
                "Invalid storage result"
            )

        for info in records:

            VaultValidation.validate_secret_info(
                info
            )

            VaultValidation.validate_resource(

                info.reference,

                user_id,

                resource_type,

                resource_id
            )

        return records

    # ======================================
    # ENABLE OR DISABLE SECRET
    # ======================================

    async def set_enabled(
        self,
        user_id: str,
        reference: SecretReference,
        enabled: bool
    ) -> SecretInfo:

        if type(enabled) is not bool:

            raise VaultValidationError(
                "Invalid enabled status"
            )

        operation = (
            "enable" if enabled else "disable"
        )

        await self.authorize_reference(

            user_id,

            reference,

            operation
        )

        info = await self._storage.set_enabled(

            user_id,

            reference,

            enabled
        )

        self.validate_storage_result(

            info,

            reference
        )

        if info.enabled != enabled:

            raise VaultStorageError(
                "Secret status update failed"
            )

        return info

    # ======================================
    # DELETE SECRET
    # ======================================

    async def delete_secret(
        self,
        user_id: str,
        reference: SecretReference
    ) -> bool:

        await self.authorize_reference(

            user_id,

            reference,

            "delete"
        )

        result = await self._storage.delete_secret(

            user_id,

            reference
        )

        if type(result) is not bool:

            raise VaultStorageError(
                "Invalid deletion result"
            )

        return result

    # ======================================
    # ENCRYPTION KEY ROTATION
    # ======================================

    async def rotate_secret_encryption(
        self,
        user_id: str,
        reference: SecretReference
    ) -> SecretInfo:

        await self.authorize_reference(

            user_id,

            reference,

            "rotate"
        )

        encrypted = (
            await self._storage.get_encrypted_secret(

                user_id,

                reference
            )
        )

        self.validate_encryption_result(

            encrypted,

            reference
        )

        active_key = (
            self._encryption.get_active_key_info()
        )

        if encrypted.key_id == active_key.key_id:

            info = await self._storage.get_secret_info(

                user_id,

                reference
            )

            return self.validate_storage_result(

                info,

                reference
            )

        replacement = self._encryption.reencrypt(

            encrypted,

            reference
        )

        self.validate_encryption_result(

            replacement,

            reference
        )

        if replacement.key_id != active_key.key_id:

            raise VaultEncryptionError(
                "Encryption key rotation failed"
            )

        info = await self._storage.rotate_encryption(

            user_id=user_id,

            reference=reference,

            expected_key_id=encrypted.key_id,

            replacement=replacement
        )

        self.validate_storage_result(

            info,

            reference
        )

        if info.key_id != active_key.key_id:

            raise VaultStorageError(
                "Encryption key update failed"
            )

        return info

    # ======================================
    # SERVICE STATUS
    # ======================================

    def get_status(self):

        return {

            "service_id":
                self.service_id,

            "service_version":
                self.service_version,

            "initialized":
                self._initialized,

            "encryption":
                self._encryption.get_encryption_info(),

            "storage":
                self._storage.get_storage_info()
        }
