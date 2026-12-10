"""Zero-dependency Solana Mainnet JSON-RPC probe with deterministic fallback."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from decimal import Decimal
from typing import Any, Callable, Sequence

from .core import (
    BASE_SIGNATURE_LAMPORTS,
    DEFAULT_BENCHMARK_SNAPSHOT,
    NetworkFeeSnapshot,
    SPL_TOKEN_ACCOUNT_BYTES,
)

MAINNET_RPC_URL = "https://api.mainnet-beta.solana.com"

# Hot DeFi accounts (USDC Mint + Jupiter v6 Aggregator). Querying getRecentPrioritizationFees
# with an empty list returns the global minimum (often 0); scoping to real writable DeFi
# accounts surfaces actual congestion priority fees.
DEFAULT_DEFI_ACCOUNTS: tuple[str, ...] = (
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
)


def _post_jsonrpc(endpoint: str, method: str, params: list[Any], timeout: float) -> Any:
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "solguard-ev/0.2 (+https://github.com/superteam-vn-winter-challenge)",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error" in data:
        raise RuntimeError(f"Solana RPC error on {method}: {data['error']}")
    return data["result"]


def _percentile(values: Sequence[int], pct: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * pct)))
    return ordered[idx]


def fetch_mainnet_snapshot(
    *,
    endpoint: str = MAINNET_RPC_URL,
    sol_price_usd: Decimal = Decimal("150.00"),
    accounts: Sequence[str] = DEFAULT_DEFI_ACCOUNTS,
    percentile: float = 0.90,
    timeout: float = 8.0,
    fallback: NetworkFeeSnapshot = DEFAULT_BENCHMARK_SNAPSHOT,
    rpc_caller: Callable[[str, str, list[Any], float], Any] | None = None,
) -> NetworkFeeSnapshot:
    """Fetch live slot, SPL ATA rent exemption (165 bytes), and account-scoped priority fees.

    Falls back cleanly to the deterministic benchmark fixture if RPC is unreachable or rate-limited.
    """
    caller = rpc_caller or _post_jsonrpc
    scoped = tuple(accounts)
    try:
        slot = int(caller(endpoint, "getSlot", [], timeout))
        ata_rent = int(caller(endpoint, "getMinimumBalanceForRentExemption", [SPL_TOKEN_ACCOUNT_BYTES], timeout))
        fee_rows = caller(endpoint, "getRecentPrioritizationFees", [list(scoped)] if scoped else [], timeout)
        fee_values = [int(row["prioritizationFee"]) for row in fee_rows if isinstance(row, dict)]
        priority_fee = _percentile(fee_values, percentile)
        return NetworkFeeSnapshot(
            source=f"solana-mainnet-rpc(p{int(percentile * 100)})",
            slot=slot,
            sol_price_usd=sol_price_usd,
            ata_rent_lamports=ata_rent,
            priority_fee_microlamports_per_cu=priority_fee,
            base_sig_lamports=BASE_SIGNATURE_LAMPORTS,
            rpc_endpoint=endpoint,
            scoped_accounts=scoped,
            live_rpc=True,
        )
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, KeyError, ValueError, json.JSONDecodeError) as exc:
        return NetworkFeeSnapshot(
            source=f"fallback-fixture({type(exc).__name__})",
            slot=fallback.slot,
            sol_price_usd=sol_price_usd,
            ata_rent_lamports=fallback.ata_rent_lamports,
            priority_fee_microlamports_per_cu=fallback.priority_fee_microlamports_per_cu,
            base_sig_lamports=fallback.base_sig_lamports,
            rpc_endpoint=f"fallback://{fallback.source}",
            scoped_accounts=scoped,
            live_rpc=False,
        )
