"""Versioned constants for FreezeFrame graph intelligence (SRS GR-01..GR-06, DET-01..DET-02)."""

from datetime import timedelta
from fractions import Fraction
from typing import Final

# Version tag emitted in Detection results and reports.
DETECTOR_VERSION: Final[str] = "graph-intelligence-v1"

# DET-01 / DET-02 rolling windows.
RELAY_WINDOW: Final[timedelta] = timedelta(minutes=15)
GROUP_WINDOW: Final[timedelta] = timedelta(minutes=60)

# DET-01 inclusive rapid-relay forwarding ratio bounds (50% to 125%).
RELAY_RATIO_MIN: Final[Fraction] = Fraction(1, 2)
RELAY_RATIO_MAX: Final[Fraction] = Fraction(5, 4)

# GR-05 strict multi-hop tracing bounds per starting account.
MULTI_HOP_MAX_HOPS: Final[int] = 6
MULTI_HOP_MAX_TRANSFERS: Final[int] = 200

# Global pairwise safety budget for relay enumeration on dense graphs.
RELAY_SCAN_EDGE_LIMIT: Final[int] = 200
RELAY_GLOBAL_BUDGET: Final[int] = 200_000

# GR-06 risk proximity decay factor (0.5 ** shortest_valid_ordered_hop_count).
RISK_PROXIMITY_DECAY: Final[Fraction] = Fraction(1, 2)
RISK_PROXIMITY_DISCLAIMER: Final[str] = (
    "Risk proximity equals 0.5 ** shortest_valid_ordered_hop_count from a flagged anchor. "
    "Alternative paths are never summed. This is graph distance proximity, NOT a fraud "
    "probability or predicted risk score."
)

# GR-02 deterministic Louvain defaults.
DEFAULT_LOUVAIN_SEED: Final[int] = 42
DEFAULT_LOUVAIN_MAX_PASSES: Final[int] = 20
DEFAULT_LOUVAIN_MAX_LEVELS: Final[int] = 10

# Contextual pattern thresholds (heuristics; never proof of wrongdoing alone).
FAN_IN_MIN_SENDERS: Final[int] = 3
FAN_OUT_MIN_RECEIVERS: Final[int] = 3
SPLIT_MIN_OUTGOING: Final[int] = 2
MERCHANT_MIN_SENDERS: Final[int] = 4
MERCHANT_SETTLEMENT_RATIO_MIN: Final[Fraction] = Fraction(1, 2)
MERCHANT_SETTLEMENT_RATIO_MAX: Final[Fraction] = Fraction(5, 4)
