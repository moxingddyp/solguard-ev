"""SolGuard EV — Solana Micro-Capital Net-EV & Hidden-Fee Pre-Sign Gate."""

from .core import (
    DEFAULT_BENCHMARK_SNAPSHOT,
    NetworkFeeSnapshot,
    SolGuardResult,
    TradeQuoteInput,
    evaluate_trade,
    naive_float_quote_usd,
)
from .rpc import fetch_mainnet_snapshot

__all__ = [
    "DEFAULT_BENCHMARK_SNAPSHOT",
    "NetworkFeeSnapshot",
    "SolGuardResult",
    "TradeQuoteInput",
    "evaluate_trade",
    "fetch_mainnet_snapshot",
    "naive_float_quote_usd",
]
__version__ = "0.2.0"
