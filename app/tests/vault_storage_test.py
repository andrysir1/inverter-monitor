import asyncio
import secrets

from dataclasses import replace
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from app.database import database

from app.vault.base import (
    SecretReference,
    VaultOwnershipError,
    VaultValidationError,
    VaultSecretNotFoundError,
    VaultVersionError,
    VaultKeyError,
    VaultAccessError,
    VaultExpiredError
)

from app.vault.encryption import (
    AES256GCMEncryption
)

from app.vault.storage import (
    PostgreSQLVaultStorage
)


# ==========================================
# VAULT STORAGE TEST
# ==========================================


class VaultStorageTest:

    def __init__(self):

        self.passed = 0
        self.failed = 0

    # ======================================
    # TEST RESULTS
    # ======================================

    def check(self, name, condition):

        if condition:

            self.passed += 1

            print(
                f"VAULT STORAGE TEST | {name}: OK",
                flush=True
            )

        else:

            self.failed += 1

            print(
                f"VAULT STORAGE TEST | {name}: FAILED",
                flush=True
            )

    async def expect_error(
        self,
        name,
        expected_error,
        operation
    ):

        try:

            await operation()

        except expected_error:

            self.check(name, True)

        except Exception as error:

            self.failed += 1

            print(
                f"VAULT STORAGE TEST | {name}: FAILED "
                f"| {type(error).__name__}",
                flush=True
            )

        else:

            self.check(name, False)

    # ======================================
    # TEST USER CREATION
    # ======================================

    async def create_test_user(self, user_id):

        await database.pool.execute("""
            INSERT INTO users (

                id,
                username,
                email,
                password_hash,
                is_active,
                email_verified

            )

            VALUES (
                $1,
                $2,
                $3,
                $4,
                TRUE,
                FALSE
            )
        """,

            user_id,

            user_id,

            f"{user_id}@example.invalid",

            "TEST_ACCOUNT_LOGIN_DISABLED"
        )

    # ======================================
    # TEST DATA CLEANUP
    # ======================================

    async def cleanup(self, user_ids):

        async with database.pool.acquire() as conn:

            async with conn.transaction():

                await conn.execute("""
                    DELETE FROM vault_secrets

                    WHERE user_id = ANY($1::TEXT[])
                """, user_ids)

                await conn.execute("""
                    DELETE FROM user_settings

                    WHERE user_id = ANY($1::TEXT[])
                """, user_ids)

                await conn.execute("""
                    DELETE FROM users

                    WHERE id = ANY($1::TEXT[])
                """, user_ids)

        remaining_secrets = (
            await database.pool.fetchval("""
                SELECT COUNT(*)

                FROM vault_secrets

                WHERE user_id = ANY($1::TEXT[])
            """, user_ids)
        )

        remaining_users = (
            await database.pool.fetchval("""
                SELECT COUNT(*)

                FROM users

                WHERE id = ANY($1::TEXT[])
            """, user_ids)
        )

        self.check(

            "Test secrets removed",

            remaining_secrets == 0
        )

        self.check(

            "Test users removed",

            remaining_users == 0
        )

    # ======================================
    # CREATE TEST REFERENCE
    # ======================================

    def create_reference(
        self,
        user_id,
        resource_id,
        secret_type="password"
    ):

        return SecretReference(

            secret_id=uuid4().hex,

            user_id=user_id,

            resource_type="cloud_account",

            resource_id=resource_id,

            secret_type=secret_type,

            version=1
        )

    # ======================================
    # MAIN TEST
    # ======================================

    async def run(self):

        self.passed = 0
        self.failed = 0

        suffix = uuid4().hex[:20]

        user_a = f"vta_{suffix}"
        user_b = f"vtb_{suffix}"

        created_users = []

        storage_ready = False

        print(
            "VAULT STORAGE TEST STARTED",
            flush=True
        )

        try:

            if database.pool is None:

                raise RuntimeError(
                    "Database not connected"
                )

            storage = PostgreSQLVaultStorage()

            await storage.initialize()

            storage_ready = True

            await self.create_test_user(user_a)

            created_users.append(user_a)

            await self.create_test_user(user_b)

            created_users.append(user_b)

            await self.run_checks(

                storage,

                user_a,

                user_b
            )

        except Exception as error:

            self.failed += 1

            print(
                "VAULT STORAGE TEST ERROR "
                f"| {type(error).__name__}",
                flush=True
            )

        finally:

            if storage_ready and created_users:

                try:

                    await self.cleanup(
                        created_users
                    )

                except Exception as error:

                    self.failed += 1

                    print(
                        "VAULT STORAGE CLEANUP FAILED "
                        f"| {type(error).__name__}",
                        flush=True
                    )

        successful = (
            self.failed == 0
            and self.passed == 50
        )

        print(
            "VAULT STORAGE TEST SUMMARY "
            f"| Passed={self.passed} "
            f"| Failed={self.failed}",
            flush=True
        )

        print(

            "VAULT STORAGE TEST COMPLETE: "

            + (
                "ALL PASSED"
                if successful
                else "FAILED"
            ),

            flush=True
        )

        return {

            "successful": successful,

            "passed": self.passed,

            "failed": self.failed,

            "total": (
                self.passed + self.failed
            )
        }

    # ======================================
    # TEST SCENARIOS
    # ======================================

    async def run_checks(
        self,
        storage,
        user_a,
        user_b
    ):

        key_a = secrets.token_bytes(32)
        key_b = secrets.token_bytes(32)

        encryption = AES256GCMEncryption(

            keys={
                "test_key_a": key_a
            },

            active_key_id="test_key_a"
        )

        rotation_encryption = AES256GCMEncryption(

            keys={
                "test_key_a": key_a,
                "test_key_b": key_b
            },

            active_key_id="test_key_b"
        )

        reference_a = self.create_reference(

            user_a,

            "test_account"
        )

        reference_b = self.create_reference(

            user_b,

            "test_account"
        )

        plaintext_a = b"Temporary secret A"
        plaintext_b = b"Temporary secret B"

        encrypted_a = encryption.encrypt(

            reference_a,

            plaintext_a
        )

        encrypted_b = encryption.encrypt(

            reference_b,

            plaintext_b
        )

        expiration = datetime.now(
            timezone.utc
        ) + timedelta(hours=1)

        # ==================================
        # CREATE AND READ
        # ==================================

        info_a = await storage.create_secret(

            user_a,

            encrypted_a,

            expiration
        )

        self.check(

            "01 Secret created",

            info_a.reference == reference_a
        )

        self.check(

            "02 Initial version",

            info_a.reference.version == 1
        )

        self.check(

            "03 Secret enabled",

            info_a.enabled is True
        )

        self.check(

            "04 Expiration preserved",

            info_a.expires_at == expiration
        )

        self.check(

            "05 Encryption key preserved",

            info_a.key_id == "test_key_a"
        )

        stored_a = (
            await storage.get_encrypted_secret(

                user_a,

                reference_a
            )
        )

        self.check(

            "06 Ciphertext preserved",

            stored_a.ciphertext
            == encrypted_a.ciphertext
        )

        self.check(

            "07 Nonce preserved",

            stored_a.nonce == encrypted_a.nonce
        )

        self.check(

            "08 Stored secret decrypts",

            encryption.decrypt(
                stored_a,
                reference_a
            ) == plaintext_a
        )

        metadata = await storage.get_secret_info(

            user_a,

            reference_a
        )

        self.check(

            "09 Metadata available",

            metadata.reference == reference_a
        )

        self.check(

            "10 Metadata contains no ciphertext",

            not hasattr(metadata, "ciphertext")
        )

        # ==================================
        # USER ISOLATION
        # ==================================

        info_b = await storage.create_secret(

            user_b,

            encrypted_b
        )

        self.check(

            "11 Second user secret created",

            info_b.reference == reference_b
        )

        await self.expect_error(

            "12 Foreign secret read rejected",

            VaultOwnershipError,

            lambda: storage.get_encrypted_secret(
                user_b,
                reference_a
            )
        )

        await self.expect_error(

            "13 Foreign metadata rejected",

            VaultOwnershipError,

            lambda: storage.get_secret_info(
                user_b,
                reference_a
            )
        )

        await self.expect_error(

            "14 Foreign secret creation rejected",

            VaultOwnershipError,

            lambda: storage.create_secret(
                user_b,
                encrypted_a
            )
        )

        forged_reference = replace(

            reference_a,

            user_id=user_b
        )

        await self.expect_error(

            "15 Forged ownership rejected",

            VaultSecretNotFoundError,

            lambda: storage.get_encrypted_secret(
                user_b,
                forged_reference
            )
        )

        forged_resource = replace(

            reference_a,

            resource_id="wrong_account"
        )

        await self.expect_error(

            "16 Wrong resource rejected",

            VaultSecretNotFoundError,

            lambda: storage.get_secret_info(
                user_a,
                forged_resource
            )
        )

        records_a = await storage.list_secret_info(

            user_a,

            "cloud_account",

            "test_account"
        )

        self.check(

            "17 User A list isolated",

            len(records_a) == 1

            and records_a[0].reference
            == reference_a
        )

        records_b = await storage.list_secret_info(

            user_b,

            "cloud_account",

            "test_account"
        )

        self.check(

            "18 User B list isolated",

            len(records_b) == 1

            and records_b[0].reference
            == reference_b
        )

        # ==================================
        # VERSION CONTROL
        # ==================================

        next_reference = replace(

            reference_a,

            version=2
        )

        new_plaintext = b"Updated temporary secret"

        replacement = encryption.encrypt(

            next_reference,

            new_plaintext
        )

        updated = await storage.replace_secret(

            user_a,

            reference_a,

            replacement,

            expiration
        )

        self.check(

            "19 Secret version increased",

            updated.reference.version == 2
        )

        self.check(

            "20 Secret ID preserved",

            updated.reference.secret_id
            == reference_a.secret_id
        )

        await self.expect_error(

            "21 Old version unavailable",

            VaultSecretNotFoundError,

            lambda: storage.get_encrypted_secret(
                user_a,
                reference_a
            )
        )

        updated_encrypted = (
            await storage.get_encrypted_secret(

                user_a,

                next_reference
            )
        )

        self.check(

            "22 Updated secret decrypts",

            encryption.decrypt(
                updated_encrypted,
                next_reference
            ) == new_plaintext
        )

        await self.expect_error(

            "23 Stale replacement rejected",

            VaultVersionError,

            lambda: storage.replace_secret(
                user_a,
                reference_a,
                replacement,
                expiration
            )
        )

        skipped_reference = replace(

            next_reference,

            version=4
        )

        skipped_replacement = encryption.encrypt(

            skipped_reference,

            b"Skipped version"
        )

        await self.expect_error(

            "24 Version skipping rejected",

            VaultVersionError,

            lambda: storage.replace_secret(
                user_a,
                next_reference,
                skipped_replacement,
                expiration
            )
        )

        # ==================================
        # CONCURRENT REPLACEMENT
        # ==================================

        concurrent_reference = replace(

            next_reference,

            version=3
        )

        concurrent_a = encryption.encrypt(

            concurrent_reference,

            b"Concurrent replacement A"
        )

        concurrent_b = encryption.encrypt(

            concurrent_reference,

            b"Concurrent replacement B"
        )

        results = await asyncio.gather(

            storage.replace_secret(

                user_a,

                next_reference,

                concurrent_a,

                expiration
            ),

            storage.replace_secret(

                user_a,

                next_reference,

                concurrent_b,

                expiration
            ),

            return_exceptions=True
        )

        successes = [

            result

            for result in results

            if not isinstance(
                result,
                BaseException
            )
        ]

        conflicts = [

            result

            for result in results

            if isinstance(
                result,
                VaultVersionError
            )
        ]

        self.check(

            "25 Only one concurrent update succeeds",

            len(successes) == 1
        )

        self.check(

            "26 Concurrent conflict detected",

            len(conflicts) == 1
        )

        current_reference = concurrent_reference

        current_info = await storage.get_secret_info(

            user_a,

            current_reference
        )

        self.check(

            "27 Final version correct",

            current_info.reference.version == 3
        )

        current_encrypted = (
            await storage.get_encrypted_secret(

                user_a,

                current_reference
            )
        )

        current_plaintext = encryption.decrypt(

            current_encrypted,

            current_reference
        )

        self.check(

            "28 Concurrent secret remains valid",

            current_plaintext in (

                b"Concurrent replacement A",

                b"Concurrent replacement B"
            )
        )

        # ==================================
        # ENABLE AND DISABLE
        # ==================================

        disabled = await storage.set_enabled(

            user_a,

            current_reference,

            False
        )

        self.check(

            "29 Secret disabled",

            disabled.enabled is False
        )

        await self.expect_error(

            "30 Disabled secret cannot be read",

            VaultAccessError,

            lambda: storage.get_encrypted_secret(
                user_a,
                current_reference
            )
        )

        disabled_metadata = (
            await storage.get_secret_info(

                user_a,

                current_reference
            )
        )

        self.check(

            "31 Disabled metadata available",

            disabled_metadata.enabled is False
        )

        enabled = await storage.set_enabled(

            user_a,

            current_reference,

            True
        )

        self.check(

            "32 Secret enabled again",

            enabled.enabled is True
        )

        enabled_encrypted = (
            await storage.get_encrypted_secret(

                user_a,

                current_reference
            )
        )

        self.check(

            "33 Enabled secret decrypts",

            encryption.decrypt(

                enabled_encrypted,

                current_reference

            ) == current_plaintext
        )

        await self.expect_error(

            "34 Foreign status change rejected",

            VaultOwnershipError,

            lambda: storage.set_enabled(
                user_b,
                current_reference,
                False
            )
        )

        # ==================================
        # EXPIRATION
        # ==================================

        expired_reference = self.create_reference(

            user_a,

            "test_expired_account"
        )

        expired_encrypted = encryption.encrypt(

            expired_reference,

            b"Temporary expiration test"
        )

        past = datetime.now(
            timezone.utc
        ) - timedelta(hours=1)

        await self.expect_error(

            "35 Past expiration rejected",

            VaultValidationError,

            lambda: storage.create_secret(
                user_a,
                expired_encrypted,
                past
            )
        )

        await storage.create_secret(

            user_a,

            expired_encrypted,

            expiration
        )

        # Simulate expiration without waiting.
        # Only the exact test record is modified.

        await database.pool.execute("""
            UPDATE vault_secrets

            SET expires_at = $3

            WHERE user_id = $1
                AND secret_id = $2
        """,

            user_a,

            expired_reference.secret_id,

            past
        )

        await self.expect_error(

            "36 Expired secret cannot be read",

            VaultExpiredError,

            lambda: storage.get_encrypted_secret(
                user_a,
                expired_reference
            )
        )

        expired_info = await storage.get_secret_info(

            user_a,

            expired_reference
        )

        self.check(

            "37 Expired metadata available",

            expired_info.expires_at == past
        )

        # ==================================
        # KEY ROTATION
        # ==================================

        before_rotation = (
            await storage.get_encrypted_secret(

                user_a,

                current_reference
            )
        )

        rotated = rotation_encryption.reencrypt(

            before_rotation,

            current_reference
        )

        rotated_info = await storage.rotate_encryption(

            user_a,

            current_reference,

            "test_key_a",

            rotated
        )

        self.check(

            "38 Encryption key changed",

            rotated_info.key_id == "test_key_b"
        )

        self.check(

            "39 Rotation preserves version",

            rotated_info.reference.version == 3
        )

        self.check(

            "40 Rotation preserves expiration",

            rotated_info.expires_at == expiration
        )

        rotated_stored = (
            await storage.get_encrypted_secret(

                user_a,

                current_reference
            )
        )

        self.check(

            "41 Rotated secret decrypts",

            rotation_encryption.decrypt(

                rotated_stored,

                current_reference

            ) == current_plaintext
        )

        await self.expect_error(

            "42 Stale key rotation rejected",

            VaultKeyError,

            lambda: storage.rotate_encryption(

                user_a,

                current_reference,

                "test_key_a",

                rotated
            )
        )

        # ==================================
        # MULTIPLE SECRET TYPES
        # ==================================

        token_reference = self.create_reference(

            user_a,

            "test_account",

            "token"
        )

        token_encrypted = rotation_encryption.encrypt(

            token_reference,

            b"Temporary test token"
        )

        await storage.create_secret(

            user_a,

            token_encrypted
        )

        records = await storage.list_secret_info(

            user_a,

            "cloud_account",

            "test_account"
        )

        self.check(

            "43 Multiple secret types supported",

            len(records) == 2
        )

        self.check(

            "44 Secret types correctly isolated",

            {
                item.reference.secret_type
                for item in records
            } == {"password", "token"}
        )

        # ==================================
        # SECRET DELETION
        # ==================================

        await self.expect_error(

            "45 Foreign deletion rejected",

            VaultOwnershipError,

            lambda: storage.delete_secret(
                user_b,
                current_reference
            )
        )

        deleted = await storage.delete_secret(

            user_a,

            current_reference
        )

        self.check(

            "46 Secret deleted",

            deleted is True
        )

        await self.expect_error(

            "47 Deleted secret unavailable",

            VaultSecretNotFoundError,

            lambda: storage.get_encrypted_secret(
                user_a,
                current_reference
            )
        )

        remaining_b = (
            await storage.get_encrypted_secret(

                user_b,

                reference_b
            )
        )

        self.check(

            "48 Other user secret unaffected",

            encryption.decrypt(

                remaining_b,

                reference_b

            ) == plaintext_b
        )


vault_storage_test = VaultStorageTest()
