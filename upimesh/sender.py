"""Simulates the SENDER'S PHONE building an encrypted packet while offline.

On a real phone this exact logic would run locally, using a copy of the
server's public key cached during an earlier online session.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from decimal import Decimal

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from . import config
from .crypto import HybridCrypto
from .models import MeshPacket, PaymentInstruction


def now_ms() -> int:
    return int(time.time() * 1000)


def create_packet(sender_vpa: str, receiver_vpa: str, amount: Decimal | str | float,
                  pin: str, server_public_key: RSAPublicKey,
                  ttl: int = config.DEFAULT_TTL, signed_at: int | None = None) -> MeshPacket:
    instruction = PaymentInstruction(
        sender_vpa=sender_vpa,
        receiver_vpa=receiver_vpa,
        amount=Decimal(str(amount)),
        pin_hash=hashlib.sha256(pin.encode()).hexdigest(),
        nonce=str(uuid.uuid4()),                       # makes every payment unique
        signed_at=now_ms() if signed_at is None else signed_at,
    )
    return MeshPacket(
        packet_id=str(uuid.uuid4()),
        ttl=ttl,
        created_at=now_ms(),
        ciphertext=HybridCrypto.encrypt(instruction, server_public_key),
    )
