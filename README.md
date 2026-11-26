<div align="center">

# 📡 UPI Offline Mesh

### Send money with **zero internet**: encrypted payments hop phone-to-phone until one of them finds a signal.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![Crypto](https://img.shields.io/badge/RSA--2048%20%2B%20AES--256--GCM-hybrid%20encryption-8A2BE2)
![Tests](https://img.shields.io/badge/tests-13%20passing-2ea043)

<img src="docs/dashboard.png" alt="Live dashboard" width="850">

</div>

---

## 💡 The idea

You're in a basement, a metro tunnel or a crowded stadium, and you have **no signal**. You want to pay your friend ₹500.

1. 📱 **Your phone encrypts the payment** so that only the bank server can read it.
2. 📶 It **broadcasts the packet over Bluetooth** to nearby phones. They can't read it, but they carry it.
3. 🔁 The packet **hops from phone to phone** (gossip protocol).
4. 🌐 As soon as **any** carrier phone gets 4G, it quietly **uploads** the packet.
5. 🏦 The server **decrypts it, removes duplicates and settles it exactly once**.

This repo has the **backend** for that system and a **software simulation of the mesh**, so you can demo the whole flow on one laptop with no Bluetooth hardware.

> 🧠 A precise name for this design is **"mesh-routed deferred settlement"**. Read [Limitations](#%EF%B8%8F-honest-limitations) to see why it is not "real-time offline UPI".

---

## ✨ What it proves

| | Guarantee | How |
|---|---|---|
| 🔒 | **Strangers can carry your payment without reading or changing it** | Hybrid **RSA-OAEP + AES-256-GCM** encryption |
| 🎯 | **Settles exactly once**, even when 100 phones upload the same packet at the same moment | Atomic **check-and-set** on `SHA-256(ciphertext)` |
| 🛡️ | **Tampered and replayed packets are rejected** before they reach the ledger | GCM auth tag, a freshness window and a per-payment nonce |

---

## 🚀 Quick start

```bash
git clone https://github.com/<your-username>/upi-offline-mesh.git
cd upi-offline-mesh

python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate

pip install -r requirements.txt
```

### Option A: Live dashboard 🖥️

```bash
python run.py
```
Open **http://localhost:8080**, then:

1. **📤 Inject into Mesh**: Alice's phone encrypts the payment.
2. **🔄 Run Gossip Round**: the packet spreads to every phone.
3. **📡 Bridges Upload to Backend**: the 4G phone uploads it. Watch the balances change.
4. Click **📡 Upload** again. The result is `DUPLICATE_DROPPED`, so nobody is charged twice.

Interactive API docs (Swagger) are at **http://localhost:8080/docs**.

### Option B: One-command terminal demo ⚡

```bash
python demo_cli.py
```

<img src="docs/terminal-demo.png" alt="Terminal demo" width="700">

### Run the tests 🧪

```bash
pytest -v
```

---

## 🏗️ Architecture

```mermaid
flowchart LR
    subgraph OFFLINE["🚫 Basement — no internet"]
        A["📱 Alice<br/><i>encrypts payment</i>"] -- Bluetooth --> S1["📱 Stranger 1"]
        S1 -- Bluetooth --> S2["📱 Stranger 2"]
        A -- Bluetooth --> S2
    end
    S2 -- Bluetooth --> B["📱 Bridge phone<br/><i>walks outside → 4G</i>"]
    B -- "HTTPS POST<br/>/api/bridge/ingest" --> SRV

    subgraph SRV["🏦 Backend (this repo)"]
        direction TB
        H["① SHA-256 of ciphertext"] --> I{"② Already seen?"}
        I -- yes --> DUP["🟡 DUPLICATE_DROPPED"]
        I -- no --> D{"③ Decrypt + verify<br/>GCM tag"}
        D -- fails --> INV["🔴 INVALID"]
        D -- ok --> F{"④ Signed within 24h?"}
        F -- no --> INV
        F -- yes --> L["⑤ Atomic debit + credit"]
        L --> OK["🟢 SETTLED"]
    end
```

### 📦 What a packet looks like

```mermaid
flowchart LR
    subgraph P["MeshPacket (what relays see)"]
        direction LR
        O["packetId · ttl · createdAt<br/><i>readable, used for routing</i>"]
        C["ciphertext 🔒<br/><i>opaque blob</i>"]
    end
    C --- W["256 B<br/>RSA-wrapped AES key"] --- IV["12 B<br/>IV"] --- G["AES-GCM( payment JSON )<br/>+ 16 B auth tag"]
```

The encrypted part contains `sender_vpa`, `receiver_vpa`, `amount`, `pin_hash`, `nonce` and `signed_at`.

---

## 🧩 The three hard problems

<details open>
<summary><b>1. 🔒 Untrusted intermediaries: "a stranger's phone is carrying my money"</b></summary>

<br>

**Hybrid encryption** is the same pattern TLS, PGP and Signal use:

1. Generate a fresh **AES-256 key** for this one packet.
2. Encrypt the payment JSON with **AES-GCM**, which is fast and **authenticated**.
3. Encrypt only that AES key with the server's **RSA-2048 public key** (OAEP-SHA256).

Why not RSA alone? RSA-2048 can encrypt only about 190 bytes, and the payload is larger than that.

Why GCM? If a relay flips **one bit**, the authentication tag no longer verifies and decryption fails. The server never processes modified data.

📄 [`upimesh/crypto.py`](upimesh/crypto.py)
</details>

<details>
<summary><b>2. 🎯 The duplicate storm: "3 bridges upload the same packet at once"</b></summary>

<br>

If all three uploads were processed, Alice would pay ₹1500 instead of ₹500.

The server's **very first step** is to compute `SHA-256(ciphertext)` and try to *claim* it:

```python
with self._lock:                     # check + set as ONE atomic step
    if packet_hash in self._seen:
        return False                 # someone beat us → duplicate
    self._seen[packet_hash] = now
    return True                      # we're first → proceed
```

Only the first claimer goes on to decrypt and settle. The test suite fires **100 threads** at the same packet and asserts that exactly one settles.

**Why hash the ciphertext instead of `packetId`?**
- A relay could rewrite `packetId`, which makes it a weak key.
- Dedup happens **before** the expensive RSA decrypt.
- Every honest copy of a packet is byte-identical, so every copy gives the same hash.

**Defense in depth:** `transactions.packet_hash` is `UNIQUE` in the database too.

In production the cache becomes Redis `SET key NX EX 86400`, which has the same semantics across many servers.

📄 [`upimesh/idempotency.py`](upimesh/idempotency.py) · [`upimesh/ingestion.py`](upimesh/ingestion.py)
</details>

<details>
<summary><b>3. 🛡️ Replay attacks: "someone resends an old packet next month"</b></summary>

<br>

- **`signed_at`** sits *inside* the encrypted payload. The server rejects anything older than 24h, or more than 5 minutes in the future. An attacker can't change it without breaking the GCM tag.
- **`nonce`** (a UUID) makes every payment unique. Alice paying Bob ₹100 twice on purpose gives two different ciphertexts, so both settle. A **replay** is byte-identical, so it is dropped as a duplicate.

</details>

---

## 📁 Project structure

```
upi-offline-mesh/
├── run.py                  ▶ start the web server + dashboard
├── demo_cli.py             ▶ terminal walkthrough of every guarantee
├── requirements.txt
├── templates/
│   └── dashboard.html      Live demo UI
├── upimesh/
│   ├── config.py           Tunables (TTLs, port, DB path) — env-overridable
│   ├── models.py           PaymentInstruction (secret) · MeshPacket (wire format)
│   ├── crypto.py           RSA-OAEP + AES-256-GCM encrypt / decrypt / hash
│   ├── sender.py           Simulates the sender's phone building a packet
│   ├── mesh.py             Virtual phones + gossip protocol
│   ├── idempotency.py      Atomic "seen this hash?" cache (≈ Redis SETNX)
│   ├── ingestion.py        ⭐ The pipeline: hash → claim → decrypt → fresh? → settle
│   ├── ledger.py           SQLite accounts + transactions, atomic settlement
│   └── api.py              FastAPI routes
├── tests/
│   ├── test_core.py        Crypto, tamper, replay, 3- and 100-thread duplicate storms
│   └── test_api.py         Full demo flow over HTTP
└── docs/                   Screenshots
```

---

## 🔌 API reference

| Method | Endpoint | Purpose |
|:--:|---|---|
| `GET` | `/` | Live dashboard |
| `GET` | `/docs` | Swagger UI (auto-generated) |
| `GET` | `/api/server-key` | Server RSA public key (base64 DER) |
| `GET` | `/api/accounts` | Accounts and balances |
| `GET` | `/api/transactions` | Last 20 ledger entries |
| `GET` | `/api/mesh/state` | What every virtual phone is holding |
| `POST` | `/api/demo/send` | Simulate a sender phone: encrypt and inject |
| `POST` | `/api/mesh/gossip` | Run one gossip round |
| `POST` | `/api/mesh/flush` | All bridges upload **in parallel** |
| `POST` | `/api/mesh/reset` | Clear the mesh and the idempotency cache |
| `POST` | `/api/bridge/ingest` | ⭐ **Production endpoint** that real bridge phones call |

<details>
<summary><b>Example: <code>POST /api/bridge/ingest</code></b></summary>

```http
POST /api/bridge/ingest
Content-Type: application/json
X-Bridge-Node-Id: phone-bridge-42
X-Hop-Count: 3

{
  "packetId": "550e8400-e29b-41d4-a716-446655440000",
  "ttl": 2,
  "createdAt": 1730000000000,
  "ciphertext": "base64-RSA-and-AES-blob..."
}
```

```json
{
  "outcome": "SETTLED",
  "packetHash": "a3f8c9...",
  "reason": null,
  "transactionId": 42
}
```

| `outcome` | Meaning |
|---|---|
| 🟢 `SETTLED` | Money moved |
| 🔴 `REJECTED` | Valid packet, but the sender had insufficient balance (recorded in the ledger) |
| 🟡 `DUPLICATE_DROPPED` | Already processed, so it was ignored |
| 🔴 `INVALID` | `decryption_failed`, `stale_packet`, `future_dated` or an unknown VPA |
</details>

---

## 🧪 Tests

```
tests/test_core.py::test_encrypt_decrypt_round_trip                  PASSED
tests/test_core.py::test_same_payment_twice_gives_different_ciphertexts PASSED
tests/test_core.py::test_three_bridges_at_once_settle_exactly_once   PASSED
tests/test_core.py::test_hundred_concurrent_duplicates               PASSED
tests/test_core.py::test_tampered_ciphertext_is_rejected             PASSED
tests/test_core.py::test_stale_packet_is_rejected                    PASSED
tests/test_core.py::test_future_dated_packet_is_rejected             PASSED
tests/test_core.py::test_insufficient_balance_is_recorded_as_rejected PASSED
tests/test_core.py::test_wrong_server_key_cannot_decrypt             PASSED
tests/test_core.py::test_gossip_spreads_and_respects_ttl             PASSED
tests/test_core.py::test_ttl_zero_packet_does_not_move               PASSED
tests/test_api.py::test_full_demo_flow                               PASSED
tests/test_api.py::test_bridge_ingest_endpoint_rejects_garbage       PASSED
```

---

## 🏭 Demo vs. production

| In this demo | In production |
|---|---|
| SQLite (in-memory) | PostgreSQL with replicas / the bank's core system |
| Python dict + lock for idempotency | Redis `SET NX EX` |
| New RSA key on every start | Private key in an **HSM / KMS**; public key cached on phones |
| `sender.py` runs on the server | The same logic in an Android (Kotlin) app |
| Simulated mesh | Real **BLE GATT** / Wi-Fi Direct |
| Own ledger | Integration with **NPCI** / bank rails |
| No auth on `/bridge/ingest` | Mutual TLS / signed bridge certificates, rate limits |

The cryptography and idempotency logic is already close to production quality. The infrastructure around it is what would change.

---

## ⚠️ Honest limitations

These come from the concept itself ("no internet anywhere in the chain"), not from bugs:

1. **The receiver can't verify funds offline.** "₹500 sent" is an IOU until it settles. If the balance is short, the payment becomes `REJECTED` later.
2. **Offline double-spending is possible.** A sender with ₹500 could pay two people in two basements, and only the first packet to arrive wins. Real **UPI Lite** handles this with a pre-funded, hardware-backed wallet.
3. **Real Bluetooth meshes are hard.** Android throttles background BLE, and iOS restricts peripheral mode.
4. **Metadata and privacy.** Strangers can't read your packet, but carrying it is still a footprint.

---

## 🗺️ Possible extensions

- [ ] Sender **digital signatures** (Ed25519), so the server can verify who created the packet
- [ ] **Pre-funded offline wallet** to fix the double-spend problem
- [ ] Redis-backed idempotency and a multi-instance deployment with Docker Compose
- [ ] Android prototype using BLE

---

## 🙏 Credits

This is a Python port of [perryvegehan/UPI_Without_Internet](https://github.com/perryvegehan/UPI_Without_Internet), which was originally written in Java with Spring Boot. It keeps the same design and wire format, with a few additions:

- Insufficient-balance payments now return `REJECTED`. The original reported them as `SETTLED` while recording them as rejected.
- Money is stored as integer paise, so there are no float rounding errors.
- A sender cannot pay themselves.
- New tests: a 100-thread duplicate storm, replay, future-dated packets, wrong key and TTL.
- A one-command terminal demo.

<div align="center"><sub>Built as a learning project on payment systems, applied cryptography and distributed idempotency.</sub></div>
