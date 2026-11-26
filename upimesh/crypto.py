"""Hybrid encryption: RSA-OAEP wraps a one-time AES-256-GCM key.

Why hybrid? RSA-2048 can only encrypt ~190 bytes with OAEP-SHA256, and the
payment JSON is bigger than that. So, like TLS / PGP / Signal:

  1. make a fresh AES-256 key for this packet
  2. encrypt the JSON with AES-GCM (fast + authenticated)
  3. encrypt only the AES key with the server's RSA public key

Wire format (then base64-encoded):

  [ 256 B RSA-encrypted AES key ][ 12 B IV ][ ciphertext ... + 16 B GCM tag ]

AES-GCM is *authenticated*: flip a single bit anywhere and decryption fails.
That is what makes it safe for untrusted strangers' phones to carry it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .models import PaymentInstruction

RSA_KEY_BITS = 2048
RSA_ENCRYPTED_KEY_BYTES = RSA_KEY_BITS // 8  # 256
GCM_IV_BYTES = 12
GCM_TAG_BYTES = 16

_OAEP = padding.OAEP(
    mgf=padding.MGF1(algorithm=hashes.SHA256()),
    algorithm=hashes.SHA256(),
    label=None,
)


class ServerKeyHolder:
    """Holds the server's RSA key pair.

    Demo: a new pair on every start. Production: the private key lives in an
    HSM / KMS and never touches application memory or source code.
    """

    def __init__(self) -> None:
        self._private_key: RSAPrivateKey = rsa.generate_private_key(
            public_exponent=65537, key_size=RSA_KEY_BITS
        )

    @property
    def public_key(self) -> RSAPublicKey:
        return self._private_key.public_key()

    @property
    def private_key(self) -> RSAPrivateKey:
        return self._private_key

    def public_key_base64(self) -> str:
        der = self.public_key.public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        return base64.b64encode(der).decode()


class HybridCrypto:
    def __init__(self, keys: ServerKeyHolder) -> None:
        self._keys = keys

    # ---------------------------------------------------------- sender side
    @staticmethod
    def encrypt(instruction: PaymentInstruction, server_public_key: RSAPublicKey) -> str:
        plaintext = json.dumps(instruction.to_dict(), separators=(",", ":")).encode()

        aes_key = AESGCM.generate_key(bit_length=256)          # 1. one-time key
        iv = os.urandom(GCM_IV_BYTES)
        aes_ct = AESGCM(aes_key).encrypt(iv, plaintext, None)  # 2. ct + 16 B tag
        wrapped_key = server_public_key.encrypt(aes_key, _OAEP)  # 3. wrap the key

        return base64.b64encode(wrapped_key + iv + aes_ct).decode()  # 4. pack

    # ---------------------------------------------------------- server side
    def decrypt(self, b64_ciphertext: str) -> PaymentInstruction:
        """Raises if the key is wrong, the data was modified, or it is truncated."""
        blob = base64.b64decode(b64_ciphertext, validate=True)
        if len(blob) < RSA_ENCRYPTED_KEY_BYTES + GCM_IV_BYTES + GCM_TAG_BYTES:
            raise ValueError("ciphertext too short")

        wrapped_key = blob[:RSA_ENCRYPTED_KEY_BYTES]
        iv = blob[RSA_ENCRYPTED_KEY_BYTES:RSA_ENCRYPTED_KEY_BYTES + GCM_IV_BYTES]
        aes_ct = blob[RSA_ENCRYPTED_KEY_BYTES + GCM_IV_BYTES:]

        aes_key = self._keys.private_key.decrypt(wrapped_key, _OAEP)
        plaintext = AESGCM(aes_key).decrypt(iv, aes_ct, None)  # verifies the tag
        return PaymentInstruction.from_dict(json.loads(plaintext))

    @staticmethod
    def hash_ciphertext(b64_ciphertext: str) -> str:
        """SHA-256 of the ciphertext — THE idempotency key.

        Every honest copy of the same packet has byte-identical ciphertext,
        so every copy hashes to the same value no matter which phone carried it.
        """
        return hashlib.sha256(b64_ciphertext.encode()).hexdigest()
