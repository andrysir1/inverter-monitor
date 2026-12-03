import secrets

from dataclasses import replace
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from app.database import database

from app.vault.base import (
    VaultAccessError,
    VaultOwnershipError,
    VaultValidationError,
    VaultStorageError,
    VaultSecretNotFoundError
)

from app.vault.encryption import AES256GCMEncryption

from app.vault.storage import PostgreSQLVaultStorage

from app.vault.service import VaultService


# ==========================================
# VAULT SERVICE TEST
# ==========================================


class VaultServiceTest:

    EXPECTED_TESTS = 40

    def __init__(self):

        self.passed = 0
        self.failed = 0

    # ======================================
    # TEST RESULTS
    # ======================================

    def check(self, name, condition):

        if condition:

            self.passed += 1
            result = "OK"

        else:

            self.failed += 1
            result = "FAILED"

        print(
            f"VAULT SERVICE TEST | {name}: {result}",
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
                f"VAULT SERVICE TEST | {name}: FAILED "
                f"| {type(error).__name__}",
                flush=True
            )

        else:

            self.check(name, False)

    # ======================================
    # TEMPORARY TEST USERS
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
                $1, $2, $3, $4, TRUE, FALSE
            )
        """,
            user_id,
            user_id,
            f"{user_id}@example.invalid",
            "TEST_ACCOUNT_LOGIN_DISABLED"
        )

    # ======================================
    # CLEANUP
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
            "39 Test secrets removed",
            remaining_secrets == 0
        )

        self.check(
            "40 Test users removed",
            remaining_users == 0
        )

    # ======================================
    # MAIN TEST
    # ======================================

    async def run(self):

        self.passed = 0
        self.failed = 0

        suffix = uuid4().hex[:20]

        user_a = f"vsa_{suffix}"
        user_b = f"vsb_{suffix}"

        created_users = []

        storage_ready = False

        print(
            "VAULT SERVICE TEST STARTED",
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
                "VAULT SERVICE TEST ERROR "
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
                        "VAULT SERVICE CLEANUP FAILED "
                        f"| {type(error).__name__}",
                        flush=True
                    )

        successful = (
            self.failed == 0
            and self.passed == self.EXPECTED_TESTS
        )

        print(
            "VAULT SERVICE TEST SUMMARY "
            f"| Passed={self.passed} "
            f"| Failed={self.failed} "
            f"| Expected={self.EXPECTED_TESTS}",
            flush=True
        )

        print(
            "VAULT SERVICE TEST COMPLETE: "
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
            "total": self.passed + self.failed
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

        # ----------------------------------
        # TEMPORARY ENCRYPTION KEYS
        # ----------------------------------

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

        # ----------------------------------
        # TEST RESOURCE AUTHORIZATION
        # ----------------------------------

        resource_type = "cloud_account"

        resource_a = "test_account_a"
        resource_b = "test_account_b"

        owners = {
            (resource_type, resource_a): user_a,
            (resource_type, resource_b): user_b
        }

        denied_operations = set()

        authorization_calls = []

        async def authorize(
            user_id,
            resource_type,
            resource_id,
            operation
        ):

            authorization_calls.append(
                (
                    user_id,
                    resource_type,
                    resource_id,
                    operation
                )
            )

            if operation in denied_operations:

                return False

            return owners.get(
                (
                    resource_type,
                    resource_id
                )
            ) == user_id

        service = VaultService(
            encryption=encryption,
            storage=storage,
            resource_authorizer=authorize
        )

        # ==================================
        # INITIALIZATION
        # ==================================

        await self.expect_error(
            "01 Uninitialized service rejected",
            VaultStorageError,
            lambda: service.list_secret_info(
                user_a,
                resource_type,
                resource_a
            )
        )

        await service.initialize()

        self.check(
            "02 Service initialized",
            service.get_status()["initialized"] is True
        )

        await service.initialize()

        self.check(
            "03 Repeated initialization safe",
            service.get_status()["initialized"] is True
        )

        # ==================================
        # CREATE AND READ
        # ==================================

        expiration = datetime.now(
            timezone.utc
        ) + timedelta(hours=2)

        original = "Temporary test password"

        info_a = await service.create_text_secret(
            user_id=user_a,
            resource_type=resource_type,
            resource_id=resource_a,
            secret_type="password",
            value=original,
            expires_at=expiration
        )

        reference_a = info_a.reference

        self.check(
            "04 Secret created",
            reference_a.version == 1
        )

        self.check(
            "05 Correct resource ownership",
            reference_a.user_id == user_a
            and reference_a.resource_id == resource_a
            and reference_a.resource_type == resource_type
        )

        self.check(
            "06 Text secret decrypts",
            await service.read_text_secret(
                user_a,
                reference_a
            ) == original
        )

        self.check(
            "07 Binary secret decrypts",
            await service.read_secret(
                user_a,
                reference_a
            ) == original.encode("utf-8")
        )

        self.check(
            "08 Expiration preserved",
            info_a.expires_at == expiration
        )

        metadata = await service.get_secret_info(
            user_a,
            reference_a
        )

        self.check(
            "09 Metadata available",
            metadata.reference == reference_a
            and not hasattr(metadata, "ciphertext")
        )

        stored = await storage.get_encrypted_secret(
            user_a,
            reference_a
        )

        self.check(
            "10 Stored data encrypted",
            stored.ciphertext != original.encode("utf-8")
        )

        # ==================================
        # USER AND RESOURCE ISOLATION
        # ==================================

        info_b = await service.create_text_secret(
            user_id=user_b,
            resource_type=resource_type,
            resource_id=resource_b,
            secret_type="password",
            value="Temporary password B"
        )

        self.check(
            "11 Second user secret created",
            info_b.reference.user_id == user_b
        )

        await self.expect_error(
            "12 Foreign reference rejected",
            VaultOwnershipError,
            lambda: service.read_secret(
                user_b,
                reference_a
            )
        )

        await self.expect_error(
            "13 Foreign resource creation rejected",
            VaultAccessError,
            lambda: service.create_text_secret(
                user_b,
                resource_type,
                resource_a,
                "token",
                "Unauthorized test value"
            )
        )

        forged_reference = replace(
            reference_a,
            user_id=user_b
        )

        await self.expect_error(
            "14 Forged ownership rejected",
            VaultAccessError,
            lambda: service.read_secret(
                user_b,
                forged_reference
            )
        )

        await self.expect_error(
            "15 Foreign resource listing rejected",
            VaultAccessError,
            lambda: service.list_secret_info(
                user_b,
                resource_type,
                resource_a
            )
        )

        await self.expect_error(
            "16 Unknown resource rejected",
            VaultAccessError,
            lambda: service.create_text_secret(
                user_a,
                resource_type,
                "unknown_account",
                "password",
                "Temporary test value"
            )
        )

        # ==================================
        # OPERATION AUTHORIZATION
        # ==================================

        denied_operations.add("read")

        try:

            await self.expect_error(
                "17 Read permission enforced",
                VaultAccessError,
                lambda: service.read_secret(
                    user_a,
                    reference_a
                )
            )

        finally:

            denied_operations.discard("read")

        denied_operations.add("replace")

        try:

            await self.expect_error(
                "18 Replace permission enforced",
                VaultAccessError,
                lambda: service.replace_text_secret(
                    user_a,
                    reference_a,
                    "Unauthorized replacement"
                )
            )

        finally:

            denied_operations.discard("replace")

        denied_operations.add("delete")

        try:

            await self.expect_error(
                "19 Delete permission enforced",
                VaultAccessError,
                lambda: service.delete_secret(
                    user_a,
                    reference_a
                )
            )

        finally:

            denied_operations.discard("delete")

        # ==================================
        # AUTHORIZATION FAILURE
        # ==================================

        async def broken_authorizer(*args):

            raise RuntimeError(
                "Simulated authorization failure"
            )

        broken_service = VaultService(
            encryption=encryption,
            storage=storage,
            resource_authorizer=broken_authorizer
        )

        await broken_service.initialize()

        await self.expect_error(
            "20 Authorization failure denies access",
            VaultAccessError,
            lambda: broken_service.read_secret(
                user_a,
                reference_a
            )
        )

        # ==================================
        # SECRET REPLACEMENT
        # ==================================

        updated_value = "Оновлений тестовий пароль"

        updated = await service.replace_text_secret(
            user_a,
            reference_a,
            updated_value
        )

        current_reference = updated.reference

        self.check(
            "21 Secret version increased",
            current_reference.version == 2
        )

        self.check(
            "22 Secret identity preserved",
            current_reference.secret_id
            == reference_a.secret_id
        )

        self.check(
            "23 Updated Unicode secret decrypts",
            await service.read_text_secret(
                user_a,
                current_reference
            ) == updated_value
        )

        self.check(
            "24 Default expiration preserved",
            updated.expires_at == expiration
        )

        await self.expect_error(
            "25 Previous version unavailable",
            VaultSecretNotFoundError,
            lambda: service.read_secret(
                user_a,
                reference_a
            )
        )

        # ----------------------------------
        # EXPLICIT EXPIRATION REMOVAL
        # ----------------------------------

        updated_again = (
            await service.replace_text_secret(
                user_a,
                current_reference,
                updated_value,
                preserve_expiration=False
            )
        )

        current_reference = updated_again.reference

        self.check(
            "26 Explicit expiration removal",
            updated_again.expires_at is None
            and current_reference.version == 3
        )

        # ==================================
        # ENABLE AND DISABLE
        # ==================================

        disabled = await service.set_enabled(
            user_a,
            current_reference,
            False
        )

        self.check(
            "27 Secret disabled",
            disabled.enabled is False
        )

        await self.expect_error(
            "28 Disabled secret read rejected",
            VaultAccessError,
            lambda: service.read_secret(
                user_a,
                current_reference
            )
        )

        enabled = await service.set_enabled(
            user_a,
            current_reference,
            True
        )

        self.check(
            "29 Secret enabled again",
            enabled.enabled is True
        )

        self.check(
            "30 Enabled secret remains valid",
            await service.read_text_secret(
                user_a,
                current_reference
            ) == updated_value
        )

        # ==================================
        # KEY ROTATION
        # ==================================

        rotation_service = VaultService(
            encryption=rotation_encryption,
            storage=storage,
            resource_authorizer=authorize
        )

        await rotation_service.initialize()

        rotated = (
            await rotation_service
            .rotate_secret_encryption(
                user_a,
                current_reference
            )
        )

        self.check(
            "31 Encryption key rotated",
            rotated.key_id == "test_key_b"
        )

        self.check(
            "32 Rotation preserves reference",
            rotated.reference == current_reference
        )

        self.check(
            "33 Rotated secret decrypts",
            await rotation_service.read_text_secret(
                user_a,
                current_reference
            ) == updated_value
        )

        # ==================================
        # MULTIPLE SECRET TYPES
        # ==================================

        token_info = (
            await rotation_service.create_text_secret(
                user_a,
                resource_type,
                resource_a,
                "token",
                "Temporary test token"
            )
        )

        records = await rotation_service.list_secret_info(
            user_a,
            resource_type,
            resource_a
        )

        self.check(
            "34 Resource supports multiple secret types",
            len(records) == 2
            and {
                item.reference.secret_type
                for item in records
            } == {"password", "token"}
            and token_info.reference.secret_type == "token"
        )

        # ==================================
        # INPUT VALIDATION
        # ==================================

        await self.expect_error(
            "35 Empty text secret rejected",
            VaultValidationError,
            lambda: rotation_service.create_text_secret(
                user_a,
                resource_type,
                resource_a,
                "api_key",
                ""
            )
        )

        # ==================================
        # DELETE SECRET
        # ==================================

        deleted = await rotation_service.delete_secret(
            user_a,
            current_reference
        )

        self.check(
            "36 Secret deleted",
            deleted is True
        )

        await self.expect_error(
            "37 Deleted secret unavailable",
            VaultSecretNotFoundError,
            lambda: rotation_service.read_secret(
                user_a,
                current_reference
            )
        )

        # ==================================
        # FINAL ISOLATION CHECK
        # ==================================

        remaining_token = (
            await rotation_service.read_text_secret(
                user_a,
                token_info.reference
            )
        )

        remaining_user_b = (
            await rotation_service.read_text_secret(
                user_b,
                info_b.reference
            )
        )

        self.check(
            "38 Other secrets remain unaffected",
            remaining_token == "Temporary test token"
            and remaining_user_b == "Temporary password B"
            and (
                user_a,
                resource_type,
                resource_a,
                "delete"
            ) in authorization_calls
        )


vault_service_test = VaultServiceTest()
