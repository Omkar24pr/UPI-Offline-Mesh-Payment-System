"""Core guarantees: crypto round-trip, tamper/replay rejection, exactly-once settlement."""

import threading
from decimal import Decimal

import pytest

from upimesh.crypto import HybridCrypto, ServerKeyHolder
from upimesh.idempotency import IdempotencyCache
from upimesh.ingestion import BridgeIngestionService
from upimesh.ledger import Ledger
from upimesh.mesh import MeshSimulator
from upimesh.models import MeshPacket
from upimesh.sender import create_packet, now_ms


@pytest.fixture(scope="module")
def keys():
    return ServerKeyHolder()  # RSA keygen is slow-ish; share one per module


@pytest.fixture
def system(keys):
    ledger = Ledger()
    crypto = HybridCrypto(keys)
    ingest = BridgeIngestionService(crypto, IdempotencyCache(86400), ledger)
    return keys, crypto, ledger, ingest


def tamper(p: MeshPacket) -> MeshPacket:
    ct = list(p.ciphertext)
    mid = len(ct) // 2
    ct[mid] = "A" if ct[mid] != "A" else "B"
    return MeshPacket(p.packet_id, p.ttl, p.created_at, "".join(ct))


def test_encrypt_decrypt_round_trip(system):
    keys, crypto, *_ = system
    p = create_packet("alice@demo", "bob@demo", "123.45", "1234", keys.public_key)
    ins = crypto.decrypt(p.ciphertext)
    assert (ins.sender_vpa, ins.receiver_vpa, ins.amount) == ("alice@demo", "bob@demo",
                                                              Decimal("123.45"))
    assert "1234" not in p.ciphertext and "alice" not in p.ciphertext


def test_same_payment_twice_gives_different_ciphertexts(system):
    keys, *_ = system
    a = create_packet("alice@demo", "bob@demo", "100", "1234", keys.public_key)
    b = create_packet("alice@demo", "bob@demo", "100", "1234", keys.public_key)
    assert a.ciphertext != b.ciphertext  # fresh nonce + AES key + IV


def test_three_bridges_at_once_settle_exactly_once(system):
    keys, _, ledger, ingest = system
    alice0, bob0 = ledger.balance("alice@demo"), ledger.balance("bob@demo")
    p = create_packet("alice@demo", "bob@demo", "100.00", "1234", keys.public_key)

    outcomes, gate = [], threading.Barrier(3)

    def deliver(node):
        gate.wait()
        outcomes.append(ingest.ingest(p, node, 3).outcome)

    threads = [threading.Thread(target=deliver, args=(f"bridge-{i}",)) for i in range(3)]
    [t.start() for t in threads]
    [t.join(5) for t in threads]

    assert sorted(outcomes) == ["DUPLICATE_DROPPED", "DUPLICATE_DROPPED", "SETTLED"]
    assert ledger.balance("alice@demo") == alice0 - Decimal("100")
    assert ledger.balance("bob@demo") == bob0 + Decimal("100")


def test_hundred_concurrent_duplicates(system):
    keys, _, ledger, ingest = system
    p = create_packet("carol@demo", "dave@demo", "10", "1234", keys.public_key)
    outcomes, gate = [], threading.Barrier(100)

    def deliver(i):
        gate.wait()
        outcomes.append(ingest.ingest(p, f"b{i}", 1).outcome)

    threads = [threading.Thread(target=deliver, args=(i,)) for i in range(100)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert outcomes.count("SETTLED") == 1 and outcomes.count("DUPLICATE_DROPPED") == 99


def test_tampered_ciphertext_is_rejected(system):
    keys, _, ledger, ingest = system
    before = ledger.balance("alice@demo")
    p = create_packet("alice@demo", "bob@demo", "50", "1234", keys.public_key)
    r = ingest.ingest(tamper(p), "bridge-x", 1)
    assert (r.outcome, r.reason) == ("INVALID", "decryption_failed")
    assert ledger.balance("alice@demo") == before


def test_stale_packet_is_rejected(system):
    keys, _, _, ingest = system
    p = create_packet("alice@demo", "bob@demo", "50", "1234", keys.public_key,
                      signed_at=now_ms() - 2 * 86_400_000)
    r = ingest.ingest(p, "bridge-x", 1)
    assert (r.outcome, r.reason) == ("INVALID", "stale_packet")


def test_future_dated_packet_is_rejected(system):
    keys, _, _, ingest = system
    p = create_packet("alice@demo", "bob@demo", "50", "1234", keys.public_key,
                      signed_at=now_ms() + 3_600_000)
    assert ingest.ingest(p, "bridge-x", 1).reason == "future_dated"


def test_insufficient_balance_is_recorded_as_rejected(system):
    keys, _, ledger, ingest = system
    p = create_packet("dave@demo", "alice@demo", "99999", "1234", keys.public_key)
    r = ingest.ingest(p, "bridge-x", 1)
    assert r.outcome == "REJECTED"
    assert ledger.balance("dave@demo") == Decimal("500.00")
    assert ledger.recent_transactions(1)[0]["status"] == "REJECTED"


def test_wrong_server_key_cannot_decrypt(system):
    _, _, _, ingest = system
    other = ServerKeyHolder()
    p = create_packet("alice@demo", "bob@demo", "10", "1234", other.public_key)
    assert ingest.ingest(p, "bridge-x", 1).outcome == "INVALID"


def test_gossip_spreads_and_respects_ttl(system):
    keys, *_ = system
    mesh = MeshSimulator()
    mesh.inject("phone-alice", create_packet("alice@demo", "bob@demo", "1", "1",
                                             keys.public_key, ttl=1))
    assert mesh.gossip_once() == 4           # 1 hop reaches all 4 others
    assert set(mesh.device_counts().values()) == {1}
    assert mesh.gossip_once() == 0           # nothing new to share
    assert len(mesh.collect_bridge_uploads()) == 1


def test_ttl_zero_packet_does_not_move(system):
    keys, *_ = system
    mesh = MeshSimulator()
    mesh.inject("phone-alice", create_packet("alice@demo", "bob@demo", "1", "1",
                                             keys.public_key, ttl=0))
    assert mesh.gossip_once() == 0
