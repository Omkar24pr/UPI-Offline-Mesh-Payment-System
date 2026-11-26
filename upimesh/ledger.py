"""The bank side: accounts, the transaction ledger, and settlement.

Storage is SQLite (built into Python — zero setup). Money is stored as integer
paise so there are never floating-point rounding errors.

Safety layers:
  * settle() runs inside one DB transaction: debit + credit + ledger row
    all happen, or none do.
  * transactions.packet_hash has a UNIQUE constraint — a last line of defence
    if the idempotency cache were ever bypassed.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from decimal import Decimal

from .models import PaymentInstruction

SEED_ACCOUNTS = [
    ("alice@demo", "Alice", Decimal("5000.00")),
    ("bob@demo", "Bob", Decimal("1000.00")),
    ("carol@demo", "Carol", Decimal("2500.00")),
    ("dave@demo", "Dave", Decimal("500.00")),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    vpa          TEXT PRIMARY KEY,
    holder_name  TEXT    NOT NULL,
    balance_paise INTEGER NOT NULL CHECK (balance_paise >= 0)
);
CREATE TABLE IF NOT EXISTS transactions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    packet_hash    TEXT    NOT NULL UNIQUE,
    sender_vpa     TEXT    NOT NULL,
    receiver_vpa   TEXT    NOT NULL,
    amount_paise   INTEGER NOT NULL,
    signed_at      INTEGER NOT NULL,
    settled_at     INTEGER NOT NULL,
    bridge_node_id TEXT    NOT NULL,
    hop_count      INTEGER NOT NULL,
    status         TEXT    NOT NULL CHECK (status IN ('SETTLED', 'REJECTED'))
);
"""


def to_paise(amount: Decimal) -> int:
    return int((amount * 100).to_integral_value())


def from_paise(paise: int) -> str:
    return f"{Decimal(paise) / 100:.2f}"


@dataclass
class SettlementRecord:
    id: int
    status: str  # SETTLED | REJECTED


class Ledger:
    def __init__(self, db_path: str = ":memory:") -> None:
        self._db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()  # one writer at a time
        self._db.executescript(SCHEMA)
        self._seed()

    def _seed(self) -> None:
        with self._lock:
            (count,) = self._db.execute("SELECT COUNT(*) FROM accounts").fetchone()
            if count == 0:
                self._db.executemany(
                    "INSERT INTO accounts VALUES (?, ?, ?)",
                    [(v, n, to_paise(b)) for v, n, b in SEED_ACCOUNTS],
                )

    # ------------------------------------------------------------- settlement
    def settle(self, ins: PaymentInstruction, packet_hash: str,
               bridge_node_id: str, hop_count: int) -> SettlementRecord:
        amount = to_paise(ins.amount)
        if amount <= 0:
            raise ValueError("amount must be positive")
        if ins.sender_vpa == ins.receiver_vpa:
            raise ValueError("sender and receiver must differ")

        with self._lock:
            cur = self._db.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                sender = cur.execute("SELECT balance_paise FROM accounts WHERE vpa = ?",
                                     (ins.sender_vpa,)).fetchone()
                receiver = cur.execute("SELECT 1 FROM accounts WHERE vpa = ?",
                                       (ins.receiver_vpa,)).fetchone()
                if sender is None:
                    raise ValueError(f"unknown sender VPA: {ins.sender_vpa}")
                if receiver is None:
                    raise ValueError(f"unknown receiver VPA: {ins.receiver_vpa}")

                status = "SETTLED" if sender["balance_paise"] >= amount else "REJECTED"
                if status == "SETTLED":
                    cur.execute("UPDATE accounts SET balance_paise = balance_paise - ? WHERE vpa = ?",
                                (amount, ins.sender_vpa))
                    cur.execute("UPDATE accounts SET balance_paise = balance_paise + ? WHERE vpa = ?",
                                (amount, ins.receiver_vpa))

                cur.execute(
                    """INSERT INTO transactions (packet_hash, sender_vpa, receiver_vpa, amount_paise,
                           signed_at, settled_at, bridge_node_id, hop_count, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (packet_hash, ins.sender_vpa, ins.receiver_vpa, amount, ins.signed_at,
                     int(time.time() * 1000), bridge_node_id, hop_count, status),
                )
                tx_id = cur.lastrowid
                cur.execute("COMMIT")
                return SettlementRecord(id=tx_id, status=status)
            except Exception:
                cur.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------------ reads
    def balance(self, vpa: str) -> Decimal:
        with self._lock:
            row = self._db.execute("SELECT balance_paise FROM accounts WHERE vpa = ?",
                                   (vpa,)).fetchone()
        return Decimal(from_paise(row["balance_paise"]))

    def list_accounts(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM accounts ORDER BY vpa").fetchall()
        return [{"vpa": r["vpa"], "holderName": r["holder_name"],
                 "balance": from_paise(r["balance_paise"])} for r in rows]

    def recent_transactions(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM transactions ORDER BY id DESC LIMIT ?",
                                    (limit,)).fetchall()
        return [{
            "id": r["id"], "packetHash": r["packet_hash"],
            "senderVpa": r["sender_vpa"], "receiverVpa": r["receiver_vpa"],
            "amount": from_paise(r["amount_paise"]),
            "signedAt": r["signed_at"], "settledAt": r["settled_at"],
            "bridgeNodeId": r["bridge_node_id"], "hopCount": r["hop_count"],
            "status": r["status"],
        } for r in rows]
