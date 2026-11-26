"""Software simulation of the Bluetooth mesh.

Each VirtualDevice is a phone. A gossip round copies every packet a device
holds to every other device "in range" (here: everyone), decrementing TTL per
hop. Devices with internet are *bridges*: on flush they upload what they hold.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from .models import MeshPacket


@dataclass
class VirtualDevice:
    device_id: str
    has_internet: bool
    held: dict[str, MeshPacket] = field(default_factory=dict)

    def hold(self, packet: MeshPacket) -> None:
        self.held.setdefault(packet.packet_id, packet)  # first copy wins

    def holds(self, packet_id: str) -> bool:
        return packet_id in self.held


@dataclass(frozen=True)
class BridgeUpload:
    bridge_node_id: str
    packet: MeshPacket


DEFAULT_DEVICES = [
    # 4 phones in a basement with no signal ...
    ("phone-alice", False),
    ("phone-stranger1", False),
    ("phone-stranger2", False),
    ("phone-stranger3", False),
    # ... and 1 phone that will walk outside and get 4G.
    ("phone-bridge", True),
]


class MeshSimulator:
    def __init__(self, devices: list[tuple[str, bool]] | None = None) -> None:
        self._lock = threading.Lock()
        self.devices: dict[str, VirtualDevice] = {
            dev_id: VirtualDevice(dev_id, online)
            for dev_id, online in (devices or DEFAULT_DEVICES)
        }

    def inject(self, device_id: str, packet: MeshPacket) -> None:
        """The sender drops a packet into the mesh via their own phone."""
        with self._lock:
            if device_id not in self.devices:
                raise ValueError(f"unknown device: {device_id}")
            self.devices[device_id].hold(packet)

    def gossip_once(self) -> int:
        """One round: everyone shares with everyone. Returns number of transfers.

        We snapshot holdings first so a packet moves at most ONE hop per round.
        """
        transfers = 0
        with self._lock:
            snapshot = {d.device_id: list(d.held.values()) for d in self.devices.values()}
            for src_id, packets in snapshot.items():
                for pkt in packets:
                    if pkt.ttl <= 0:
                        continue  # hop budget used up — stays put
                    for dst in self.devices.values():
                        if dst.device_id == src_id or dst.holds(pkt.packet_id):
                            continue
                        dst.hold(pkt.hop())
                        transfers += 1
        return transfers

    def collect_bridge_uploads(self) -> list[BridgeUpload]:
        with self._lock:
            return [BridgeUpload(d.device_id, p)
                    for d in self.devices.values() if d.has_internet
                    for p in d.held.values()]

    def device_counts(self) -> dict[str, int]:
        with self._lock:
            return {d.device_id: len(d.held) for d in self.devices.values()}

    def state(self) -> list[dict]:
        with self._lock:
            return [{
                "deviceId": d.device_id,
                "hasInternet": d.has_internet,
                "packetCount": len(d.held),
                "packetIds": [pid[:8] for pid in d.held],
            } for d in self.devices.values()]

    def reset(self) -> None:
        with self._lock:
            for d in self.devices.values():
                d.held.clear()
