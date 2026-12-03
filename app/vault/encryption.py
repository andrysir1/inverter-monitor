import os
import json
import base64
import secrets
import binascii

from typing import Dict, List

from cryptography.hazmat.primitives.ciphers.aead import (
    AESGCM
)

from cryptography.exceptions import InvalidTag

from app.vault.base import (
    SecretReference,
    EncryptedSecret,
    EncryptionKeyInfo,
    VaultEncryption,
    VaultValidation,
    VaultEncryptionError,
    VaultDecryptionError,
    VaultKeyError,
    VaultOwnershipError
)


# ==========================================
# AES-256-GCM ENCRYPTION
# ==========================================


class AES256GCMEncryption(VaultEncryption):

    encryption_id = "aes_256_gcm"

    encryption_name = "AES-256-GCM"

    encryption_version = "1.0.0"

    ALGORITHM = "AES-256-GCM"

    FORMAT_VERSION = 1

    KEY_SIZE = 32

    NONCE_SIZE = 12

    TAG_SIZE = 16

    MAX_KEYS = 32

    # ======================================
    # INITIALIZATION
    # ======================================

    def __init__(
        self,
        keys: Dict[str, bytes],
        active_key_id: str
    ):

        if (
            not isinstance(keys, dict)
            or not keys
            or len(keys) > self.MAX_KEYS
        ):

            raise VaultKeyError(
                "Invalid encryption key collection"
            )

        VaultValidation.validate_type(
            active_key_id,
            "active key ID"
        )

        if active_key_id not in keys:

            raise VaultKeyError(
                "Active encryption key unavailable"
            )

        self._keys = {}

        for key_id, key in keys.items():

            VaultValidation.validate_type(
                key_id,
                "key ID"
            )

            self.validate_key(key)

            self._keys[key_id] = AESGCM(key)

        if len(set(keys.values())) != len(keys):

            raise VaultKeyError(
                "Duplicate encryption key material"
            )

        self._active_key_id = active_key_id

    # ======================================
    # KEY VALIDATION
    # ======================================

    @classmethod
    def validate_key(cls, key):

        if (
            not isinstance(key, bytes)
            or len(key) != cls.KEY_SIZE
        ):

            raise VaultKeyError(
                "Invalid AES-256 encryption key"
            )

    @classmethod
    def decode_key(cls, encoded_key):

        if (
            not isinstance(encoded_key, str)
            or not encoded_key
            or len(encoded_key) > 128
        ):

            raise VaultKeyError(
                "Invalid encoded encryption key"
            )

        try:

            key = base64.b64decode(
                encoded_key.encode("ascii"),
                altchars=b"-_",
                validate=True
            )

        except (
            ValueError,
            UnicodeError,
            binascii.Error
        ):

            raise VaultKeyError(
                "Encryption key decoding failed"
            ) from None

        cls.validate_key(key)

        return key

    # ======================================
    # KEY GENERATION
    # ======================================

    @classmethod
    def generate_key(cls):

        key = secrets.token_bytes(
            cls.KEY_SIZE
        )

        return base64.urlsafe_b64encode(
            key
        ).decode("ascii")

    # ======================================
    # CONFIGURATION LOADING
    # ======================================

    @classmethod
    def from_environment(cls):

        active_key_id = os.environ.get(
            "VAULT_ACTIVE_KEY_ID"
        )

        encoded_keys = os.environ.get(
            "VAULT_KEYS_JSON"
        )

        if not active_key_id:

            raise VaultKeyError(
                "Active vault key not configured"
            )

        if not encoded_keys:

            raise VaultKeyError(
                "Vault encryption keys not configured"
            )

        if len(encoded_keys) > 16384:

            raise VaultKeyError(
                "Vault key configuration too large"
            )

        def reject_duplicate_keys(pairs):

            result = {}

            for key, value in pairs:

                if key in result:

                    raise VaultKeyError(
                        "Duplicate vault key ID"
                    )

                result[key] = value

            return result

        try:

            key_config = json.loads(
                encoded_keys,
                object_pairs_hook=reject_duplicate_keys
            )

        except (
            ValueError,
            TypeError,
            RecursionError
        ):

            raise VaultKeyError(
                "Invalid vault key configuration"
            ) from None

        if (
            not isinstance(key_config, dict)
            or not key_config
            or len(key_config) > cls.MAX_KEYS
        ):

            raise VaultKeyError(
                "Invalid vault key collection"
            )

        keys = {}

        for key_id, encoded_key in key_config.items():

            VaultValidation.validate_type(
                key_id,
                "key ID"
            )

            keys[key_id] = cls.decode_key(
                encoded_key
            )

        return cls(
            keys=keys,
            active_key_id=active_key_id
        )

    # ======================================
    # AUTHENTICATED ASSOCIATED DATA
    # ======================================

    @classmethod
    def build_aad(
        cls,
        reference,
        key_id,
        algorithm,
        format_version
    ):

        VaultValidation.validate_reference(
            reference
        )

        VaultValidation.validate_type(
            key_id,
            "key ID"
        )

        data = {

            "domain":
                "inverter-monitor-vault",

            "secret_id":
                reference.secret_id,

            "user_id":
                reference.user_id,

            "resource_type":
                reference.resource_type,

            "resource_id":
                reference.resource_id,

            "secret_type":
                reference.secret_type,

            "secret_version":
                reference.version,

            "key_id":
                key_id,

            "algorithm":
                algorithm,

            "format_version":
                format_version
        }

        try:

            return json.dumps(
                data,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
                allow_nan=False
            ).encode("utf-8")

        except (
            ValueError,
            TypeError,
            UnicodeError
        ):

            raise VaultEncryptionError(
                "Secret identity encoding failed"
            ) from None

    # ======================================
    # ENCRYPTION
    # ======================================

    def encrypt(
        self,
        reference: SecretReference,
        plaintext: bytes
    ) -> EncryptedSecret:

        VaultValidation.validate_reference(
            reference
        )

        VaultValidation.validate_plaintext(
            plaintext
        )

        key_id = self._active_key_id

        cipher = self._keys.get(key_id)

        if cipher is None:

            raise VaultKeyError(
                "Active encryption key unavailable"
            )

        nonce = secrets.token_bytes(
            self.NONCE_SIZE
        )

        aad = self.build_aad(
            reference=reference,
            key_id=key_id,
            algorithm=self.ALGORITHM,
            format_version=self.FORMAT_VERSION
        )

        try:

            ciphertext = cipher.encrypt(
                nonce,
                plaintext,
                aad
            )

        except Exception:

            raise VaultEncryptionError(
                "Secret encryption failed"
            ) from None

        encrypted = EncryptedSecret(

            reference=reference,

            key_id=key_id,

            algorithm=self.ALGORITHM,

            ciphertext=ciphertext,

            nonce=nonce,

            format_version=self.FORMAT_VERSION
        )

        VaultValidation.validate_encrypted(
            encrypted
        )

        return encrypted

    # ======================================
    # ENCRYPTED SECRET VALIDATION
    # ======================================

    def validate_encrypted_secret(
        self,
        encrypted,
        expected_reference
    ):

        VaultValidation.validate_encrypted(
            encrypted
        )

        VaultValidation.validate_reference(
            expected_reference
        )

        if encrypted.reference != expected_reference:

            raise VaultOwnershipError(
                "Encrypted secret identity mismatch"
            )

        if encrypted.algorithm != self.ALGORITHM:

            raise VaultDecryptionError(
                "Unsupported encryption algorithm"
            )

        if (
            encrypted.format_version
            != self.FORMAT_VERSION
        ):

            raise VaultDecryptionError(
                "Unsupported encryption format"
            )

        if len(encrypted.nonce) != self.NONCE_SIZE:

            raise VaultDecryptionError(
                "Invalid encryption nonce"
            )

        if (
            len(encrypted.ciphertext)
            <= self.TAG_SIZE

            or len(encrypted.ciphertext)
            > (
                VaultValidation.MAX_SECRET_BYTES
                + self.TAG_SIZE
            )
        ):

            raise VaultDecryptionError(
                "Invalid ciphertext length"
            )

        if encrypted.key_id not in self._keys:

            raise VaultKeyError(
                "Required encryption key unavailable"
            )

    # ======================================
    # DECRYPTION
    # ======================================

    def decrypt(
        self,
        encrypted: EncryptedSecret,
        expected_reference: SecretReference
    ) -> bytes:

        self.validate_encrypted_secret(
            encrypted,
            expected_reference
        )

        cipher = self._keys[
            encrypted.key_id
        ]

        aad = self.build_aad(

            reference=expected_reference,

            key_id=encrypted.key_id,

            algorithm=encrypted.algorithm,

            format_version=encrypted.format_version
        )

        try:

            plaintext = cipher.decrypt(

                encrypted.nonce,

                encrypted.ciphertext,

                aad
            )

        except InvalidTag:

            raise VaultDecryptionError(
                "Secret integrity verification failed"
            ) from None

        except Exception:

            raise VaultDecryptionError(
                "Secret decryption failed"
            ) from None

        VaultValidation.validate_plaintext(
            plaintext
        )

        return plaintext

    # ======================================
    # KEY ROTATION
    # ======================================

    def reencrypt(
        self,
        encrypted: EncryptedSecret,
        expected_reference: SecretReference
    ) -> EncryptedSecret:

        plaintext = self.decrypt(
            encrypted,
            expected_reference
        )

        try:

            replacement = self.encrypt(
                expected_reference,
                plaintext
            )

            return replacement

        finally:

            del plaintext

    # ======================================
    # ACTIVE KEY INFORMATION
    # ======================================

    def get_active_key_info(
        self
    ) -> EncryptionKeyInfo:

        return EncryptionKeyInfo(

            key_id=self._active_key_id,

            algorithm=self.ALGORITHM,

            active=True
        )

    # ======================================
    # KEY INFORMATION
    # ======================================

    def list_keys(
        self
    ) -> List[EncryptionKeyInfo]:

        return [

            EncryptionKeyInfo(

                key_id=key_id,

                algorithm=self.ALGORITHM,

                active=(
                    key_id == self._active_key_id
                )
            )

            for key_id in sorted(
                self._keys.keys()
            )
        ]

    # ======================================
    # KEY AVAILABILITY
    # ======================================

    def has_key(self, key_id):

        VaultValidation.validate_type(
            key_id,
            "key ID"
        )

        return key_id in self._keys

    def needs_rotation(self, encrypted):

        VaultValidation.validate_encrypted(
            encrypted
        )

        return (
            encrypted.key_id
            != self._active_key_id
        )

    # ======================================
    # CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {

            "encryption": True,

            "decryption": True,

            "authenticated_encryption": True,

            "identity_binding": True,

            "multiple_keys": True,

            "key_rotation": True,

            "format_versioning": True,

            "algorithm":
                self.ALGORITHM,

            "key_size_bits": 256,

            "nonce_size_bits": 96,

            "authentication_tag_bits": 128,

            "maximum_secret_bytes":
                VaultValidation.MAX_SECRET_BYTES

        }
