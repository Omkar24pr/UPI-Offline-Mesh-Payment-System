"""Runtime settings. Override any of them with environment variables."""

import os

# How long a packet hash is remembered by the idempotency cache.
IDEMPOTENCY_TTL_SECONDS = int(os.getenv("UPI_IDEMPOTENCY_TTL_SECONDS", "86400"))

# Anything signed longer ago than this is rejected as a replay.
PACKET_MAX_AGE_SECONDS = int(os.getenv("UPI_PACKET_MAX_AGE_SECONDS", "86400"))

# Packets "signed in the future" beyond this tolerance are rejected (clock skew).
CLOCK_SKEW_TOLERANCE_SECONDS = 300

# Default hop budget for a new packet.
DEFAULT_TTL = 5

# Server port for `python run.py`.
PORT = int(os.getenv("PORT", "8080"))

# SQLite file. ":memory:" = fresh ledger on every start (like the H2 DB in the original).
DB_PATH = os.getenv("UPI_DB_PATH", ":memory:")
