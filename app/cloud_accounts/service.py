import asyncio

from uuid import uuid4

from app.core.transactions import transactions

from app.cloud_accounts.base import (
    CloudAccountInfo,
    CloudAccountCredentialReference,
    CloudAccountOwnershipError,
    CloudAccountValidationError,
    CloudAccountCredentialError,
    CloudAccountStorageError
)

from app.cloud_accounts.storage import (
    cloud_account_storage
)

from app.vault.base import (
    SecretReference,
    VaultValidation
)

from app.vault.storage import (
    vault_storage
)

from app.vault.service import (
    VaultService
)


# ==========================================
# CLOUD ACCOUNT SERVICE
# ==========================================


class CloudAccountService:

    service_id = "cloud_accounts"
    service_version = "1.0.0"

    RESOURCE_TYPE = "cloud_account"

    # ======================================
    # INITIALIZATION
    # ======================================

    def __init__(self, encryption):

        self._storage = cloud_account_storage

        self._vault = VaultService(
            encryption=encryption,
            storage=vault_storage,
            resource_authorizer=(
                self.authorize_resource
            )
        )

        self._initialized = False

        self._initialization_lock = (
            asyncio.Lock()
        )

    async def initialize(self):

        async with self._initialization_lock:

            if self._initialized:
                return

            if transactions.in_transaction():

                raise CloudAccountStorageError(
                    "Initialize outside transaction"
                )

            await self._storage.create_tables()

            await self._vault.initialize()

            self._initialized = True

        print(
            "Cloud account service initialized: OK",
            flush=True
        )

    def ensure_initialized(self):

        if not self._initialized:

            raise CloudAccountStorageError(
                "Cloud account service not initialized"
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

        if resource_type != self.RESOURCE_TYPE:
            return False

        if operation not in {
            "create",
            "read",
            "replace",
            "list",
            "metadata"
        }:
            return False

        try:

            account = await self._storage.get_account(
                user_id,
                resource_id
            )

        except CloudAccountOwnershipError:

            return False

        if account.user_id != user_id:
            return False

        if account.account_id != resource_id:
            return False

        if operation == "read":
            return account.enabled is True

        return True

    # ======================================
    # ACCOUNT LOCK
    # ======================================

    async def lock_account(
        self,
        user_id,
        account_id
    ):

        self._storage.validate_identifier(
            user_id,
            "user ID"
        )

        self._storage.validate_identifier(
            account_id,
            "account ID"
        )

        conn = transactions.get_connection()

        row = await conn.fetchrow("""
            SELECT a.*

            FROM cloud_accounts a

            JOIN users u
                ON u.id = a.user_id

            WHERE a.user_id = $1
                AND a.account_id = $2
                AND u.is_active = TRUE

            FOR UPDATE OF a
        """,
            user_id,
            account_id
        )

        if row is None:

            raise CloudAccountOwnershipError(
                "Cloud account unavailable"
            )

        return self._storage.decode_account(
            row
        )

    # ======================================
    # CREDENTIAL VALIDATION
    # ======================================

    def validate_credential_type(
        self,
        credential_type
    ):

        VaultValidation.validate_type(
            credential_type,
            "credential type"
        )

    def validate_credential_value(
        self,
        value
    ):

        if (
            not isinstance(value, str)
            or not value
        ):

            raise CloudAccountCredentialError(
                "Invalid credential value"
            )

        try:

            encoded = value.encode("utf-8")

        except UnicodeError:

            raise CloudAccountCredentialError(
                "Invalid credential encoding"
            ) from None

        try:

            VaultValidation.validate_plaintext(
                encoded
            )

        finally:

            del encoded

    def validate_credentials(
        self,
        credentials
    ):

        if (
            not isinstance(credentials, dict)
            or not credentials
            or len(credentials) > 32
        ):

            raise CloudAccountCredentialError(
                "Invalid credentials collection"
            )

        for credential_type, value in (
            credentials.items()
        ):

            self.validate_credential_type(
                credential_type
            )

            self.validate_credential_value(
                value
            )

    # ======================================
    # REFERENCE CONVERSION
    # ======================================

    def build_credential_reference(
        self,
        user_id,
        account_id,
        credential_type,
        secret_info
    ):

        VaultValidation.validate_secret_info(
            secret_info
        )

        reference = secret_info.reference

        VaultValidation.validate_resource(
            reference,
            user_id,
            self.RESOURCE_TYPE,
            account_id
        )

        if reference.secret_type != credential_type:

            raise CloudAccountCredentialError(
                "Credential type mismatch"
            )

        return CloudAccountCredentialReference(
            credential_id=reference.secret_id,
            account_id=account_id,
            user_id=user_id,
            credential_type=credential_type,
            version=reference.version,
            created_at=secret_info.created_at,
            updated_at=secret_info.updated_at,
            expires_at=secret_info.expires_at
        )

    def build_secret_reference(
        self,
        user_id,
        account_id,
        credential_reference
    ):

        self._storage.validate_reference(
            user_id,
            account_id,
            credential_reference
        )

        reference = SecretReference(
            secret_id=(
                credential_reference.credential_id
            ),
            user_id=user_id,
            resource_type=self.RESOURCE_TYPE,
            resource_id=account_id,
            secret_type=(
                credential_reference.credential_type
            ),
            version=credential_reference.version
        )

        VaultValidation.validate_reference(
            reference
        )

        return reference

    # ======================================
    # SAVE CREDENTIAL REFERENCE
    # ======================================

    async def save_reference(
        self,
        user_id,
        account_id,
        credential_type,
        secret_info
    ):

        reference = (
            self.build_credential_reference(
                user_id,
                account_id,
                credential_type,
                secret_info
            )
        )

        saved = (
            await self._storage
            .save_credential_reference(
                user_id,
                account_id,
                reference
            )
        )

        if (
            saved.user_id != user_id
            or saved.account_id != account_id
            or saved.credential_id
                != reference.credential_id
            or saved.credential_type
                != reference.credential_type
            or saved.version != reference.version
            or saved.expires_at
                != reference.expires_at
        ):

            raise CloudAccountCredentialError(
                "Credential reference mismatch"
            )

        return saved

    # ======================================
    # CREATE CLOUD ACCOUNT
    # ======================================

    async def register_account(
        self,
        user_id,
        provider_id,
        name,
        credentials,
        username=None,
        external_account_id=None,
        enabled=True
    ):

        self.ensure_initialized()

        self.validate_credentials(
            credentials
        )

        account = CloudAccountInfo(
            account_id=uuid4().hex,
            user_id=user_id,
            provider_id=provider_id,
            name=name,
            username=username,
            external_account_id=external_account_id,
            enabled=enabled
        )

        self._storage.validate_account(
            user_id,
            account
        )

        # All database writes are atomic.

        async with transactions.transaction():

            saved_account = (
                await self._storage.register_account(
                    user_id,
                    account
                )
            )

            references = []

            for credential_type, value in (
                credentials.items()
            ):

                secret_info = (
                    await self._vault
                    .create_text_secret(
                        user_id=user_id,
                        resource_type=self.RESOURCE_TYPE,
                        resource_id=account.account_id,
                        secret_type=credential_type,
                        value=value
                    )
                )

                reference = (
                    await self.save_reference(
                        user_id,
                        account.account_id,
                        credential_type,
                        secret_info
                    )
                )

                references.append(
                    reference
                )

            result = {
                "account": saved_account,
                "credential_references": references
            }

        return result

    # ======================================
    # ADD CREDENTIAL
    # ======================================

    async def add_credential(
        self,
        user_id,
        account_id,
        credential_type,
        value,
        expires_at=None
    ):

        self.ensure_initialized()

        self.validate_credential_type(
            credential_type
        )

        self.validate_credential_value(
            value
        )

        async with transactions.transaction():

            await self.lock_account(
                user_id,
                account_id
            )

            references = (
                await self._storage
                .list_credential_references(
                    user_id,
                    account_id
                )
            )

            if any(
                item.credential_type
                    == credential_type
                for item in references
            ):

                raise CloudAccountCredentialError(
                    "Credential already exists"
                )

            secret_info = (
                await self._vault.create_text_secret(
                    user_id=user_id,
                    resource_type=self.RESOURCE_TYPE,
                    resource_id=account_id,
                    secret_type=credential_type,
                    value=value,
                    expires_at=expires_at
                )
            )

            result = await self.save_reference(
                user_id,
                account_id,
                credential_type,
                secret_info
            )

        return result

    # ======================================
    # REPLACE CREDENTIAL
    # ======================================

    async def replace_credential(
        self,
        user_id,
        account_id,
        credential_type,
        value,
        expires_at=None,
        preserve_expiration=True,
        expected_version=None
    ):

        self.ensure_initialized()

        self.validate_credential_type(
            credential_type
        )

        self.validate_credential_value(
            value
        )

        if expected_version is not None:

            if (
                type(expected_version) is not int
                or expected_version < 1
            ):

                raise CloudAccountCredentialError(
                    "Invalid expected version"
                )

        async with transactions.transaction():

            await self.lock_account(
                user_id,
                account_id
            )

            current = (
                await self._storage
                .get_credential_reference(
                    user_id,
                    account_id,
                    credential_type
                )
            )

            if (
                expected_version is not None
                and current.version
                    != expected_version
            ):

                raise CloudAccountCredentialError(
                    "Credential version changed"
                )

            reference = (
                self.build_secret_reference(
                    user_id,
                    account_id,
                    current
                )
            )

            secret_info = (
                await self._vault
                .replace_text_secret(
                    user_id=user_id,
                    reference=reference,
                    value=value,
                    expires_at=expires_at,
                    preserve_expiration=(
                        preserve_expiration
                    )
                )
            )

            result = await self.save_reference(
                user_id,
                account_id,
                credential_type,
                secret_info
            )

        return result

    # ======================================
    # READ CREDENTIAL
    # INTERNAL SERVER USE ONLY
    # ======================================

    async def read_credential(
        self,
        user_id,
        account_id,
        credential_type
    ):

        self.ensure_initialized()

        self.validate_credential_type(
            credential_type
        )

        async with transactions.transaction():

            account = await self.lock_account(
                user_id,
                account_id
            )

            if not account.enabled:

                raise CloudAccountCredentialError(
                    "Cloud account disabled"
                )

            current = (
                await self._storage
                .get_credential_reference(
                    user_id,
                    account_id,
                    credential_type
                )
            )

            reference = (
                self.build_secret_reference(
                    user_id,
                    account_id,
                    current
                )
            )

            value = (
                await self._vault.read_text_secret(
                    user_id,
                    reference
                )
            )

        return value

    # ======================================
    # ACCOUNT LOOKUP
    # ======================================

    async def get_account(
        self,
        user_id,
        account_id
    ):

        self.ensure_initialized()

        return await self._storage.get_account(
            user_id,
            account_id
        )

    async def list_accounts(
        self,
        user_id,
        provider_id=None,
        enabled_only=False
    ):

        self.ensure_initialized()

        return await self._storage.list_accounts(
            user_id,
            provider_id=provider_id,
            enabled_only=enabled_only
        )

    # ======================================
    # ACCOUNT CONFIGURATION
    # ======================================

    async def get_account_configuration(
        self,
        user_id,
        account_id
    ):

        self.ensure_initialized()

        return (
            await self._storage
            .get_account_configuration(
                user_id,
                account_id
            )
        )

    # ======================================
    # ACCOUNT SETTINGS
    # ======================================

    async def rename_account(
        self,
        user_id,
        account_id,
        name
    ):

        self.ensure_initialized()

        async with transactions.transaction():

            await self.lock_account(
                user_id,
                account_id
            )

            result = (
                await self._storage.rename_account(
                    user_id,
                    account_id,
                    name
                )
            )

        return result

    async def set_enabled(
        self,
        user_id,
        account_id,
        enabled
    ):

        self.ensure_initialized()

        async with transactions.transaction():

            await self.lock_account(
                user_id,
                account_id
            )

            result = (
                await self._storage.set_enabled(
                    user_id,
                    account_id,
                    enabled
                )
            )

        return result

    # ======================================
    # USER SUMMARY
    # ======================================

    async def get_user_summary(
        self,
        user_id
    ):

        self.ensure_initialized()

        return (
            await self._storage.get_user_summary(
                user_id
            )
        )

    # ======================================
    # SERVICE DIAGNOSTICS
    # ======================================

    def get_capabilities(self):

        return {
            "multiple_accounts": True,
            "multiple_providers": True,
            "encrypted_credentials": True,
            "atomic_registration": True,
            "atomic_credential_creation": True,
            "atomic_credential_replacement": True,
            "credential_version_control": True,
            "account_locking": True,
            "account_enable_disable": True,
            "user_isolation": True,
            "cloud_authentication": False,
            "device_discovery": False,
            "account_deletion": False
        }

    def get_status(self):

        return {
            "service_id": self.service_id,
            "service_version": self.service_version,
            "initialized": self._initialized,
            "capabilities": self.get_capabilities()
        }
