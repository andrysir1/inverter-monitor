from datetime import datetime, timezone

from typing import Optional, List

from app.database import database

from app.vault.base import (
    SecretReference,
    SecretInfo,
    EncryptedSecret,
    VaultStorage,
    VaultValidation,
    VaultStorageError,
    VaultOwnershipError,
    VaultValidationError,
    VaultSecretNotFoundError,
    VaultVersionError,
    VaultKeyError
)


# ==========================================
# POSTGRESQL VAULT STORAGE
# ==========================================


class PostgreSQLVaultStorage(VaultStorage):

    storage_id = "postgresql"

    storage_name = "PostgreSQL Vault Storage"

    storage_version = "1.0.0"

    # ======================================
    # DATABASE CONNECTION
    # ======================================

    def get_pool(self):

        if database.pool is None:

            raise VaultStorageError(
                "Database not connected"
            )

        return database.pool

    # ======================================
    # DATABASE INITIALIZATION
    # ======================================

    async def initialize(self):

        pool = self.get_pool()

        async with pool.acquire() as conn:

            async with conn.transaction():

                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS
                    vault_secrets (

                        user_id TEXT NOT NULL,

                        secret_id TEXT NOT NULL,

                        resource_type TEXT NOT NULL,

                        resource_id TEXT NOT NULL,

                        secret_type TEXT NOT NULL,

                        version INTEGER NOT NULL
                            DEFAULT 1,

                        key_id TEXT NOT NULL,

                        algorithm TEXT NOT NULL,

                        ciphertext BYTEA NOT NULL,

                        nonce BYTEA NOT NULL,

                        format_version INTEGER NOT NULL
                            DEFAULT 1,

                        enabled BOOLEAN NOT NULL
                            DEFAULT TRUE,

                        created_at TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        updated_at TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        expires_at TIMESTAMPTZ,

                        PRIMARY KEY (
                            user_id,
                            secret_id
                        ),

                        UNIQUE (
                            user_id,
                            resource_type,
                            resource_id,
                            secret_type
                        ),

                        FOREIGN KEY (user_id)
                            REFERENCES users(id)
                            ON DELETE CASCADE,

                        CHECK (version >= 1),

                        CHECK (format_version >= 1),

                        CHECK (
                            OCTET_LENGTH(ciphertext)
                            BETWEEN 1 AND 131072
                        ),

                        CHECK (
                            OCTET_LENGTH(nonce)
                            BETWEEN 1 AND 64
                        )
                    )
                """)

                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS
                    idx_vault_resource

                    ON vault_secrets (
                        user_id,
                        resource_type,
                        resource_id
                    )
                """)

                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS
                    idx_vault_key

                    ON vault_secrets (
                        key_id
                    )
                """)

                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS
                    idx_vault_expiration

                    ON vault_secrets (
                        expires_at
                    )

                    WHERE expires_at IS NOT NULL
                """)

        print(
            "Vault storage initialized: OK",
            flush=True
        )

    # ======================================
    # VALIDATION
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

    def validate_access(
        self,
        user_id,
        reference
    ):

        VaultValidation.validate_ownership(
            reference,
            user_id
        )

    # ======================================
    # DATABASE RECORD DECODING
    # ======================================

    def decode_reference(self, row):

        reference = SecretReference(

            secret_id=row["secret_id"],

            user_id=row["user_id"],

            resource_type=row["resource_type"],

            resource_id=row["resource_id"],

            secret_type=row["secret_type"],

            version=row["version"]
        )

        VaultValidation.validate_reference(
            reference
        )

        return reference

    def decode_info(self, row):

        info = SecretInfo(

            reference=self.decode_reference(row),

            key_id=row["key_id"],

            encryption_algorithm=row["algorithm"],

            created_at=row["created_at"],

            updated_at=row["updated_at"],

            expires_at=row["expires_at"],

            enabled=row["enabled"]
        )

        VaultValidation.validate_secret_info(
            info
        )

        return info

    def decode_encrypted(self, row):

        encrypted = EncryptedSecret(

            reference=self.decode_reference(row),

            key_id=row["key_id"],

            algorithm=row["algorithm"],

            ciphertext=bytes(
                row["ciphertext"]
            ),

            nonce=bytes(
                row["nonce"]
            ),

            format_version=row[
                "format_version"
            ]
        )

        VaultValidation.validate_encrypted(
            encrypted
        )

        return encrypted

    # ======================================
    # REFERENCE PARAMETERS
    # ======================================

    def reference_parameters(
        self,
        user_id,
        reference
    ):

        self.validate_access(
            user_id,
            reference
        )

        return (

            user_id,

            reference.secret_id,

            reference.resource_type,

            reference.resource_id,

            reference.secret_type,

            reference.version
        )

    # ======================================
    # CREATE SECRET
    # ======================================

    async def create_secret(
        self,
        user_id: str,
        encrypted: EncryptedSecret,
        expires_at: Optional[datetime] = None
    ) -> SecretInfo:

        VaultValidation.validate_encrypted(
            encrypted
        )

        reference = encrypted.reference

        self.validate_access(
            user_id,
            reference
        )

        self.validate_expiration(
            expires_at
        )

        if reference.version != 1:

            raise VaultVersionError(
                "Initial secret version must be 1"
            )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            INSERT INTO vault_secrets (

                user_id,
                secret_id,
                resource_type,
                resource_id,
                secret_type,
                version,
                key_id,
                algorithm,
                ciphertext,
                nonce,
                format_version,
                expires_at

            )

            SELECT

                $1, $2, $3, $4,
                $5, $6, $7, $8,
                $9, $10, $11, $12

            FROM users

            WHERE id = $1
                AND is_active = TRUE

            RETURNING

                user_id,
                secret_id,
                resource_type,
                resource_id,
                secret_type,
                version,
                key_id,
                algorithm,
                enabled,
                created_at,
                updated_at,
                expires_at
        """,

            user_id,

            reference.secret_id,

            reference.resource_type,

            reference.resource_id,

            reference.secret_type,

            reference.version,

            encrypted.key_id,

            encrypted.algorithm,

            encrypted.ciphertext,

            encrypted.nonce,

            encrypted.format_version,

            expires_at
        )

        if row is None:

            raise VaultOwnershipError(
                "User unavailable"
            )

        return self.decode_info(row)

    # ======================================
    # GET SECRET INFORMATION
    # ======================================

    async def get_secret_info(
        self,
        user_id: str,
        reference: SecretReference
    ) -> SecretInfo:

        params = self.reference_parameters(
            user_id,
            reference
        )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            SELECT

                s.user_id,
                s.secret_id,
                s.resource_type,
                s.resource_id,
                s.secret_type,
                s.version,
                s.key_id,
                s.algorithm,
                s.enabled,
                s.created_at,
                s.updated_at,
                s.expires_at

            FROM vault_secrets s

            JOIN users u
                ON u.id = s.user_id

            WHERE s.user_id = $1
                AND s.secret_id = $2
                AND s.resource_type = $3
                AND s.resource_id = $4
                AND s.secret_type = $5
                AND s.version = $6
                AND u.is_active = TRUE
        """, *params)

        if row is None:

            raise VaultSecretNotFoundError(
                "Secret unavailable"
            )

        return self.decode_info(row)

    # ======================================
    # GET ENCRYPTED SECRET
    # ======================================

    async def get_encrypted_secret(
        self,
        user_id: str,
        reference: SecretReference
    ) -> EncryptedSecret:

        params = self.reference_parameters(
            user_id,
            reference
        )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            SELECT s.*

            FROM vault_secrets s

            JOIN users u
                ON u.id = s.user_id

            WHERE s.user_id = $1
                AND s.secret_id = $2
                AND s.resource_type = $3
                AND s.resource_id = $4
                AND s.secret_type = $5
                AND s.version = $6
                AND u.is_active = TRUE
        """, *params)

        if row is None:

            raise VaultSecretNotFoundError(
                "Secret unavailable"
            )

        info = self.decode_info(row)

        VaultValidation.validate_availability(
            info
        )

        return self.decode_encrypted(row)

    # ======================================
    # REPLACE SECRET
    # ======================================

    async def replace_secret(
        self,
        user_id: str,
        current_reference: SecretReference,
        replacement: EncryptedSecret,
        expires_at: Optional[datetime] = None
    ) -> SecretInfo:

        params = self.reference_parameters(
            user_id,
            current_reference
        )

        VaultValidation.validate_encrypted(
            replacement
        )

        VaultValidation.validate_next_version(

            current_reference,

            replacement.reference
        )

        self.validate_expiration(
            expires_at
        )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            UPDATE vault_secrets s

            SET

                version = $7,

                key_id = $8,

                algorithm = $9,

                ciphertext = $10,

                nonce = $11,

                format_version = $12,

                expires_at = $13,

                updated_at = NOW()

            WHERE s.user_id = $1
                AND s.secret_id = $2
                AND s.resource_type = $3
                AND s.resource_id = $4
                AND s.secret_type = $5
                AND s.version = $6

                AND EXISTS (

                    SELECT 1

                    FROM users u

                    WHERE u.id = s.user_id
                        AND u.is_active = TRUE
                )

            RETURNING

                s.user_id,
                s.secret_id,
                s.resource_type,
                s.resource_id,
                s.secret_type,
                s.version,
                s.key_id,
                s.algorithm,
                s.enabled,
                s.created_at,
                s.updated_at,
                s.expires_at
        """,

            *params,

            replacement.reference.version,

            replacement.key_id,

            replacement.algorithm,

            replacement.ciphertext,

            replacement.nonce,

            replacement.format_version,

            expires_at
        )

        if row is None:

            raise VaultVersionError(
                "Secret unavailable or version changed"
            )

        return self.decode_info(row)

    # ======================================
    # LIST SECRET INFORMATION
    # ======================================

    async def list_secret_info(
        self,
        user_id: str,
        resource_type: str,
        resource_id: str
    ) -> List[SecretInfo]:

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

        pool = self.get_pool()

        rows = await pool.fetch("""
            SELECT

                s.user_id,
                s.secret_id,
                s.resource_type,
                s.resource_id,
                s.secret_type,
                s.version,
                s.key_id,
                s.algorithm,
                s.enabled,
                s.created_at,
                s.updated_at,
                s.expires_at

            FROM vault_secrets s

            JOIN users u
                ON u.id = s.user_id

            WHERE s.user_id = $1
                AND s.resource_type = $2
                AND s.resource_id = $3
                AND u.is_active = TRUE

            ORDER BY s.secret_type
        """,

            user_id,

            resource_type,

            resource_id
        )

        return [

            self.decode_info(row)

            for row in rows
        ]

    # ======================================
    # ENABLE OR DISABLE SECRET
    # ======================================

    async def set_enabled(
        self,
        user_id: str,
        reference: SecretReference,
        enabled: bool
    ) -> SecretInfo:

        params = self.reference_parameters(
            user_id,
            reference
        )

        if type(enabled) is not bool:

            raise VaultValidationError(
                "Invalid enabled status"
            )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            UPDATE vault_secrets s

            SET

                enabled = $7,

                updated_at = NOW()

            WHERE s.user_id = $1
                AND s.secret_id = $2
                AND s.resource_type = $3
                AND s.resource_id = $4
                AND s.secret_type = $5
                AND s.version = $6

                AND EXISTS (

                    SELECT 1

                    FROM users u

                    WHERE u.id = s.user_id
                        AND u.is_active = TRUE
                )

            RETURNING

                s.user_id,
                s.secret_id,
                s.resource_type,
                s.resource_id,
                s.secret_type,
                s.version,
                s.key_id,
                s.algorithm,
                s.enabled,
                s.created_at,
                s.updated_at,
                s.expires_at
        """,

            *params,

            enabled
        )

        if row is None:

            raise VaultSecretNotFoundError(
                "Secret unavailable"
            )

        return self.decode_info(row)

    # ======================================
    # DELETE SECRET
    # ======================================

    async def delete_secret(
        self,
        user_id: str,
        reference: SecretReference
    ) -> bool:

        params = self.reference_parameters(
            user_id,
            reference
        )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            DELETE FROM vault_secrets s

            WHERE s.user_id = $1
                AND s.secret_id = $2
                AND s.resource_type = $3
                AND s.resource_id = $4
                AND s.secret_type = $5
                AND s.version = $6

                AND EXISTS (

                    SELECT 1

                    FROM users u

                    WHERE u.id = s.user_id
                        AND u.is_active = TRUE
                )

            RETURNING s.secret_id
        """, *params)

        return row is not None

    # ======================================
    # ENCRYPTION KEY ROTATION
    # ======================================

    async def rotate_encryption(
        self,
        user_id: str,
        reference: SecretReference,
        expected_key_id: str,
        replacement: EncryptedSecret
    ) -> SecretInfo:

        params = self.reference_parameters(
            user_id,
            reference
        )

        VaultValidation.validate_identifier(
            expected_key_id,
            "expected key ID"
        )

        VaultValidation.validate_encrypted(
            replacement
        )

        if replacement.reference != reference:

            raise VaultOwnershipError(
                "Secret identity mismatch"
            )

        if replacement.key_id == expected_key_id:

            raise VaultKeyError(
                "Replacement key must be different"
            )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            UPDATE vault_secrets s

            SET

                key_id = $8,

                algorithm = $9,

                ciphertext = $10,

                nonce = $11,

                format_version = $12,

                updated_at = NOW()

            WHERE s.user_id = $1
                AND s.secret_id = $2
                AND s.resource_type = $3
                AND s.resource_id = $4
                AND s.secret_type = $5
                AND s.version = $6
                AND s.key_id = $7

                AND EXISTS (

                    SELECT 1

                    FROM users u

                    WHERE u.id = s.user_id
                        AND u.is_active = TRUE
                )

            RETURNING

                s.user_id,
                s.secret_id,
                s.resource_type,
                s.resource_id,
                s.secret_type,
                s.version,
                s.key_id,
                s.algorithm,
                s.enabled,
                s.created_at,
                s.updated_at,
                s.expires_at
        """,

            *params,

            expected_key_id,

            replacement.key_id,

            replacement.algorithm,

            replacement.ciphertext,

            replacement.nonce,

            replacement.format_version
        )

        if row is None:

            raise VaultKeyError(
                "Secret unavailable or key changed"
            )

        return self.decode_info(row)

    # ======================================
    # CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {

            "encrypted_storage": True,

            "plaintext_storage": False,

            "ownership_validation": True,

            "resource_isolation": True,

            "version_control": True,

            "atomic_replacement": True,

            "expiration": True,

            "key_rotation": True,

            "enable_disable": True,

            "metadata_listing": True,

            "secret_deletion": True
        }


vault_storage = PostgreSQLVaultStorage()
