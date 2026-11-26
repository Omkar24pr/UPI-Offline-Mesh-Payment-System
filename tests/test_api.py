"""End-to-end through the HTTP API, exactly as the dashboard drives it."""

from fastapi.testclient import TestClient

from upimesh.api import create_app


def test_full_demo_flow():
    c = TestClient(create_app())
    assert c.get("/").status_code == 200
    assert c.get("/api/server-key").json()["publicKey"]

    r = c.post("/api/demo/send", json={"senderVpa": "alice@demo", "receiverVpa": "bob@demo",
                                       "amount": 500, "pin": "1234"}).json()
    assert r["injectedAt"] == "phone-alice"

    assert c.post("/api/mesh/gossip").json()["transfers"] == 4
    flush = c.post("/api/mesh/flush").json()
    assert [x["outcome"] for x in flush["results"]] == ["SETTLED"]

    accts = {a["vpa"]: a["balance"] for a in c.get("/api/accounts").json()}
    assert accts["alice@demo"] == "4500.00" and accts["bob@demo"] == "1500.00"

    # Flushing again: the bridge still holds the packet -> duplicate
    again = c.post("/api/mesh/flush").json()
    assert again["results"][0]["outcome"] == "DUPLICATE_DROPPED"
    assert len(c.get("/api/transactions").json()) == 1


def test_bridge_ingest_endpoint_rejects_garbage():
    c = TestClient(create_app())
    r = c.post("/api/bridge/ingest",
               headers={"X-Bridge-Node-Id": "phone-42", "X-Hop-Count": "3"},
               json={"packetId": "x", "ttl": 2, "createdAt": 0, "ciphertext": "bm9wZQ=="})
    assert r.json()["outcome"] == "INVALID"
