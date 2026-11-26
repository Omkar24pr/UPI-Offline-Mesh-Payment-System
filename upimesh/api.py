"""FastAPI app: REST endpoints + the live dashboard.

Endpoint groups:
  /api/server-key          public key for (simulated) sender phones
  /api/demo/send           simulate a sender phone: encrypt + inject
  /api/mesh/*              mesh simulator (state, gossip, flush, reset)
  /api/bridge/ingest       THE production endpoint real bridge phones would hit
  /api/accounts, /api/transactions   for the dashboard
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import config
from .crypto import HybridCrypto, ServerKeyHolder
from .idempotency import IdempotencyCache
from .ingestion import BridgeIngestionService
from .ledger import Ledger
from .mesh import MeshSimulator
from .models import MeshPacket
from .sender import create_packet

DASHBOARD = Path(__file__).resolve().parent.parent / "templates" / "dashboard.html"


class DemoSendRequest(BaseModel):
    senderVpa: str
    receiverVpa: str
    amount: Decimal = Field(gt=0)
    pin: str
    ttl: int = config.DEFAULT_TTL
    startDevice: str = "phone-alice"


class MeshPacketIn(BaseModel):
    packetId: str = Field(min_length=1)
    ttl: int = Field(ge=0)
    createdAt: int
    ciphertext: str = Field(min_length=1)


def create_app(db_path: str = config.DB_PATH) -> FastAPI:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-5s %(name)s - %(message)s")

    keys = ServerKeyHolder()
    crypto = HybridCrypto(keys)
    cache = IdempotencyCache(config.IDEMPOTENCY_TTL_SECONDS)
    ledger = Ledger(db_path)
    mesh = MeshSimulator()
    ingestion = BridgeIngestionService(crypto, cache, ledger)

    app = FastAPI(title="UPI Offline Mesh", version="1.0.0",
                  description="Offline UPI payments routed through a simulated Bluetooth mesh.")
    # Expose services for tests and the CLI demo.
    app.state.keys, app.state.ledger, app.state.mesh = keys, ledger, mesh
    app.state.cache, app.state.ingestion = cache, ingestion

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def dashboard() -> str:
        return DASHBOARD.read_text(encoding="utf-8")

    @app.get("/api/server-key")
    def server_key() -> dict:
        return {"publicKey": keys.public_key_base64(),
                "algorithm": "RSA-2048 / OAEP-SHA256",
                "hybridScheme": "RSA-OAEP encrypts an AES-256-GCM session key"}

    @app.post("/api/demo/send")
    def demo_send(req: DemoSendRequest) -> dict:
        packet = create_packet(req.senderVpa, req.receiverVpa, req.amount, req.pin,
                               keys.public_key, ttl=req.ttl)
        try:
            mesh.inject(req.startDevice, packet)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"packetId": packet.packet_id,
                "ciphertextPreview": packet.ciphertext[:64] + "...",
                "ttl": packet.ttl, "injectedAt": req.startDevice}

    @app.get("/api/mesh/state")
    def mesh_state() -> dict:
        return {"devices": mesh.state(), "idempotencyCacheSize": cache.size()}

    @app.post("/api/mesh/gossip")
    def mesh_gossip() -> dict:
        return {"transfers": mesh.gossip_once(), "deviceCounts": mesh.device_counts()}

    @app.post("/api/mesh/flush")
    def mesh_flush() -> dict:
        """All bridges get 4G at the same moment and upload IN PARALLEL —
        this is the duplicate-storm the idempotency layer must survive."""
        uploads = mesh.collect_bridge_uploads()

        def run(up):
            r = ingestion.ingest(up.packet, up.bridge_node_id,
                                 config.DEFAULT_TTL - up.packet.ttl)
            return {"bridgeNode": up.bridge_node_id, "packetId": up.packet.packet_id[:8],
                    "outcome": r.outcome, "reason": r.reason or "",
                    "transactionId": r.transactionId if r.transactionId is not None else -1}

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(run, uploads))
        return {"uploadsAttempted": len(uploads), "results": results}

    @app.post("/api/mesh/reset")
    def mesh_reset() -> dict:
        mesh.reset()
        cache.clear()
        return {"status": "mesh and idempotency cache cleared"}

    @app.post("/api/bridge/ingest")
    def bridge_ingest(packet: MeshPacketIn,
                      x_bridge_node_id: str = Header("unknown"),
                      x_hop_count: int = Header(0)) -> dict:
        """THE production endpoint: a real bridge phone POSTs here when online."""
        p = MeshPacket(packet.packetId, packet.ttl, packet.createdAt, packet.ciphertext)
        return ingestion.ingest(p, x_bridge_node_id, x_hop_count).to_dict()

    @app.get("/api/accounts")
    def accounts() -> list[dict]:
        return ledger.list_accounts()

    @app.get("/api/transactions")
    def transactions() -> list[dict]:
        return ledger.recent_transactions(20)

    return app
