"""Exact Decimal Net-EV pre-sign guard for Solana micro-capital trades."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

LAMPORTS_PER_SOL = Decimal("1000000000")
MICROLAMPORTS_PER_LAMPORT = Decimal("1000000")
BPS_DIVISOR = Decimal("10000")
BASE_SIGNATURE_LAMPORTS = 5_000
SPL_TOKEN_ACCOUNT_BYTES = 165
USD_CENT = Decimal("0.01")
USD_MICRO = Decimal("0.0001")
VALID_ROUTE_MODES: tuple[str, ...] = ("standard", "jito_bundle", "auto")


def _d(value: Decimal | int | str | float) -> Decimal:
    """Convert numeric input to Decimal cleanly via string to avoid binary float drift."""
    return value if isinstance(value, Decimal) else Decimal(str(value))


@dataclass(frozen=True)
class NetworkFeeSnapshot:
    """On-chain Solana fee inputs (live RPC or deterministic benchmark fixture)."""

    source: str
    slot: int
    sol_price_usd: Decimal
    ata_rent_lamports: int
    priority_fee_microlamports_per_cu: int
    base_sig_lamports: int = BASE_SIGNATURE_LAMPORTS
    rpc_endpoint: str = "offline://deterministic-benchmark"
    scoped_accounts: tuple[str, ...] = ()
    live_rpc: bool = False


# Classic Solana benchmark fixture (0.00203928 SOL ATA rent @ $150 SOL, 100k µL/CU congestion).
DEFAULT_BENCHMARK_SNAPSHOT = NetworkFeeSnapshot(
    source="benchmark-fixture",
    slot=310_420_000,
    sol_price_usd=Decimal("150.00"),
    ata_rent_lamports=2_039_280,
    priority_fee_microlamports_per_cu=100_000,
    base_sig_lamports=BASE_SIGNATURE_LAMPORTS,
    rpc_endpoint="offline://deterministic-benchmark",
    scoped_accounts=(
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
    ),
    live_rpc=False,
)


@dataclass(frozen=True)
class TradeQuoteInput:
    """Trade parameters evaluated prior to wallet signing."""

    label: str
    notional_usd: Decimal
    gross_edge_bps: Decimal
    surface_slippage_bps: Decimal
    multihop_drag_bps: Decimal = Decimal("18")
    risk_buffer_bps: Decimal = Decimal("0")
    compute_units_per_tx: int = 200_000
    tx_count: int = 2
    new_ata_count: int = 1
    ata_reclaimable: bool = False
    min_net_ev_usd: Decimal = Decimal("0.01")
    jito_tip_lamports: int = 0
    mev_exposure_bps: Decimal = Decimal("0")
    route_mode: str = "standard"

    def __post_init__(self) -> None:
        if _d(self.notional_usd) <= 0:
            raise ValueError("notional_usd must be positive")
        if _d(self.surface_slippage_bps) < 0 or _d(self.multihop_drag_bps) < 0:
            raise ValueError("slippage/drag bps cannot be negative")
        if _d(self.risk_buffer_bps) < 0:
            raise ValueError("risk_buffer_bps cannot be negative")
        if self.compute_units_per_tx < 0 or self.tx_count < 1 or self.new_ata_count < 0:
            raise ValueError("invalid transaction or ATA count")
        if self.jito_tip_lamports < 0:
            raise ValueError("jito_tip_lamports cannot be negative")
        if _d(self.mev_exposure_bps) < 0:
            raise ValueError("mev_exposure_bps cannot be negative")
        if self.route_mode not in VALID_ROUTE_MODES:
            raise ValueError(f"route_mode must be one of {VALID_ROUTE_MODES}")


@dataclass(frozen=True)
class SolGuardResult:
    """Structured Net-EV audit breakdown comparing v0.1 naive quote vs SolGuard EV."""

    label: str
    decision: str  # "PASSED" or "BLOCKED"
    reason_codes: tuple[str, ...]
    notional_usd: Decimal
    gross_edge_usd: Decimal
    surface_slippage_usd: Decimal
    naive_quote_usd: Decimal
    base_fee_usd: Decimal
    priority_fee_usd: Decimal
    ata_rent_usd: Decimal
    multihop_drag_usd: Decimal
    risk_buffer_usd: Decimal
    total_hidden_cost_usd: Decimal
    true_net_ev_usd: Decimal
    net_ev_bps: Decimal
    snapshot: NetworkFeeSnapshot
    jito_tip_usd: Decimal = Decimal("0")
    mev_risk_usd: Decimal = Decimal("0")
    selected_route: str = "standard"
    jito_breakeven_notional_usd: Decimal | None = None
    mev_savings_usd: Decimal = Decimal("0")

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        for key, value in list(raw.items()):
            if isinstance(value, Decimal):
                raw[key] = str(value.quantize(USD_MICRO, rounding=ROUND_HALF_UP))
        snap = raw["snapshot"]
        snap["sol_price_usd"] = str(self.snapshot.sol_price_usd)
        snap["scoped_accounts"] = list(self.snapshot.scoped_accounts)
        raw["reason_codes"] = list(self.reason_codes)
        return raw


def naive_float_quote_usd(
    notional_usd: float,
    gross_edge_bps: float,
    surface_slippage_bps: float,
) -> float:
    """v0.1 prototype: naive binary-float quote ignoring Solana priority fee, ATA rent, and multi-hop drag."""
    gross = notional_usd * (gross_edge_bps / 10000.0)
    slip = notional_usd * (surface_slippage_bps / 10000.0)
    return gross - slip


def _lamports_to_usd(lamports: Decimal, sol_price_usd: Decimal) -> Decimal:
    return (lamports / LAMPORTS_PER_SOL) * sol_price_usd


def evaluate_trade(
    quote: TradeQuoteInput,
    snapshot: NetworkFeeSnapshot = DEFAULT_BENCHMARK_SNAPSHOT,
) -> SolGuardResult:
    """Evaluate true post-fee Net-EV with Decimal precision and return a pre-sign verdict."""
    if snapshot.sol_price_usd <= 0:
        raise ValueError("sol_price_usd must be positive")
    if snapshot.ata_rent_lamports < 0 or snapshot.priority_fee_microlamports_per_cu < 0:
        raise ValueError("network fee inputs cannot be negative")

    notional = _d(quote.notional_usd)
    gross_edge = notional * (_d(quote.gross_edge_bps) / BPS_DIVISOR)
    surface_slip = notional * (_d(quote.surface_slippage_bps) / BPS_DIVISOR)
    naive_quote = gross_edge - surface_slip

    base_lamports = Decimal(snapshot.base_sig_lamports) * Decimal(quote.tx_count)
    priority_microlamports = (
        Decimal(snapshot.priority_fee_microlamports_per_cu)
        * Decimal(quote.compute_units_per_tx)
        * Decimal(quote.tx_count)
    )
    priority_lamports = priority_microlamports / MICROLAMPORTS_PER_LAMPORT

    # Unclosed SPL token accounts lock rent-exempt SOL up front; only waive if explicitly reclaimed in-flow.
    effective_ata_count = 0 if quote.ata_reclaimable else quote.new_ata_count
    ata_lamports = Decimal(snapshot.ata_rent_lamports) * Decimal(effective_ata_count)

    base_fee_usd = _lamports_to_usd(base_lamports, snapshot.sol_price_usd)
    priority_fee_usd = _lamports_to_usd(priority_lamports, snapshot.sol_price_usd)
    ata_rent_usd = _lamports_to_usd(ata_lamports, snapshot.sol_price_usd)
    multihop_drag_usd = notional * (_d(quote.multihop_drag_bps) / BPS_DIVISOR)
    risk_buffer_usd = notional * (_d(quote.risk_buffer_bps) / BPS_DIVISOR)

    raw_jito_tip_usd = _lamports_to_usd(Decimal(quote.jito_tip_lamports), snapshot.sol_price_usd)
    mev_rate = _d(quote.mev_exposure_bps) / BPS_DIVISOR
    raw_mev_risk_usd = notional * mev_rate
    jito_breakeven_notional_usd = (
        (raw_jito_tip_usd / mev_rate)
        if quote.jito_tip_lamports > 0 and mev_rate > 0
        else None
    )

    if quote.route_mode == "standard":
        selected_route = "standard"
        jito_tip_usd = Decimal("0")
        mev_risk_usd = raw_mev_risk_usd
        mev_savings_usd = Decimal("0")
    elif quote.route_mode == "jito_bundle":
        selected_route = "jito_bundle"
        jito_tip_usd = raw_jito_tip_usd
        mev_risk_usd = Decimal("0")
        mev_savings_usd = max(Decimal("0"), raw_mev_risk_usd - raw_jito_tip_usd)
    else:  # auto: compare Jito bundle tip vs expected public-mempool sandwich MEV
        if quote.jito_tip_lamports > 0 and raw_mev_risk_usd > raw_jito_tip_usd:
            selected_route = "jito_bundle"
            jito_tip_usd = raw_jito_tip_usd
            mev_risk_usd = Decimal("0")
            mev_savings_usd = raw_mev_risk_usd - raw_jito_tip_usd
        else:
            selected_route = "standard"
            jito_tip_usd = Decimal("0")
            mev_risk_usd = raw_mev_risk_usd
            mev_savings_usd = Decimal("0")

    total_hidden = (
        base_fee_usd
        + priority_fee_usd
        + ata_rent_usd
        + multihop_drag_usd
        + risk_buffer_usd
        + jito_tip_usd
        + mev_risk_usd
    )
    true_net_ev = naive_quote - total_hidden
    net_ev_bps = (true_net_ev / notional) * BPS_DIVISOR

    reasons: list[str] = []
    if true_net_ev <= 0:
        if ata_rent_usd > 0 and (ata_rent_usd + priority_fee_usd) >= naive_quote:
            reasons.append("ATA_RENT_AND_PRIORITY_FEE_EXCEED_EDGE")
        elif jito_tip_usd > 0 and (jito_tip_usd + priority_fee_usd + base_fee_usd) >= naive_quote:
            reasons.append("JITO_TIP_EXCEEDS_EDGE")
        elif mev_risk_usd > 0 and (mev_risk_usd + multihop_drag_usd) >= naive_quote:
            reasons.append("MEV_SANDWICH_RISK_EXCEEDS_EDGE")
        elif priority_fee_usd + base_fee_usd >= naive_quote:
            reasons.append("PRIORITY_FEE_EXCEEDS_EDGE")
        elif multihop_drag_usd >= naive_quote:
            reasons.append("MULTIHOP_DRAG_EXCEEDS_EDGE")
        reasons.append("NEGATIVE_NET_EV")
        decision = "BLOCKED"
    elif true_net_ev < _d(quote.min_net_ev_usd):
        reasons.append("BELOW_MIN_NET_EV_FLOOR")
        decision = "BLOCKED"
    else:
        reasons.append("NET_EV_POSITIVE_CLEARS_FLOOR")
        if quote.route_mode == "auto" and selected_route == "jito_bundle" and mev_savings_usd > 0:
            reasons.append("JITO_ROUTE_SELECTED_SAVES_MEV")
        decision = "PASSED"

    return SolGuardResult(
        label=quote.label,
        decision=decision,
        reason_codes=tuple(reasons),
        notional_usd=notional,
        gross_edge_usd=gross_edge,
        surface_slippage_usd=surface_slip,
        naive_quote_usd=naive_quote,
        base_fee_usd=base_fee_usd,
        priority_fee_usd=priority_fee_usd,
        ata_rent_usd=ata_rent_usd,
        multihop_drag_usd=multihop_drag_usd,
        risk_buffer_usd=risk_buffer_usd,
        total_hidden_cost_usd=total_hidden,
        true_net_ev_usd=true_net_ev,
        net_ev_bps=net_ev_bps,
        snapshot=snapshot,
        jito_tip_usd=jito_tip_usd,
        mev_risk_usd=mev_risk_usd,
        selected_route=selected_route,
        jito_breakeven_notional_usd=jito_breakeven_notional_usd,
        mev_savings_usd=mev_savings_usd,
    )


def fmt_usd(value: Decimal, signed: bool = True) -> str:
    """Format a Decimal USD value cleanly to cents."""
    q = value.quantize(USD_CENT, rounding=ROUND_HALF_UP)
    if signed:
        sign = "+" if q > 0 else ("-" if q < 0 else "")
        return f"{sign}${abs(q):.2f}"
    return f"${q:.2f}"
