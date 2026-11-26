"""Data shapes that travel through the system."""

from __future__ import annotations

from dataclasses import dataclass, asdict, replace
from decimal import Decimal


@dataclass(frozen=True)
class PaymentInstruction:
    """The secret part of a payment. Only the server can ever read this.

    nonce     -> unique per payment, so two identical ₹100 payments still
                 produce different ciphertexts (and are both settled).
    signed_at -> epoch millis; lets the server reject stale / replayed packets.
    pin_hash  -> SHA-256 of the PIN (a real bank would verify it).
    """

    sender_vpa: str
    receiver_vpa: str
    amount: Decimal
    pin_hash: str
    nonce: str
    signed_at: int

    def to_dict(self) -> dict:
        d = asdict(self)
        d["amount"] = str(self.amount)  # never send money as a float
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "PaymentInstruction":
        return cls(
            sender_vpa=d["sender_vpa"],
            receiver_vpa=d["receiver_vpa"],
            amount=Decimal(d["amount"]),
            pin_hash=d["pin_hash"],
            nonce=d["nonce"],
            signed_at=int(d["signed_at"]),
        )


@dataclass(frozen=True)
class MeshPacket:
    """What hops phone-to-phone over Bluetooth.

    Relays can read the OUTER fields (packet_id, ttl, created_at) because they
    need them for routing. They cannot read `ciphertext`.

    A malicious relay could rewrite packet_id — which is why the server uses
    SHA-256(ciphertext), not packet_id, as the idempotency key.
    """

    packet_id: str
    ttl: int
    created_at: int
    ciphertext: str  # base64( RSA(aes_key) || iv || AES-GCM(payload) )

    def hop(self) -> "MeshPacket":
        """Copy of this packet with one less hop remaining."""
        return replace(self, ttl=self.ttl - 1)

    def to_json(self) -> dict:
        return {
            "packetId": self.packet_id,
            "ttl": self.ttl,
            "createdAt": self.created_at,
            "ciphertext": self.ciphertext,
        }
