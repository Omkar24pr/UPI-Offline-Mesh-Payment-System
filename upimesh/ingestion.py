"""THE server pipeline for one packet arriving from a bridge node.

    1. hash the ciphertext (SHA-256)
    2. claim the hash in the idempotency cache   -> duplicate? drop it.
    3. decrypt with the server private key       -> tampered? reject.
    4. freshness check on signed_at              -> replay? reject.
    5. settle (debit + credit + ledger row, atomically)

Dedup happens BEFORE decryption, so a duplicate storm costs one hash each,
not one RSA operation each.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, asdict

from . import config
from .crypto import HybridCrypto
from .idempotency import IdempotencyCache
from .ledger import Ledger
from .models import MeshPacket

log = logging.getLogger("upimesh.ingest")


@dataclass(frozen=True)
class IngestResult:
    outcome: str                  # SETTLED | REJECTED | DUPLICATE_DROPPED | INVALID
    packetHash: str
    reason: str | None = None
    transactionId: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class BridgeIngestionService:
    def __init__(self, crypto: HybridCrypto, cache: IdempotencyCache, ledger: Ledger,
                 max_age_seconds: int = config.PACKET_MAX_AGE_SECONDS) -> None:
        self.crypto = crypto
        self.cache = cache
        self.ledger = ledger
        self.max_age_seconds = max_age_seconds

    def ingest(self, packet: MeshPacket, bridge_node_id: str, hop_count: int) -> IngestResult:
        packet_hash = self.crypto.hash_ciphertext(packet.ciphertext)
        short = packet_hash[:12] + "..."

        # 1-2. Idempotency gate
        if not self.cache.claim(packet_hash):
            log.info("DUPLICATE %s from %s — dropped", short, bridge_node_id)
            return IngestResult("DUPLICATE_DROPPED", packet_hash)

        # 3. Decrypt (also verifies the GCM authentication tag)
        try:
            ins = self.crypto.decrypt(packet.ciphertext)
        except Exception as e:  # noqa: BLE001 — any failure means "not a valid packet"
            log.warning("Decryption failed for %s: %s", short, type(e).__name__)
            return IngestResult("INVALID", packet_hash, "decryption_failed")

        # 4. Freshness (replay protection)
        age_s = (time.time() * 1000 - ins.signed_at) / 1000
        if age_s > self.max_age_seconds:
            return IngestResult("INVALID", packet_hash, "stale_packet")
        if age_s < -config.CLOCK_SKEW_TOLERANCE_SECONDS:
            return IngestResult("INVALID", packet_hash, "future_dated")

        # 5. Settle
        try:
            rec = self.ledger.settle(ins, packet_hash, bridge_node_id, hop_count)
        except ValueError as e:
            return IngestResult("INVALID", packet_hash, str(e))

        if rec.status == "SETTLED":
            log.info("SETTLED ₹%s %s -> %s (bridge=%s, hops=%d)", ins.amount,
                     ins.sender_vpa, ins.receiver_vpa, bridge_node_id, hop_count)
        else:
            log.warning("REJECTED (insufficient balance) %s", short)
        return IngestResult(rec.status, packet_hash, None if rec.status == "SETTLED"
                            else "insufficient_balance", rec.id)
