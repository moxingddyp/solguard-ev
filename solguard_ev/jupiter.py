"""Direct Jupiter v6 Quote JSON parser into SolGuard EV TradeQuoteInput."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from .core import BPS_DIVISOR, TradeQuoteInput

KNOWN_MINT_DECIMALS: dict[str, int] = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": 6,  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": 6,  # USDT
    "So11111111111111111111111111111111111111112": 9,   # Wrapped SOL
}


@dataclass(frozen=True)
class JupiterRouteSummary:
    """Extracted route telemetry from a Jupiter v6 /quote response."""

    input_mint: str
    output_mint: str
    in_amount: int
    out_amount: int
    hop_count: int
    amm_labels: tuple[str, ...]
    slippage_bps: Decimal
    price_impact_bps: Decimal
    estimated_cu: int


def _resolve_input_decimals(payload: dict[str, Any], override: int | None) -> int:
    if override is not None:
        if override < 0 or override > 18:
            raise ValueError("input_decimals must be between 0 and 18")
        return override
    mint = str(payload.get("inputMint") or "")
    return KNOWN_MINT_DECIMALS.get(mint, 6)


def parse_jupiter_v6_quote(
    payload: dict[str, Any],
    *,
    label: str | None = None,
    gross_edge_bps: Decimal,
    input_decimals: int | None = None,
    input_usd_price: Decimal = Decimal("1.00"),
    mev_capture_rate: Decimal = Decimal("0.35"),
    base_cu_per_tx: int = 120_000,
    cu_per_hop: int = 65_000,
    drag_per_extra_hop_bps: Decimal = Decimal("8"),
    tx_count: int = 2,
    new_ata_count: int = 0,
    ata_reclaimable: bool = False,
    jito_tip_lamports: int = 0,
    route_mode: str = "auto",
    min_net_ev_usd: Decimal = Decimal("0.01"),
) -> tuple[TradeQuoteInput, JupiterRouteSummary]:
    """Parse a Jupiter v6 quote JSON object into a TradeQuoteInput and route summary.

    Extracts notional size from inAmount + input decimals, counts routePlan hops and AMM
    venues, translates priceImpactPct into surface slippage bps, scales round-trip multi-hop
    drag and Compute Unit budget by hop count, and prices MEV sandwich exposure as a fraction
    of slippage tolerance.
    """
    if not isinstance(payload, dict):
        raise ValueError("Jupiter quote payload must be a JSON object")

    for req_key in ("inAmount", "outAmount", "slippageBps", "routePlan"):
        if req_key not in payload:
            raise ValueError(f"Jupiter quote missing required field: {req_key}")

    route_plan = payload["routePlan"]
    if not isinstance(route_plan, list) or len(route_plan) == 0:
        raise ValueError("Jupiter quote routePlan must be a non-empty list")

    in_amount = int(str(payload["inAmount"]))
    out_amount = int(str(payload["outAmount"]))
    if in_amount <= 0 or out_amount <= 0:
        raise ValueError("Jupiter quote inAmount and outAmount must be positive")

    slippage_bps = Decimal(str(payload["slippageBps"]))
    if slippage_bps < 0:
        raise ValueError("Jupiter quote slippageBps cannot be negative")

    if input_usd_price <= 0:
        raise ValueError("input_usd_price must be positive")
    if mev_capture_rate < 0:
        raise ValueError("mev_capture_rate cannot be negative")

    decimals = _resolve_input_decimals(payload, input_decimals)
    scale = Decimal(10) ** decimals
    notional_usd = (Decimal(in_amount) / scale) * input_usd_price

    raw_impact_pct = abs(Decimal(str(payload.get("priceImpactPct", "0"))))
    price_impact_bps = (raw_impact_pct * BPS_DIVISOR).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    labels: list[str] = []
    for idx, step in enumerate(route_plan):
        if not isinstance(step, dict):
            raise ValueError(f"Jupiter routePlan[{idx}] must be an object")
        swap_info = step.get("swapInfo") or {}
        if not isinstance(swap_info, dict):
            raise ValueError(f"Jupiter routePlan[{idx}].swapInfo must be an object")
        lbl = str(swap_info.get("label") or f"Hop-{idx + 1}")
        labels.append(lbl)

    hop_count = len(route_plan)
    extra_hops = max(0, hop_count - 1)
    multihop_drag_bps = Decimal(extra_hops) * drag_per_extra_hop_bps + Decimal("6")
    mev_exposure_bps = (slippage_bps * mev_capture_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    estimated_cu = base_cu_per_tx + hop_count * cu_per_hop

    summary = JupiterRouteSummary(
        input_mint=str(payload.get("inputMint") or ""),
        output_mint=str(payload.get("outputMint") or ""),
        in_amount=in_amount,
        out_amount=out_amount,
        hop_count=hop_count,
        amm_labels=tuple(labels),
        slippage_bps=slippage_bps,
        price_impact_bps=price_impact_bps,
        estimated_cu=estimated_cu,
    )

    quote_label = label or f"Jupiter v6 {hop_count}-Hop ({' -> '.join(labels)})"
    quote_input = TradeQuoteInput(
        label=quote_label,
        notional_usd=notional_usd,
        gross_edge_bps=Decimal(str(gross_edge_bps)),
        surface_slippage_bps=price_impact_bps,
        multihop_drag_bps=multihop_drag_bps,
        compute_units_per_tx=estimated_cu,
        tx_count=tx_count,
        new_ata_count=new_ata_count,
        ata_reclaimable=ata_reclaimable,
        min_net_ev_usd=Decimal(str(min_net_ev_usd)),
        jito_tip_lamports=jito_tip_lamports,
        mev_exposure_bps=mev_exposure_bps,
        route_mode=route_mode,
    )
    return quote_input, summary


def load_jupiter_v6_quote_file(
    path: str | Path,
    **kwargs: Any,
) -> tuple[TradeQuoteInput, JupiterRouteSummary]:
    """Load a Jupiter v6 quote JSON file from disk and parse into TradeQuoteInput."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_jupiter_v6_quote(payload, **kwargs)
