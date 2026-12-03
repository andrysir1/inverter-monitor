from datetime import datetime

from app.core.transactions import transactions

from app.cloud_accounts.base import (
    CloudAccountInfo,
    CloudAccountCredentialReference,
    CloudAccountOwnershipError,
    CloudAccountValidationError,
    CloudAccountCredentialError,
    CloudAccountStorageError
)


class CloudAccountStorage:

    storage_version = "1.1.0"

    # ======================================
    # DATABASE
    # ======================================

    def get_pool(self):

        try:
            return transactions.get_pool()

        except Exception as error:
            raise CloudAccountStorageError(
                "Database not connected"
            ) from error

    async def create_tables(self):

        async with transactions.transaction() as conn:

            await conn.execute("""
                CREATE TABLE IF NOT EXISTS
                cloud_accounts (

                    user_id TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    username TEXT,
                    external_account_id TEXT,

                    enabled BOOLEAN NOT NULL
                        DEFAULT TRUE,

                    created_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW(),

                    updated_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW(),

                    PRIMARY KEY (
                        user_id,
                        account_id
                    ),

                    FOREIGN KEY (user_id)
                        REFERENCES users(id)
                        ON DELETE CASCADE,

                    CHECK (
                        CHAR_LENGTH(name)
                        BETWEEN 1 AND 120
                    )
                )
            """)

            await conn.execute("""
                CREATE TABLE IF NOT EXISTS
                cloud_account_credential_refs (

                    user_id TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    credential_id TEXT NOT NULL,
                    credential_type TEXT NOT NULL,

                    version INTEGER NOT NULL
                        DEFAULT 1,

                    created_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW(),

                    updated_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW(),

                    expires_at TIMESTAMPTZ,

                    PRIMARY KEY (
                        user_id,
                        credential_id
                    ),

                    UNIQUE (
                        user_id,
                        account_id,
                        credential_type
                    ),

                    FOREIGN KEY (
                        user_id,
                        account_id
                    )

                    REFERENCES cloud_accounts (
                        user_id,
                        account_id
                    )

                    ON DELETE CASCADE,

                    CHECK (version >= 1)
                )
            """)

            await conn.execute("""
                CREATE INDEX IF NOT EXISTS
                idx_cloud_accounts_provider
                ON cloud_accounts (
                    user_id,
                    provider_id
                )
            """)

            await conn.execute("""
                CREATE INDEX IF NOT EXISTS
                idx_cloud_accounts_enabled
                ON cloud_accounts (
                    user_id,
                    enabled
                )
            """)

        print(
            "Cloud account storage initialized: OK",
            flush=True
        )

    # ======================================
    # VALIDATION
    # ======================================

    @staticmethod
    def validate_identifier(value, name):

        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 255
        ):
            raise CloudAccountValidationError(
                f"Invalid {name}"
            )

    def validate_name(self, name):

        if not isinstance(name, str):
            raise CloudAccountValidationError(
                "Invalid account name"
            )

        name = name.strip()

        if not name or len(name) > 120:
            raise CloudAccountValidationError(
                "Invalid account name"
            )

        return name

    def validate_optional_text(
        self,
        value,
        name
    ):

        if value is not None:
            self.validate_identifier(
                value,
                name
            )

    def validate_account(
        self,
        user_id,
        account
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        if not isinstance(
            account,
            CloudAccountInfo
        ):
            raise CloudAccountValidationError(
                "Invalid account information"
            )

        if account.user_id != user_id:
            raise CloudAccountOwnershipError(
                "Account ownership mismatch"
            )

        self.validate_identifier(
            account.account_id,
            "account ID"
        )

        self.validate_identifier(
            account.provider_id,
            "provider ID"
        )

        self.validate_name(account.name)

        self.validate_optional_text(
            account.username,
            "username"
        )

        self.validate_optional_text(
            account.external_account_id,
            "external account ID"
        )

        if type(account.enabled) is not bool:
            raise CloudAccountValidationError(
                "Invalid enabled status"
            )

        if (
            not isinstance(account.metadata, dict)
            or account.metadata
        ):
            raise CloudAccountValidationError(
                "Account metadata storage unavailable"
            )

    def validate_reference(
        self,
        user_id,
        account_id,
        reference
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            account_id,
            "account ID"
        )

        if not isinstance(
            reference,
            CloudAccountCredentialReference
        ):
            raise CloudAccountCredentialError(
                "Invalid credential reference"
            )

        if reference.user_id != user_id:
            raise CloudAccountOwnershipError(
                "Credential ownership mismatch"
            )

        if reference.account_id != account_id:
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

        expires_at = reference.expires_at

        if expires_at is not None:

            if (
                not isinstance(expires_at, datetime)
                or expires_at.tzinfo is None
                or expires_at.utcoffset() is None
            ):
                raise CloudAccountCredentialError(
                    "Invalid expiration time"
                )

    # ======================================
    # DATABASE RECORD DECODING
    # ======================================

    def decode_account(self, row):

        if row is None:
            return None

        return CloudAccountInfo(
            account_id=row["account_id"],
            user_id=row["user_id"],
            provider_id=row["provider_id"],
            name=row["name"],
            username=row["username"],
            external_account_id=row[
                "external_account_id"
            ],
            enabled=row["enabled"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            metadata={}
        )

    def decode_reference(self, row):

        if row is None:
            return None

        return CloudAccountCredentialReference(
            credential_id=row["credential_id"],
            account_id=row["account_id"],
            user_id=row["user_id"],
            credential_type=row["credential_type"],
            version=row["version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            expires_at=row["expires_at"]
        )

    # ======================================
    # ACCOUNT REGISTRATION
    # ======================================

    async def register_account(
        self,
        user_id,
        account
    ):

        self.validate_account(
            user_id,
            account
        )

        row = await transactions.fetchrow("""
            INSERT INTO cloud_accounts (

                user_id,
                account_id,
                provider_id,
                name,
                username,
                external_account_id,
                enabled
            )

            SELECT
                $1, $2, $3, $4,
                $5, $6, $7

            FROM users

            WHERE id = $1
                AND is_active = TRUE

            RETURNING *
        """,
            user_id,
            account.account_id,
            account.provider_id,
            account.name.strip(),
            account.username,
            account.external_account_id,
            account.enabled
        )

        if row is None:
            raise CloudAccountOwnershipError(
                "User unavailable"
            )

        return self.decode_account(row)

    # ======================================
    # ACCOUNT LOOKUP
    # ======================================

    async def get_account(
        self,
        user_id,
        account_id
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            account_id,
            "account ID"
        )

        row = await transactions.fetchrow("""
            SELECT a.*

            FROM cloud_accounts a

            JOIN users u
                ON u.id = a.user_id

            WHERE a.user_id = $1
                AND a.account_id = $2
                AND u.is_active = TRUE
        """,
            user_id,
            account_id
        )

        if row is None:
            raise CloudAccountOwnershipError(
                "Cloud account unavailable"
            )

        return self.decode_account(row)

    async def list_accounts(
        self,
        user_id,
        provider_id=None,
        enabled_only=False
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_optional_text(
            provider_id,
            "provider ID"
        )

        if type(enabled_only) is not bool:
            raise CloudAccountValidationError(
                "Invalid enabled filter"
            )

        rows = await transactions.fetch("""
            SELECT a.*

            FROM cloud_accounts a

            JOIN users u
                ON u.id = a.user_id

            WHERE a.user_id = $1
                AND u.is_active = TRUE

                AND (
                    $2::text IS NULL
                    OR a.provider_id = $2
                )

                AND (
                    $3::boolean = FALSE
                    OR a.enabled = TRUE
                )

            ORDER BY
                a.created_at,
                a.account_id
        """,
            user_id,
            provider_id,
            enabled_only
        )

        return [
            self.decode_account(row)
            for row in rows
        ]

    # ======================================
    # ACCOUNT SETTINGS
    # ======================================

    async def rename_account(
        self,
        user_id,
        account_id,
        name
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            account_id,
            "account ID"
        )

        name = self.validate_name(name)

        row = await transactions.fetchrow("""
            UPDATE cloud_accounts a

            SET name = $3,
                updated_at = NOW()

            WHERE a.user_id = $1
                AND a.account_id = $2

                AND EXISTS (
                    SELECT 1
                    FROM users u
                    WHERE u.id = a.user_id
                        AND u.is_active = TRUE
                )

            RETURNING a.*
        """,
            user_id,
            account_id,
            name
        )

        if row is None:
            raise CloudAccountOwnershipError(
                "Cloud account unavailable"
            )

        return self.decode_account(row)

    async def set_enabled(
        self,
        user_id,
        account_id,
        enabled
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            account_id,
            "account ID"
        )

        if type(enabled) is not bool:
            raise CloudAccountValidationError(
                "Invalid enabled status"
            )

        row = await transactions.fetchrow("""
            UPDATE cloud_accounts a

            SET enabled = $3,
                updated_at = NOW()

            WHERE a.user_id = $1
                AND a.account_id = $2

                AND EXISTS (
                    SELECT 1
                    FROM users u
                    WHERE u.id = a.user_id
                        AND u.is_active = TRUE
                )

            RETURNING a.*
        """,
            user_id,
            account_id,
            enabled
        )

        if row is None:
            raise CloudAccountOwnershipError(
                "Cloud account unavailable"
            )

        return self.decode_account(row)

    # ======================================
    # CREDENTIAL REFERENCES
    # ======================================

    async def save_credential_reference(
        self,
        user_id,
        account_id,
        reference
    ):

        self.validate_reference(
            user_id,
            account_id,
            reference
        )

        async with transactions.transaction() as conn:

            account = await conn.fetchrow("""
                SELECT a.account_id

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

            if account is None:
                raise CloudAccountOwnershipError(
                    "Cloud account unavailable"
                )

            row = await conn.fetchrow("""
                INSERT INTO
                cloud_account_credential_refs (

                    user_id,
                    account_id,
                    credential_id,
                    credential_type,
                    version,
                    expires_at
                )

                VALUES (
                    $1, $2, $3,
                    $4, $5, $6
                )

                ON CONFLICT (
                    user_id,
                    account_id,
                    credential_type
                )

                DO UPDATE SET

                    credential_id =
                        EXCLUDED.credential_id,

                    version =
                        EXCLUDED.version,

                    expires_at =
                        EXCLUDED.expires_at,

                    updated_at = NOW()

                WHERE
                    EXCLUDED.version >
                    cloud_account_credential_refs.version

                RETURNING *
            """,
                user_id,
                account_id,
                reference.credential_id,
                reference.credential_type,
                reference.version,
                reference.expires_at
            )

            if row is None:
                raise CloudAccountCredentialError(
                    "Credential version must increase"
                )

        return self.decode_reference(row)

    async def get_credential_reference(
        self,
        user_id,
        account_id,
        credential_type
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            account_id,
            "account ID"
        )

        self.validate_identifier(
            credential_type,
            "credential type"
        )

        row = await transactions.fetchrow("""
            SELECT r.*

            FROM cloud_account_credential_refs r

            JOIN users u
                ON u.id = r.user_id

            WHERE r.user_id = $1
                AND r.account_id = $2
                AND r.credential_type = $3
                AND u.is_active = TRUE
        """,
            user_id,
            account_id,
            credential_type
        )

        if row is None:
            raise CloudAccountCredentialError(
                "Credential reference unavailable"
            )

        return self.decode_reference(row)

    async def list_credential_references(
        self,
        user_id,
        account_id
    ):

        await self.get_account(
            user_id,
            account_id
        )

        rows = await transactions.fetch("""
            SELECT r.*

            FROM cloud_account_credential_refs r

            JOIN users u
                ON u.id = r.user_id

            WHERE r.user_id = $1
                AND r.account_id = $2
                AND u.is_active = TRUE

            ORDER BY r.credential_type
        """,
            user_id,
            account_id
        )

        return [
            self.decode_reference(row)
            for row in rows
        ]

    # ======================================
    # CONFIGURATION RECOVERY
    # ======================================

    async def get_account_configuration(
        self,
        user_id,
        account_id
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            account_id,
            "account ID"
        )

        if transactions.in_transaction():

            async with transactions.connection() as conn:

                return await self._read_configuration(
                    conn,
                    user_id,
                    account_id
                )

        async with transactions.transaction(
            isolation="repeatable_read",
            readonly=True
        ) as conn:

            return await self._read_configuration(
                conn,
                user_id,
                account_id
            )

    async def _read_configuration(
        self,
        conn,
        user_id,
        account_id
    ):

        account_row = await conn.fetchrow("""
            SELECT a.*

            FROM cloud_accounts a

            JOIN users u
                ON u.id = a.user_id

            WHERE a.user_id = $1
                AND a.account_id = $2
                AND u.is_active = TRUE
        """,
            user_id,
            account_id
        )

        if account_row is None:
            raise CloudAccountOwnershipError(
                "Cloud account unavailable"
            )

        reference_rows = await conn.fetch("""
            SELECT *

            FROM cloud_account_credential_refs

            WHERE user_id = $1
                AND account_id = $2

            ORDER BY credential_type
        """,
            user_id,
            account_id
        )

        return {
            "account": self.decode_account(
                account_row
            ),

            "credential_references": [
                self.decode_reference(row)
                for row in reference_rows
            ]
        }

    # ======================================
    # USER SUMMARY
    # ======================================

    async def get_user_summary(
        self,
        user_id
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        row = await transactions.fetchrow("""
            SELECT

                COUNT(*) AS total,

                COUNT(*) FILTER (
                    WHERE a.enabled = TRUE
                ) AS enabled,

                COUNT(*) FILTER (
                    WHERE a.enabled = FALSE
                ) AS disabled,

                COUNT(
                    DISTINCT a.provider_id
                ) AS providers

            FROM cloud_accounts a

            JOIN users u
                ON u.id = a.user_id

            WHERE a.user_id = $1
                AND u.is_active = TRUE
        """, user_id)

        return {

            "registered_accounts":
                row["total"],

            "enabled_accounts":
                row["enabled"],

            "disabled_accounts":
                row["disabled"],

            "cloud_providers":
                row["providers"]
        }

    # ======================================
    # STORAGE DIAGNOSTICS
    # ======================================

    def get_capabilities(self):

        return {
            "shared_transactions": True,
            "nested_transactions": True,
            "multiple_accounts": True,
            "credential_references": True,
            "credential_version_control": True,
            "user_isolation": True
        }

    def get_storage_info(self):

        return {
            "storage_id": "postgresql",
            "storage_version": self.storage_version,
            "capabilities": self.get_capabilities()
        }


cloud_account_storage = CloudAccountStorage()
