import secrets
import json

from dataclasses import replace

from unittest.mock import patch

from app.vault.base import (
    SecretReference,
    VaultValidationError,
    VaultOwnershipError,
    VaultDecryptionError,
    VaultKeyError,
    VaultVersionError
)

from app.vault.encryption import (
    AES256GCMEncryption
)


# ==========================================
# VAULT ENCRYPTION TEST
# ==========================================


class VaultEncryptionTest:

    def __init__(self):

        self.passed = 0

        self.failed = 0

    # ======================================
    # TEST RESULT
    # ======================================

    def check(self, name, condition):

        if condition is True:

            self.passed += 1

            print(
                f"VAULT TEST | {name}: OK",
                flush=True
            )

        else:

            self.failed += 1

            print(
                f"VAULT TEST | {name}: FAILED",
                flush=True
            )

    def expect_error(
        self,
        name,
        expected_error,
        operation
    ):

        try:

            operation()

        except expected_error:

            self.check(name, True)

        except Exception as error:

            self.failed += 1

            print(
                f"VAULT TEST | {name}: FAILED "
                f"| {type(error).__name__}",
                flush=True
            )

        else:

            self.check(name, False)

    # ======================================
    # MODIFY BINARY DATA
    # ======================================

    @staticmethod
    def modify_bytes(value):

        return bytes(
            [value[0] ^ 1]
        ) + value[1:]

    # ======================================
    # MAIN TEST
    # ======================================

    def run(self):

        self.passed = 0

        self.failed = 0

        print(
            "VAULT ENCRYPTION TEST STARTED",
            flush=True
        )

        try:

            self.run_checks()

        except Exception as error:

            self.failed += 1

            print(
                "VAULT ENCRYPTION TEST ERROR "
                f"| {type(error).__name__}",
                flush=True
            )

        successful = self.failed == 0

        print(
            "VAULT ENCRYPTION TEST SUMMARY "
            f"| Passed={self.passed} "
            f"| Failed={self.failed}",
            flush=True
        )

        if successful:

            print(
                "VAULT ENCRYPTION TEST COMPLETE: "
                "ALL PASSED",
                flush=True
            )

        else:

            print(
                "VAULT ENCRYPTION TEST COMPLETE: "
                "FAILED",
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

    def run_checks(self):

        # ----------------------------------
        # TEMPORARY TEST KEYS
        # ----------------------------------

        key_a = secrets.token_bytes(32)

        key_b = secrets.token_bytes(32)

        wrong_key = secrets.token_bytes(32)

        encryption = AES256GCMEncryption(

            keys={
                "key_a": key_a
            },

            active_key_id="key_a"
        )

        reference = SecretReference(

            secret_id="test_secret_001",

            user_id="test_user_a",

            resource_type="cloud_account",

            resource_id="test_account_001",

            secret_type="password",

            version=1
        )

        plaintext = b"Temporary test secret"

        # ==================================
        # BASIC ENCRYPTION
        # ==================================

        encrypted = encryption.encrypt(

            reference,

            plaintext
        )

        self.check(

            "01 Encryption successful",

            encrypted.ciphertext != plaintext
        )

        self.check(

            "02 Secret identity preserved",

            encrypted.reference == reference
        )

        self.check(

            "03 Correct algorithm",

            encrypted.algorithm == "AES-256-GCM"
        )

        self.check(

            "04 Correct key ID",

            encrypted.key_id == "key_a"
        )

        self.check(

            "05 Correct nonce size",

            len(encrypted.nonce) == 12
        )

        self.check(

            "06 Authentication tag size",

            len(encrypted.ciphertext)
            == len(plaintext) + 16
        )

        decrypted = encryption.decrypt(

            encrypted,

            reference
        )

        self.check(

            "07 Decryption successful",

            decrypted == plaintext
        )

        # ==================================
        # RANDOM NONCE
        # ==================================

        second = encryption.encrypt(

            reference,

            plaintext
        )

        self.check(

            "08 Different random nonce",

            encrypted.nonce != second.nonce
        )

        self.check(

            "09 Different ciphertext",

            encrypted.ciphertext
            != second.ciphertext
        )

        nonces = {

            encryption.encrypt(
                reference,
                plaintext
            ).nonce

            for _ in range(100)
        }

        self.check(

            "10 Random nonce sample",

            len(nonces) == 100
        )

        # ==================================
        # DATA INTEGRITY
        # ==================================

        damaged_ciphertext = replace(

            encrypted,

            ciphertext=self.modify_bytes(
                encrypted.ciphertext
            )
        )

        self.expect_error(

            "11 Modified ciphertext rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                damaged_ciphertext,
                reference
            )
        )

        damaged_nonce = replace(

            encrypted,

            nonce=self.modify_bytes(
                encrypted.nonce
            )
        )

        self.expect_error(

            "12 Modified nonce rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                damaged_nonce,
                reference
            )
        )

        damaged_tag = replace(

            encrypted,

            ciphertext=(
                encrypted.ciphertext[:-1]
                + bytes([
                    encrypted.ciphertext[-1] ^ 1
                ])
            )
        )

        self.expect_error(

            "13 Modified tag rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                damaged_tag,
                reference
            )
        )

        # ==================================
        # IDENTITY AND OWNERSHIP
        # ==================================

        other_user = replace(

            reference,

            user_id="test_user_b"
        )

        self.expect_error(

            "14 Foreign user rejected",

            VaultOwnershipError,

            lambda: encryption.decrypt(
                encrypted,
                other_user
            )
        )

        forged_user = replace(

            encrypted,

            reference=other_user
        )

        self.expect_error(

            "15 Forged user identity rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                forged_user,
                other_user
            )
        )

        other_resource = replace(

            reference,

            resource_id="test_account_002"
        )

        forged_resource = replace(

            encrypted,

            reference=other_resource
        )

        self.expect_error(

            "16 Forged resource rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                forged_resource,
                other_resource
            )
        )

        other_type = replace(

            reference,

            resource_type="gateway"
        )

        self.expect_error(

            "17 Forged resource type rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    reference=other_type
                ),
                other_type
            )
        )

        other_secret_type = replace(

            reference,

            secret_type="api_key"
        )

        self.expect_error(

            "18 Forged secret type rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    reference=other_secret_type
                ),
                other_secret_type
            )
        )

        other_secret_id = replace(

            reference,

            secret_id="test_secret_002"
        )

        self.expect_error(

            "19 Forged secret ID rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    reference=other_secret_id
                ),
                other_secret_id
            )
        )

        other_version = replace(

            reference,

            version=2
        )

        self.expect_error(

            "20 Forged version rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    reference=other_version
                ),
                other_version
            )
        )

        # ==================================
        # INVALID FORMATS
        # ==================================

        self.expect_error(

            "21 Unsupported algorithm rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    algorithm="unknown"
                ),
                reference
            )
        )

        self.expect_error(

            "22 Unsupported format rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    format_version=2
                ),
                reference
            )
        )

        self.expect_error(

            "23 Invalid nonce size rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    nonce=b"short"
                ),
                reference
            )
        )

        self.expect_error(

            "24 Invalid ciphertext size rejected",

            VaultDecryptionError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    ciphertext=b"short"
                ),
                reference
            )
        )

        # ==================================
        # INVALID KEYS
        # ==================================

        self.expect_error(

            "25 Invalid key size rejected",

            VaultKeyError,

            lambda: AES256GCMEncryption(
                keys={"key_a": b"short"},
                active_key_id="key_a"
            )
        )

        self.expect_error(

            "26 Missing active key rejected",

            VaultKeyError,

            lambda: AES256GCMEncryption(
                keys={"key_a": key_a},
                active_key_id="key_b"
            )
        )

        self.expect_error(

            "27 Duplicate key material rejected",

            VaultKeyError,

            lambda: AES256GCMEncryption(
                keys={
                    "key_a": key_a,
                    "key_b": key_a
                },
                active_key_id="key_a"
            )
        )

        self.expect_error(

            "28 Unknown key ID rejected",

            VaultKeyError,

            lambda: encryption.decrypt(
                replace(
                    encrypted,
                    key_id="unknown"
                ),
                reference
            )
        )

        wrong_encryption = AES256GCMEncryption(

            keys={
                "key_a": wrong_key
            },

            active_key_id="key_a"
        )

        self.expect_error(

            "29 Incorrect key rejected",

            VaultDecryptionError,

            lambda: wrong_encryption.decrypt(
                encrypted,
                reference
            )
        )

        # ==================================
        # KEY ROTATION
        # ==================================

        rotated_encryption = AES256GCMEncryption(

            keys={
                "key_a": key_a,
                "key_b": key_b
            },

            active_key_id="key_b"
        )

        self.check(

            "30 Multiple keys available",

            len(
                rotated_encryption.list_keys()
            ) == 2
        )

        self.check(

            "31 New active key selected",

            rotated_encryption
                .get_active_key_info()
                .key_id == "key_b"
        )

        self.check(

            "32 Old key still decrypts",

            rotated_encryption.decrypt(
                encrypted,
                reference
            ) == plaintext
        )

        self.check(

            "33 Rotation required detected",

            rotated_encryption.needs_rotation(
                encrypted
            )
        )

        replacement = (
            rotated_encryption.reencrypt(
                encrypted,
                reference
            )
        )

        self.check(

            "34 New key used for rotation",

            replacement.key_id == "key_b"
        )

        self.check(

            "35 Secret identity unchanged",

            replacement.reference == reference
        )

        self.check(

            "36 Secret version unchanged",

            replacement.reference.version == 1
        )

        self.check(

            "37 Rotated secret decrypts",

            rotated_encryption.decrypt(
                replacement,
                reference
            ) == plaintext
        )

        self.check(

            "38 Rotation no longer required",

            not rotated_encryption.needs_rotation(
                replacement
            )
        )

        new_key_only = AES256GCMEncryption(

            keys={
                "key_b": key_b
            },

            active_key_id="key_b"
        )

        self.check(

            "39 Rotated secret survives old key removal",

            new_key_only.decrypt(
                replacement,
                reference
            ) == plaintext
        )

        self.expect_error(

            "40 Old secret requires old key",

            VaultKeyError,

            lambda: new_key_only.decrypt(
                encrypted,
                reference
            )
        )

        self.expect_error(

            "41 Forged key ID rejected",

            VaultDecryptionError,

            lambda: rotated_encryption.decrypt(
                replace(
                    encrypted,
                    key_id="key_b"
                ),
                reference
            )
        )

        # ==================================
        # PAYLOAD VALIDATION
        # ==================================

        self.expect_error(

            "42 Empty secret rejected",

            VaultValidationError,

            lambda: encryption.encrypt(
                reference,
                b""
            )
        )

        self.expect_error(

            "43 Non-binary secret rejected",

            VaultValidationError,

            lambda: encryption.encrypt(
                reference,
                "invalid"
            )
        )

        self.expect_error(

            "44 Oversized secret rejected",

            VaultValidationError,

            lambda: encryption.encrypt(
                reference,
                b"x" * 65537
            )
        )

        maximum_payload = b"x" * 65536

        maximum_encrypted = encryption.encrypt(

            reference,

            maximum_payload
        )

        self.check(

            "45 Maximum payload supported",

            encryption.decrypt(
                maximum_encrypted,
                reference
            ) == maximum_payload
        )

        unicode_payload = (
            "Тестовий секрет українською"
            .encode("utf-8")
        )

        self.check(

            "46 Unicode payload supported",

            encryption.decrypt(
                encryption.encrypt(
                    reference,
                    unicode_payload
                ),
                reference
            ) == unicode_payload
        )

        self.expect_error(

            "47 Invalid version rejected",

            VaultVersionError,

            lambda: encryption.encrypt(
                replace(
                    reference,
                    version=0
                ),
                plaintext
            )
        )

        # ==================================
        # ENVIRONMENT CONFIGURATION
        # ==================================

        generated_key = (
            AES256GCMEncryption.generate_key()
        )

        decoded_key = (
            AES256GCMEncryption.decode_key(
                generated_key
            )
        )

        self.check(

            "48 Generated key valid",

            len(decoded_key) == 32
        )

        self.expect_error(

            "49 Invalid encoded key rejected",

            VaultKeyError,

            lambda: AES256GCMEncryption.decode_key(
                "invalid-key!"
            )
        )

        with patch.dict(

            "os.environ",

            {
                "VAULT_ACTIVE_KEY_ID": "test_key",

                "VAULT_KEYS_JSON": json.dumps({
                    "test_key": generated_key
                })
            }
        ):

            configured = (
                AES256GCMEncryption
                .from_environment()
            )

            self.check(

                "50 Environment configuration loaded",

                configured
                    .get_active_key_info()
                    .key_id == "test_key"
            )

            self.check(

                "51 Configured encryption works",

                configured.decrypt(
                    configured.encrypt(
                        reference,
                        plaintext
                    ),
                    reference
                ) == plaintext
            )

        with patch.dict(

            "os.environ",

            {
                "VAULT_ACTIVE_KEY_ID": "",

                "VAULT_KEYS_JSON": ""
            }
        ):

            self.expect_error(

                "52 Missing configuration rejected",

                VaultKeyError,

                AES256GCMEncryption.from_environment
            )

        with patch.dict(

            "os.environ",

            {
                "VAULT_ACTIVE_KEY_ID": "test_key",

                "VAULT_KEYS_JSON": "{invalid"
            }
        ):

            self.expect_error(

                "53 Invalid JSON rejected",

                VaultKeyError,

                AES256GCMEncryption.from_environment
            )

        duplicate_json = (

            '{"test_key":"'
            + generated_key
            + '","test_key":"'
            + generated_key
            + '"}'
        )

        with patch.dict(

            "os.environ",

            {
                "VAULT_ACTIVE_KEY_ID": "test_key",

                "VAULT_KEYS_JSON": duplicate_json
            }
        ):

            self.expect_error(

                "54 Duplicate JSON keys rejected",

                VaultKeyError,

                AES256GCMEncryption.from_environment
            )

        # ==================================
        # SAFE OBJECT REPRESENTATION
        # ==================================

        representation = repr(encrypted)

        self.check(

            "55 Ciphertext excluded from repr",

            "ciphertext=" not in representation
        )

        self.check(

            "56 Nonce excluded from repr",

            "nonce=" not in representation
        )

        key_information = repr(

            rotated_encryption.list_keys()
        )

        self.check(

            "57 Key material excluded from key info",

            repr(key_a) not in key_information

            and repr(key_b) not in key_information
        )

        # ==================================
        # CAPABILITIES
        # ==================================

        capabilities = (
            encryption.get_capabilities()
        )

        self.check(

            "58 Authenticated encryption supported",

            capabilities[
                "authenticated_encryption"
            ] is True
        )

        self.check(

            "59 Identity binding supported",

            capabilities[
                "identity_binding"
            ] is True
        )

        self.check(

            "60 Key rotation supported",

            capabilities[
                "key_rotation"
            ] is True
        )


vault_encryption_test = VaultEncryptionTest()


# ==========================================
# INDEPENDENT EXECUTION
# ==========================================


if __name__ == "__main__":

    result = vault_encryption_test.run()

    raise SystemExit(
        0 if result["successful"] else 1
    )
