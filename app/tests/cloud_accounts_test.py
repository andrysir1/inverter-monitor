from dataclasses import replace
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from app.database import database

from app.cloud_accounts.base import (
    CloudAccountInfo,
    CloudAccountCredentialReference,
    CloudAccountError
)

from app.cloud_accounts.storage import (
    CloudAccountStorage
)


class CloudAccountsTest:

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
            f"CLOUD ACCOUNTS TEST | {name}: {result}",
            flush=True
        )

    async def expect_error(self, name, operation):

        try:
            await operation()

        except CloudAccountError:
            self.check(name, True)

        except Exception as error:
            self.failed += 1

            print(
                f"CLOUD ACCOUNTS TEST | {name}: FAILED "
                f"| {type(error).__name__}",
                flush=True
            )

        else:
            self.check(name, False)

    # ======================================
    # TEMPORARY USERS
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
    # TEST DATA CLEANUP
    # ======================================

    async def cleanup(self, user_ids):

        async with database.pool.acquire() as conn:

            async with conn.transaction():

                await conn.execute("""
                    DELETE FROM cloud_account_credential_refs
                    WHERE user_id = ANY($1::TEXT[])
                """, user_ids)

                await conn.execute("""
                    DELETE FROM cloud_accounts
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

        accounts = await database.pool.fetchval("""
            SELECT COUNT(*)
            FROM cloud_accounts
            WHERE user_id = ANY($1::TEXT[])
        """, user_ids)

        references = await database.pool.fetchval("""
            SELECT COUNT(*)
            FROM cloud_account_credential_refs
            WHERE user_id = ANY($1::TEXT[])
        """, user_ids)

        users = await database.pool.fetchval("""
            SELECT COUNT(*)
            FROM users
            WHERE id = ANY($1::TEXT[])
        """, user_ids)

        self.check(
            "38 Test accounts removed",
            accounts == 0
        )

        self.check(
            "39 Test credential references removed",
            references == 0
        )

        self.check(
            "40 Test users removed",
            users == 0
        )

    # ======================================
    # MAIN TEST
    # ======================================

    async def run(self):

        self.passed = 0
        self.failed = 0

        suffix = uuid4().hex[:20]

        user_a = f"caa_{suffix}"
        user_b = f"cab_{suffix}"

        created_users = []
        storage_ready = False

        print(
            "CLOUD ACCOUNTS TEST STARTED",
            flush=True
        )

        try:

            if database.pool is None:
                raise RuntimeError(
                    "Database not connected"
                )

            storage = CloudAccountStorage()

            await storage.create_tables()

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
                "CLOUD ACCOUNTS TEST ERROR "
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
                        "CLOUD ACCOUNTS CLEANUP FAILED "
                        f"| {type(error).__name__}",
                        flush=True
                    )

        successful = (
            self.failed == 0
            and self.passed == self.EXPECTED_TESTS
        )

        print(
            "CLOUD ACCOUNTS TEST SUMMARY "
            f"| Passed={self.passed} "
            f"| Failed={self.failed} "
            f"| Expected={self.EXPECTED_TESTS}",
            flush=True
        )

        print(
            "CLOUD ACCOUNTS TEST COMPLETE: "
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

        account_a = CloudAccountInfo(
            account_id=uuid4().hex,
            user_id=user_a,
            provider_id="dessmonitor",
            name="Test cloud A",
            username="test_cloud_user_a",
            enabled=True
        )

        account_a2 = CloudAccountInfo(
            account_id=uuid4().hex,
            user_id=user_a,
            provider_id="dessmonitor",
            name="Test cloud A2",
            username="test_cloud_user_a2",
            enabled=True
        )

        account_b = CloudAccountInfo(
            account_id=uuid4().hex,
            user_id=user_b,
            provider_id="dessmonitor",
            name="Test cloud B",
            username="test_cloud_user_b",
            enabled=True
        )

        # ==================================
        # ACCOUNT REGISTRATION
        # ==================================

        await storage.register_account(
            user_a,
            account_a
        )

        saved_a = await storage.get_account(
            user_a,
            account_a.account_id
        )

        self.check(
            "01 Account registered",
            saved_a is not None
        )

        self.check(
            "02 Account identity preserved",
            saved_a.account_id == account_a.account_id
        )

        self.check(
            "03 Account ownership preserved",
            saved_a.user_id == user_a
        )

        self.check(
            "04 Provider preserved",
            saved_a.provider_id == "dessmonitor"
        )

        self.check(
            "05 Username preserved",
            saved_a.username == account_a.username
        )

        self.check(
            "06 Account enabled",
            saved_a.enabled is True
        )

        await storage.register_account(
            user_a,
            account_a2
        )

        records_a = await storage.list_accounts(
            user_a
        )

        self.check(
            "07 Multiple accounts supported",
            len(records_a) == 2
        )

        await storage.register_account(
            user_b,
            account_b
        )

        records_b = await storage.list_accounts(
            user_b
        )

        self.check(
            "08 Second user account registered",
            len(records_b) == 1
        )

        # ==================================
        # OWNERSHIP ISOLATION
        # ==================================

        self.check(
            "09 User A accounts isolated",
            all(
                item.user_id == user_a
                for item in records_a
            )
        )

        self.check(
            "10 User B accounts isolated",
            all(
                item.user_id == user_b
                for item in records_b
            )
        )

        try:

            foreign = await storage.get_account(
                user_b,
                account_a.account_id
            )

        except CloudAccountError:

            foreign = None

        self.check(
            "11 Foreign account unavailable",
            foreign is None
        )

        await self.expect_error(
            "12 Foreign registration rejected",
            lambda: storage.register_account(
                user_b,
                account_a
            )
        )

        filtered = await storage.list_accounts(
            user_a,
            provider_id="dessmonitor"
        )

        self.check(
            "13 Provider filtering works",
            len(filtered) == 2
        )

        unknown_provider = (
            await storage.list_accounts(
                user_a,
                provider_id="unknown_provider"
            )
        )

        self.check(
            "14 Unknown provider list empty",
            len(unknown_provider) == 0
        )

        # ==================================
        # ACCOUNT MANAGEMENT
        # ==================================

        await storage.rename_account(
            user_a,
            account_a.account_id,
            "Renamed test cloud"
        )

        renamed = await storage.get_account(
            user_a,
            account_a.account_id
        )

        self.check(
            "15 Account renamed",
            renamed.name == "Renamed test cloud"
        )

        try:

            await storage.rename_account(
                user_b,
                account_a.account_id,
                "Unauthorized name"
            )

        except CloudAccountError:

            pass

        unchanged = await storage.get_account(
            user_a,
            account_a.account_id
        )

        self.check(
            "16 Foreign rename cannot modify account",
            unchanged.name == "Renamed test cloud"
        )

        await storage.set_enabled(
            user_a,
            account_a.account_id,
            False
        )

        disabled = await storage.get_account(
            user_a,
            account_a.account_id
        )

        self.check(
            "17 Account disabled",
            disabled.enabled is False
        )

        enabled_accounts = (
            await storage.list_accounts(
                user_a,
                enabled_only=True
            )
        )

        self.check(
            "18 Disabled account excluded",
            len(enabled_accounts) == 1
            and enabled_accounts[0].account_id
            == account_a2.account_id
        )

        all_accounts = await storage.list_accounts(
            user_a
        )

        self.check(
            "19 Disabled account retained",
            len(all_accounts) == 2
        )

        await storage.set_enabled(
            user_a,
            account_a.account_id,
            True
        )

        enabled = await storage.get_account(
            user_a,
            account_a.account_id
        )

        self.check(
            "20 Account enabled again",
            enabled.enabled is True
        )

        try:

            await storage.set_enabled(
                user_b,
                account_a.account_id,
                False
            )

        except CloudAccountError:

            pass

        unchanged = await storage.get_account(
            user_a,
            account_a.account_id
        )

        self.check(
            "21 Foreign status change cannot modify account",
            unchanged.enabled is True
        )

        # ==================================
        # CREDENTIAL REFERENCES
        # ==================================

        expiration = datetime.now(
            timezone.utc
        ) + timedelta(hours=2)

        reference = CloudAccountCredentialReference(
            credential_id=uuid4().hex,
            account_id=account_a.account_id,
            user_id=user_a,
            credential_type="password",
            version=1,
            expires_at=expiration
        )

        await storage.save_credential_reference(
            user_a,
            account_a.account_id,
            reference
        )

        saved_reference = (
            await storage.get_credential_reference(
                user_a,
                account_a.account_id,
                "password"
            )
        )

        self.check(
            "22 Credential reference saved",
            saved_reference is not None
        )

        self.check(
            "23 Credential identity preserved",
            saved_reference.credential_id
            == reference.credential_id
        )

        self.check(
            "24 Credential version preserved",
            saved_reference.version == 1
        )

        self.check(
            "25 Credential expiration preserved",
            saved_reference.expires_at == expiration
        )

        await self.expect_error(
            "26 Foreign credential save rejected",
            lambda: storage.save_credential_reference(
                user_b,
                account_a.account_id,
                reference
            )
        )

        try:

            foreign_reference = (
                await storage.get_credential_reference(
                    user_b,
                    account_a.account_id,
                    "password"
                )
            )

        except CloudAccountError:

            foreign_reference = None

        self.check(
            "27 Foreign credential unavailable",
            foreign_reference is None
        )

        # ==================================
        # CREDENTIAL VERSION CONTROL
        # ==================================

        next_reference = replace(
            reference,
            version=2
        )

        await storage.save_credential_reference(
            user_a,
            account_a.account_id,
            next_reference
        )

        updated_reference = (
            await storage.get_credential_reference(
                user_a,
                account_a.account_id,
                "password"
            )
        )

        self.check(
            "28 Credential version increased",
            updated_reference.version == 2
        )

        try:

            await storage.save_credential_reference(
                user_a,
                account_a.account_id,
                reference
            )

        except CloudAccountError:

            pass

        current_reference = (
            await storage.get_credential_reference(
                user_a,
                account_a.account_id,
                "password"
            )
        )

        self.check(
            "29 Old version cannot overwrite new version",
            current_reference.version == 2
        )

        token_reference = (
            CloudAccountCredentialReference(
                credential_id=uuid4().hex,
                account_id=account_a.account_id,
                user_id=user_a,
                credential_type="token",
                version=1
            )
        )

        await storage.save_credential_reference(
            user_a,
            account_a.account_id,
            token_reference
        )

        references = (
            await storage.list_credential_references(
                user_a,
                account_a.account_id
            )
        )

        self.check(
            "30 Multiple credential types supported",
            len(references) == 2
        )

        self.check(
            "31 Credential types correctly isolated",
            {
                item.credential_type
                for item in references
            } == {"password", "token"}
        )

        other_references = (
            await storage.list_credential_references(
                user_a,
                account_a2.account_id
            )
        )

        self.check(
            "32 Credentials isolated by account",
            len(other_references) == 0
        )

        # ==================================
        # ACCOUNT CONFIGURATION
        # ==================================

        configuration = (
            await storage.get_account_configuration(
                user_a,
                account_a.account_id
            )
        )

        self.check(
            "33 Account configuration available",
            isinstance(configuration, dict)
            and configuration.get("account") is not None
        )

        self.check(
            "34 Configuration includes references",
            len(
                configuration["credential_references"]
            ) == 2
        )

        # ==================================
        # USER SUMMARY
        # ==================================

        summary_a = await storage.get_user_summary(
            user_a
        )

        summary_b = await storage.get_user_summary(
            user_b
        )

        self.check(
            "35 User summary available",
            isinstance(summary_a, dict)
            and isinstance(summary_b, dict)
        )

        # ==================================
        # FINAL ISOLATION
        # ==================================

        final_b = await storage.get_account(
            user_b,
            account_b.account_id
        )

        self.check(
            "36 Other user account unaffected",
            final_b.name == account_b.name
            and final_b.enabled is True
        )

        final_a = await storage.list_accounts(
            user_a
        )

        final_b_list = await storage.list_accounts(
            user_b
        )

        self.check(
            "37 Final account isolation",
            len(final_a) == 2
            and len(final_b_list) == 1
            and all(
                item.user_id == user_a
                for item in final_a
            )
            and all(
                item.user_id == user_b
                for item in final_b_list
            )
        )


cloud_accounts_test = CloudAccountsTest()
