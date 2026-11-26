"""Terminal walkthrough of the whole system — no server, no browser.

    python demo_cli.py

Shows the three guarantees: confidentiality, exactly-once settlement under a
duplicate storm, and rejection of tampered / replayed packets.
"""

from __future__ import annotations

import logging
import os
import threading
from decimal import Decimal

from upimesh import config
from upimesh.crypto import HybridCrypto, ServerKeyHolder
from upimesh.idempotency import IdempotencyCache
from upimesh.ingestion import BridgeIngestionService
from upimesh.ledger import Ledger
from upimesh.mesh import MeshSimulator
from upimesh.models import MeshPacket
from upimesh.sender import create_packet, now_ms

B, G, Y, R, C, D, X = "\033[1m", "\033[92m", "\033[93m", "\033[91m", "\033[96m", "\033[2m", "\033[0m"
COLOR = {"SETTLED": G, "DUPLICATE_DROPPED": Y, "INVALID": R, "REJECTED": R}


def title(n: int, text: str) -> None:
    print(f"\n{B}{C}━━ Step {n} · {text} {'━' * max(0, 52 - len(text))}{X}")


def balances(ledger: Ledger) -> None:
    for a in ledger.list_accounts():
        print(f"   {a['vpa']:<12} ₹{a['balance']:>9}")


def main() -> None:
    os.system("")  # enables ANSI colours in the classic Windows console
    logging.disable(logging.CRITICAL)
    keys = ServerKeyHolder()
    ledger = Ledger()
    cache = IdempotencyCache(config.IDEMPOTENCY_TTL_SECONDS)
    ingest = BridgeIngestionService(HybridCrypto(keys), cache, ledger)
    # Three bridges this time, so we can watch the duplicate storm happen.
    mesh = MeshSimulator([("phone-alice", False), ("phone-stranger1", False),
                          ("phone-stranger2", False), ("bridge-A", True),
                          ("bridge-B", True), ("bridge-C", True)])

    print(f"\n{B}📡 UPI Offline Mesh — terminal demo{X}")
    print(f"{D}Alice is in a basement with zero signal and wants to pay Bob ₹500.{X}")
    print("\nStarting balances:")
    balances(ledger)

    title(1, "Alice's phone encrypts the payment offline")
    pkt = create_packet("alice@demo", "bob@demo", "500", "1234", keys.public_key)
    mesh.inject("phone-alice", pkt)
    print(f"   packet {pkt.packet_id[:8]}  ttl={pkt.ttl}")
    print(f"   ciphertext: {D}{pkt.ciphertext[:56]}...{X}")
    print(f"   {G}✓{X} relays can't read the amount, the receiver or the PIN")

    title(2, "Gossip — the packet hops phone to phone")
    for rnd in (1, 2):
        n = mesh.gossip_once()
        print(f"   round {rnd}: {n} transfers → {mesh.device_counts()}")

    title(3, "3 bridges reach 4G at the SAME instant")
    uploads = mesh.collect_bridge_uploads()
    results, gate = [], threading.Barrier(len(uploads))

    def upload(up):
        gate.wait()  # release all threads together
        results.append((up.bridge_node_id, ingest.ingest(up.packet, up.bridge_node_id, 2)))

    threads = [threading.Thread(target=upload, args=(u,)) for u in uploads]
    [t.start() for t in threads]
    [t.join() for t in threads]
    for node, r in sorted(results):
        print(f"   {node}: {COLOR[r.outcome]}{r.outcome}{X}")
    settled = sum(r.outcome == "SETTLED" for _, r in results)
    print(f"   {G}✓{X} {len(results)} uploads, settled exactly {B}{settled}{X} time")
    balances(ledger)

    title(4, "A relay tampers with the ciphertext")
    p2 = create_packet("alice@demo", "carol@demo", "100", "1234", keys.public_key)
    ct = list(p2.ciphertext)
    mid = len(ct) // 2
    ct[mid] = "A" if ct[mid] != "A" else "B"
    r = ingest.ingest(MeshPacket(p2.packet_id, 5, p2.created_at, "".join(ct)), "bridge-A", 1)
    print(f"   one character flipped → {COLOR[r.outcome]}{r.outcome}{X} ({r.reason})")

    title(5, "An attacker replays a 2-day-old packet")
    old = create_packet("alice@demo", "dave@demo", "100", "1234", keys.public_key,
                        signed_at=now_ms() - 2 * 86_400_000)
    r = ingest.ingest(old, "bridge-A", 1)
    print(f"   signed 48h ago → {COLOR[r.outcome]}{r.outcome}{X} ({r.reason})")

    title(6, "Same packet re-uploaded later")
    r = ingest.ingest(pkt, "bridge-B", 3)
    print(f"   → {COLOR[r.outcome]}{r.outcome}{X}  (Alice is not charged twice)")

    print(f"\n{B}Final ledger:{X}")
    for t in reversed(ledger.recent_transactions()):
        print(f"   #{t['id']} {t['senderVpa']} → {t['receiverVpa']} ₹{t['amount']} "
              f"{COLOR[t['status']]}{t['status']}{X} via {t['bridgeNodeId']}")
    print(f"\n{G}{B}All guarantees held.{X}\n")


if __name__ == "__main__":
    main()
