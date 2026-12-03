import asyncio
import secrets

from uuid import uuid4
from unittest.mock import patch

from app.core.transactions import transactions

from app.cloud_accounts.service import (
    CloudAccountService
)

from app.cloud_accounts.storage import (
    cloud_account_storage
)

from app.cloud_accounts.base import (
    CloudAccountCredentialError
)

from app.vault.encryption import (
    AES256GCMEncryption
)


# ==========================================
# INTEGRATION TEST EXCEPTION
# ==========================================


class ForcedStorageError(Exception):
    pass


# ==========================================
# CLOUD ACCOUNT SERVICE TESTS
# ==========================================


class CloudAccountsServiceTest:

    test_id = "cloud_accounts_service"
    test_version = "1.0.0"

    EXPECTED_TESTS = 41

    def __init__(self):

        self.passed = 0
        self.failed = 0
        self.total = 0

        self.created_users = []

        self.service = None

        self._run_lock = asyncio.Lock()

    # ======================================
    # TEST REPORTING
    # ======================================

    def check(self, condition, name):

        self.total += 1

        if condition:

            self.passed += 1

            print(
                f"[PASS {self.total:02d}] {name}",
                flush=True
            )

        else:

            self.failed += 1

            print(
                f"[FAIL {self.total:02d}] {name}",
                flush=True
            )

    async def expect_error(
        self,
        operation,
        expected_error,
        name
    ):

        rejected = False

        try:

            await operation()

        except expected_error:

            rejected = True

        self.check(
            rejected,
            name
        )

    # ======================================
    # TEST USER CREATION
    # ======================================

    async def create_user(self):

        user_id = (
            "cst_" + uuid4().hex[:20]
        )

        async with transactions.transaction():

            await transactions.execute("""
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
                user_id + "@example.invalid",
                "TEST_ACCOUNT_LOGIN_DISABLED"
            )

            await transactions.execute("""
                INSERT INTO user_settings (
                    user_id
                )
                VALUES ($1)
            """, user_id)

        self.created_users.append(
            user_id
        )

        return user_id

    # ======================================
    # DATABASE INSPECTION
    # ======================================

    async def count_accounts(self, user_id):

        return await transactions.fetchval("""
            SELECT COUNT(*)
            FROM cloud_accounts
            WHERE user_id = $1
        """, user_id)

    async def count_secrets(self, user_id):

        return await transactions.fetchval("""
            SELECT COUNT(*)
            FROM vault_secrets
            WHERE user_id = $1
        """, user_id)

    async def count_references(self, user_id):

        return await transactions.fetchval("""
            SELECT COUNT(*)
            FROM cloud_account_credential_refs
            WHERE user_id = $1
        """, user_id)

    async def get_secret_row(
        self,
        user_id,
        secret_id
    ):

        return await transactions.fetchrow("""
            SELECT
                secret_id,
                resource_type,
                resource_id,
                secret_type,
                version,
                ciphertext,
                nonce,
                key_id

            FROM vault_secrets

            WHERE user_id = $1
                AND secret_id = $2
        """,
            user_id,
            secret_id
        )

    # ======================================
    # INITIALIZATION
    # ======================================

    async def initialize_service(self):

        encryption = AES256GCMEncryption(
            keys={
                "integration_test_key":
                    secrets.token_bytes(32)
            },
            active_key_id=(
                "integration_test_key"
            )
        )

        self.service = CloudAccountService(
            encryption=encryption
        )

        await self.service.initialize()

        self.check(
            self.service.get_status()[
                "initialized"
            ] is True,
            "Service initialized"
        )

        await self.service.initialize()

        self.check(
            self.service.get_status()[
                "initialized"
            ] is True,
            "Repeated initialization successful"
        )

    # ======================================
    # ACCOUNT REGISTRATION
    # ======================================

    async def test_registration(self):

        result = (
            await self.service.register_account(
                user_id=self.user_a,
                provider_id="dessmonitor",
                name="Test inverter cloud",
                username="test_cloud_user",
                credentials={
                    "password": "test_password_v1",
                    "token": "test_token_v1"
                }
            )
        )

        account = result["account"]

        references = result[
            "credential_references"
        ]

        self.account_a = account.account_id

        self.password_reference = next(
            item
            for item in references
            if item.credential_type == "password"
        )

        self.check(
            account.user_id == self.user_a,
            "Account ownership preserved"
        )

        self.check(
            account.provider_id == "dessmonitor",
            "Provider identity preserved"
        )

        self.check(
            len(references) == 2,
            "Two credential references created"
        )

        self.check(
            await self.count_accounts(
                self.user_a
            ) == 1,
            "Account persisted"
        )

        self.check(
            await self.count_secrets(
                self.user_a
            ) == 2,
            "Two encrypted secrets persisted"
        )

        self.check(
            await self.count_references(
                self.user_a
            ) == 2,
            "Two credential references persisted"
        )

    # ======================================
    # ENCRYPTED STORAGE
    # ======================================

    async def test_encryption(self):

        reference = self.password_reference

        row = await self.get_secret_row(
            self.user_a,
            reference.credential_id
        )

        self.check(
            row is not None,
            "Encrypted secret found"
        )

        self.check(
            row["resource_type"] == "cloud_account"
            and row["resource_id"] == self.account_a,
            "Secret linked to correct resource"
        )

        self.check(
            b"test_password_v1"
                not in bytes(row["ciphertext"]),
            "Plaintext absent from ciphertext"
        )

        self.check(
            len(row["nonce"]) == 12,
            "AES-GCM nonce length correct"
        )

        self.check(
            row["version"] == reference.version,
            "Vault and reference versions match"
        )

        value = await self.service.read_credential(
            self.user_a,
            self.account_a,
            "password"
        )

        self.check(
            value == "test_password_v1",
            "Credential decrypted correctly"
        )

    # ======================================
    # USER ISOLATION
    # ======================================

    async def test_user_isolation(self):

        result = (
            await self.service.register_account(
                user_id=self.user_b,
                provider_id="test_provider",
                name="Second user cloud",
                credentials={
                    "password": "second_user_password"
                }
            )
        )

        self.account_b = (
            result["account"].account_id
        )

        accounts_a = (
            await self.service.list_accounts(
                self.user_a
            )
        )

        self.check(
            len(accounts_a) == 1
            and accounts_a[0].account_id
                == self.account_a,
            "First user sees only own account"
        )

        accounts_b = (
            await self.service.list_accounts(
                self.user_b
            )
        )

        self.check(
            len(accounts_b) == 1
            and accounts_b[0].account_id
                == self.account_b,
            "Second user sees only own account"
        )

        await self.expect_error(
            lambda: self.service.read_credential(
                self.user_b,
                self.account_a,
                "password"
            ),
            PermissionErrorTypes,
            "Foreign credential read rejected"
        )

        await self.expect_error(
            lambda: self.service.replace_credential(
                self.user_b,
                self.account_a,
                "password",
                "unauthorized_change"
            ),
            PermissionErrorTypes,
            "Foreign credential replacement rejected"
        )

        self.check(
            await self.service.read_credential(
                self.user_a,
                self.account_a,
                "password"
            ) == "test_password_v1",
            "Foreign operation did not modify secret"
        )

    # ======================================
    # CREDENTIAL REPLACEMENT
    # ======================================

    async def test_replacement(self):

        reference = (
            await self.service.replace_credential(
                self.user_a,
                self.account_a,
                "password",
                "test_password_v2",
                expected_version=1
            )
        )

        self.check(
            reference.version == 2,
            "Credential version increased"
        )

        self.check(
            reference.credential_id
                == self.password_reference.credential_id,
            "Credential identity preserved"
        )

        self.check(
            await self.service.read_credential(
                self.user_a,
                self.account_a,
                "password"
            ) == "test_password_v2",
            "Updated credential readable"
        )

        row = await self.get_secret_row(
            self.user_a,
            reference.credential_id
        )

        self.check(
            row["version"] == 2,
            "Encrypted storage version updated"
        )

        await self.expect_error(
            lambda: self.service.replace_credential(
                self.user_a,
                self.account_a,
                "password",
                "stale_password",
                expected_version=1
            ),
            CloudAccountCredentialError,
            "Stale credential version rejected"
        )

    # ======================================
    # ADDITIONAL CREDENTIAL
    # ======================================

    async def test_add_credential(self):

        reference = (
            await self.service.add_credential(
                self.user_a,
                self.account_a,
                "refresh_token",
                "test_refresh_token"
            )
        )

        self.check(
            reference.version == 1,
            "Additional credential created"
        )

        self.check(
            await self.service.read_credential(
                self.user_a,
                self.account_a,
                "refresh_token"
            ) == "test_refresh_token",
            "Additional credential readable"
        )

        await self.expect_error(
            lambda: self.service.add_credential(
                self.user_a,
                self.account_a,
                "refresh_token",
                "duplicate_token"
            ),
            CloudAccountCredentialError,
            "Duplicate credential rejected"
        )

    # ======================================
    # ACCOUNT STATUS
    # ======================================

    async def test_account_status(self):

        await self.service.set_enabled(
            self.user_a,
            self.account_a,
            False
        )

        account = await self.service.get_account(
            self.user_a,
            self.account_a
        )

        self.check(
            account.enabled is False,
            "Account disabled"
        )

        await self.expect_error(
            lambda: self.service.read_credential(
                self.user_a,
                self.account_a,
                "password"
            ),
            CloudAccountCredentialError,
            "Disabled account secret access blocked"
        )

        await self.service.set_enabled(
            self.user_a,
            self.account_a,
            True
        )

        self.check(
            await self.service.read_credential(
                self.user_a,
                self.account_a,
                "password"
            ) == "test_password_v2",
            "Credential accessible after enabling"
        )

    # ======================================
    # FORCED STORAGE FAILURE
    # ======================================

    async def fail_reference_save(
        self,
        *args,
        **kwargs
    ):

        raise ForcedStorageError(
            "Intentional integration test failure"
        )

    # ======================================
    # ATOMIC REGISTRATION ROLLBACK
    # ======================================

    async def test_registration_rollback(self):

        before_accounts = (
            await self.count_accounts(
                self.user_a
            )
        )

        before_secrets = (
            await self.count_secrets(
                self.user_a
            )
        )

        before_references = (
            await self.count_references(
                self.user_a
            )
        )

        with patch.object(
            cloud_account_storage,
            "save_credential_reference",
            new=self.fail_reference_save
        ):

            await self.expect_error(
                lambda: self.service.register_account(
                    user_id=self.user_a,
                    provider_id="test_provider",
                    name="Rollback account",
                    credentials={
                        "password": "rollback_password"
                    }
                ),
                ForcedStorageError,
                "Registration failure propagated"
            )

        self.check(
            await self.count_accounts(
                self.user_a
            ) == before_accounts,
            "Failed registration account rolled back"
        )

        self.check(
            await self.count_secrets(
                self.user_a
            ) == before_secrets,
            "Failed registration secret rolled back"
        )

        self.check(
            await self.count_references(
                self.user_a
            ) == before_references,
            "Failed registration references unchanged"
        )

    # ======================================
    # ATOMIC REPLACEMENT ROLLBACK
    # ======================================

    async def test_replacement_rollback(self):

        with patch.object(
            cloud_account_storage,
            "save_credential_reference",
            new=self.fail_reference_save
        ):

            await self.expect_error(
                lambda: self.service.replace_credential(
                    self.user_a,
                    self.account_a,
                    "password",
                    "rollback_password",
                    expected_version=2
                ),
                ForcedStorageError,
                "Replacement failure propagated"
            )

        self.check(
            await self.service.read_credential(
                self.user_a,
                self.account_a,
                "password"
            ) == "test_password_v2",
            "Previous credential preserved after rollback"
        )

        row = await self.get_secret_row(
            self.user_a,
            self.password_reference.credential_id
        )

        self.check(
            row["version"] == 2,
            "Vault version restored after rollback"
        )

    # ======================================
    # PARALLEL CREDENTIAL REPLACEMENT
    # ======================================

    async def test_parallel(self):

        async def worker(value):

            try:

                reference = (
                    await self.service
                    .replace_credential(
                        self.user_a,
                        self.account_a,
                        "password",
                        value,
                        expected_version=2
                    )
                )

                return (
                    "success",
                    reference.version,
                    value
                )

            except CloudAccountCredentialError:

                return (
                    "rejected",
                    None,
                    None
                )

        results = await asyncio.wait_for(
            asyncio.gather(
                worker("parallel_password_a"),
                worker("parallel_password_b")
            ),
            timeout=60
        )

        successful = [
            item
            for item in results
            if item[0] == "success"
        ]

        rejected = [
            item
            for item in results
            if item[0] == "rejected"
        ]

        self.check(
            len(successful) == 1
            and len(rejected) == 1,
            "Only one concurrent replacement accepted"
        )

        current = await self.service.read_credential(
            self.user_a,
            self.account_a,
            "password"
        )

        self.check(
            len(successful) == 1
            and successful[0][1] == 3
            and current == successful[0][2],
            "Concurrent replacement result consistent"
        )

    # ======================================
    # FINAL VERIFICATION
    # ======================================

    async def test_final(self):

        self.check(
            await self.service.read_credential(
                self.user_b,
                self.account_b,
                "password"
            ) == "second_user_password",
            "Second user credentials unaffected"
        )

    # ======================================
    # CLEANUP
    # ======================================

    async def cleanup(self):

        async with transactions.transaction():

            for user_id in self.created_users:

                await transactions.execute("""
                    DELETE FROM
                        cloud_account_credential_refs
                    WHERE user_id = $1
                """, user_id)

                await transactions.execute("""
                    DELETE FROM vault_secrets
                    WHERE user_id = $1
                """, user_id)

                await transactions.execute("""
                    DELETE FROM cloud_accounts
                    WHERE user_id = $1
                """, user_id)

                await transactions.execute("""
                    DELETE FROM user_settings
                    WHERE user_id = $1
                """, user_id)

                await transactions.execute("""
                    DELETE FROM users
                    WHERE id = $1
                """, user_id)

        remaining = 0

        for user_id in self.created_users:

            remaining += (
                await self.count_accounts(
                    user_id
                )
            )

            remaining += (
                await self.count_secrets(
                    user_id
                )
            )

            remaining += (
                await self.count_references(
                    user_id
                )
            )

            remaining += (
                await transactions.fetchval("""
                    SELECT COUNT(*)
                    FROM users
                    WHERE id = $1
                """, user_id)
            )

            remaining += (
                await transactions.fetchval("""
                    SELECT COUNT(*)
                    FROM user_settings
                    WHERE user_id = $1
                """, user_id)
            )

        self.check(
            len(self.created_users) == 2
            and remaining == 0,
            "All test records removed"
        )

    # ======================================
    # RUN TEST SUITE
    # ======================================

    async def run(self):

        async with self._run_lock:

            self.passed = 0
            self.failed = 0
            self.total = 0

            self.created_users = []

            self.service = None

            print(
                "\nCLOUD ACCOUNT SERVICE TESTS STARTED",
                flush=True
            )

            try:

                if transactions.in_transaction():

                    raise RuntimeError(
                        "Run outside active transaction"
                    )

                await self.initialize_service()

                self.user_a = (
                    await self.create_user()
                )

                self.user_b = (
                    await self.create_user()
                )

                await self.test_registration()

                await self.test_encryption()

                await self.test_user_isolation()

                await self.test_replacement()

                await self.test_add_credential()

                await self.test_account_status()

                await self.test_registration_rollback()

                await self.test_replacement_rollback()

                await self.test_parallel()

                await self.test_final()

            except Exception as error:

                self.check(
                    False,
                    "Unexpected error: "
                    + type(error).__name__
                )

            finally:

                try:

                    await self.cleanup()

                except Exception as error:

                    self.check(
                        False,
                        "Cleanup failed: "
                        + type(error).__name__
                    )

                self.service = None

            successful = (
                self.failed == 0
                and self.passed
                    == self.EXPECTED_TESTS
                and self.total
                    == self.EXPECTED_TESTS
            )

            print(
                "\nCLOUD ACCOUNT SERVICE TESTS SUMMARY",
                flush=True
            )

            print(
                f"Passed: {self.passed}",
                flush=True
            )

            print(
                f"Failed: {self.failed}",
                flush=True
            )

            print(
                f"Total: {self.total}",
                flush=True
            )

            print(
                f"Expected: {self.EXPECTED_TESTS}",
                flush=True
            )

            print(
                "Result: "
                + (
                    "SUCCESS"
                    if successful
                    else "FAILED"
                ),
                flush=True
            )

            return {
                "successful": successful,
                "passed": self.passed,
                "failed": self.failed,
                "total": self.total
            }


# ==========================================
# EXPECTED ACCESS ERRORS
# ==========================================


from app.cloud_accounts.base import (
    CloudAccountOwnershipError
)

from app.vault.base import (
    VaultOwnershipError,
    VaultAccessError
)


PermissionErrorTypes = (
    CloudAccountOwnershipError,
    VaultOwnershipError,
    VaultAccessError
)


# ==========================================
# GLOBAL TEST INSTANCE
# ==========================================


cloud_accounts_service_test = (
    CloudAccountsServiceTest()
)
