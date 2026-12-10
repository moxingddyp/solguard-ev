"""SolGuard EV — Solana Micro-Capital Net-EV & Hidden-Fee Pre-Sign Gate."""

from .core import (
    DEFAULT_BENCHMARK_SNAPSHOT,
    VALID_ROUTE_MODES,
    NetworkFeeSnapshot,
    SolGuardResult,
    TradeQuoteInput,
    evaluate_trade,
    naive_float_quote_usd,
)
from .jupiter import (
    JupiterRouteSummary,
    load_jupiter_v6_quote_file,
    parse_jupiter_v6_quote,
)
from .rpc import fetch_mainnet_snapshot
from .session import (
    SessionConfig,
    SessionDrawdownGuard,
    SessionStepRecord,
)

__all__ = [
    "DEFAULT_BENCHMARK_SNAPSHOT",
    "VALID_ROUTE_MODES",
    "JupiterRouteSummary",
    "NetworkFeeSnapshot",
    "SessionConfig",
    "SessionDrawdownGuard",
    "SessionStepRecord",
    "SolGuardResult",
    "TradeQuoteInput",
    "evaluate_trade",
    "fetch_mainnet_snapshot",
    "load_jupiter_v6_quote_file",
    "naive_float_quote_usd",
    "parse_jupiter_v6_quote",
]
__version__ = "0.2.0"
