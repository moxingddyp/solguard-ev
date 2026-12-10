"""Generate a self-contained dark-terminal HTML diagnostic dashboard for SolGuard EV."""

from __future__ import annotations

import html
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from .core import LAMPORTS_PER_SOL, SolGuardResult, fmt_usd


def _fmt_4(value: Decimal, signed: bool = False) -> str:
    sign = "+" if signed and value > 0 else ("-" if signed and value < 0 else "")
    return f"{sign}${abs(value):.4f}"


def render_dashboard_html(
    results: Sequence[SolGuardResult],
    title: str = "SolGuard EV v0.2 — Pre-Sign Diagnostic Console",
    *,
    session_summary: dict[str, Any] | None = None,
) -> str:
    if not results:
        raise ValueError("results must not be empty")
    snap = results[0].snapshot
    ata_sol = Decimal(snap.ata_rent_lamports) / LAMPORTS_PER_SOL

    cards_html: list[str] = []
    for res in results:
        is_pass = res.decision == "PASSED"
        badge_cls = "badge-pass" if is_pass else "badge-block"
        border_cls = "card-pass" if is_pass else "card-block"
        ev_cls = "num-pass" if is_pass else "num-block"
        reasons = ", ".join(res.reason_codes)
        net_bps = f"{res.net_ev_bps:+.1f} bps"
        route_pill = "JITO BUNDLE" if res.selected_route == "jito_bundle" else "STANDARD RPC"
        route_cls = "route-jito" if res.selected_route == "jito_bundle" else "route-std"
        be_str = (
            f"BE Notional ${res.jito_breakeven_notional_usd:.2f}"
            if res.jito_breakeven_notional_usd is not None
            else "No Jito/MEV Split"
        )
        mev_save_str = (
            f" · MEV Saved +${res.mev_savings_usd:.4f}"
            if res.mev_savings_usd > 0
            else ""
        )
        jito_row = (
            f'<tr><td>Jito Bundle Tip</td><td class="mono neg">&minus;{_fmt_4(res.jito_tip_usd)}</td></tr>'
            if res.jito_tip_usd > 0
            else ""
        )
        mev_row = (
            f'<tr><td>Public MEV Sandwich Risk</td><td class="mono warn">&minus;{_fmt_4(res.mev_risk_usd)}</td></tr>'
            if res.mev_risk_usd > 0
            else ""
        )
        cards_html.append(
            f"""
            <article class="card {border_cls}">
              <div class="card-head">
                <div>
                  <div class="eyebrow">PRE-SIGN AUDIT &middot; <span class="route-tag {route_cls}">{html.escape(route_pill)}</span></div>
                  <h2>{html.escape(res.label)}</h2>
                </div>
                <span class="badge {badge_cls}">{html.escape(res.decision)}</span>
              </div>

              <div class="compare-grid">
                <div class="metric-box">
                  <div class="metric-label">v0.1 Naive Float Quote</div>
                  <div class="metric-val num-naive">{fmt_usd(res.naive_quote_usd)}</div>
                  <div class="metric-sub">Gross {fmt_usd(res.gross_edge_usd)} &minus; Slip {_fmt_4(res.surface_slippage_usd)}</div>
                </div>
                <div class="metric-box metric-box-focus">
                  <div class="metric-label">SolGuard v0.2 Net-EV</div>
                  <div class="metric-val {ev_cls}">{fmt_usd(res.true_net_ev_usd)}</div>
                  <div class="metric-sub">Notional {fmt_usd(res.notional_usd, signed=False)} &middot; {net_bps}</div>
                </div>
              </div>

              <table class="ledger">
                <tbody>
                  <tr><td>Gross Edge</td><td class="mono pos">{_fmt_4(res.gross_edge_usd, signed=True)}</td></tr>
                  <tr><td>Surface AMM Slippage</td><td class="mono neg">&minus;{_fmt_4(res.surface_slippage_usd)}</td></tr>
                  <tr><td>Solana Base + CU Priority</td><td class="mono neg">&minus;{_fmt_4(res.base_fee_usd + res.priority_fee_usd)}</td></tr>
                  <tr><td>SPL ATA Rent Lock (165B)</td><td class="mono {'muted' if res.ata_rent_usd == 0 else 'neg'}">{'$0.0000 (reused ATA)' if res.ata_rent_usd == 0 else '&minus;' + _fmt_4(res.ata_rent_usd)}</td></tr>
                  <tr><td>Multi-Hop + Buffer Drag</td><td class="mono neg">&minus;{_fmt_4(res.multihop_drag_usd + res.risk_buffer_usd)}</td></tr>
                  {jito_row}
                  {mev_row}
                  <tr class="total-row">
                    <td>True Post-Fee Net-EV</td>
                    <td class="mono {ev_cls}">{_fmt_4(res.true_net_ev_usd, signed=True)} ({fmt_usd(res.true_net_ev_usd)})</td>
                  </tr>
                </tbody>
              </table>

              <div class="reason-bar {badge_cls}-bar">
                <div><span class="mono">GATE:</span> <code>{html.escape(reasons)}</code></div>
                <div class="mono meta-sub">{html.escape(be_str)}{html.escape(mev_save_str)}</div>
              </div>
            </article>
            """
        )

    blocked_n = sum(1 for r in results if r.decision == "BLOCKED")
    passed_n = sum(1 for r in results if r.decision == "PASSED")
    avoided_loss = sum(
        (-r.true_net_ev_usd for r in results if r.decision == "BLOCKED" and r.true_net_ev_usd < 0),
        Decimal("0"),
    )
    total_mev_saved = sum((r.mev_savings_usd for r in results if r.decision == "PASSED"), Decimal("0"))
    rpc_badge = "LIVE MAINNET RPC" if snap.live_rpc else "DETERMINISTIC BENCHMARK FIXTURE"

    if session_summary:
        is_halted = bool(session_summary.get("halted"))
        breaker_status = "HALTED" if is_halted else "ARMED"
        breaker_cls = "num-block" if is_halted else "num-pass"
        breaker_detail = (
            f"Eq ${session_summary.get('ending_equity_usd', '50.00')} · "
            f"DD ${session_summary.get('current_drawdown_usd', '0.00')}/${session_summary.get('max_drawdown_limit_usd', '2.50')}"
        )
    else:
        breaker_status = "ARMED"
        breaker_cls = "num-pass"
        breaker_detail = "Pre-Sign + Drawdown Cap Ready"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(title)}</title>
<style>
  :root {{
    --bg: #07090F;
    --panel: #0E131F;
    --panel-2: #121A2B;
    --border: #22304A;
    --text: #F1F5F9;
    --muted: #94A3B8;
    --sol-green: #10B981;
    --cyan: #38BDF8;
    --red: #EF4444;
    --amber: #F59E0B;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 20px 28px;
    background: radial-gradient(circle at 12% 0%, rgba(56,189,248,0.12), transparent 42%),
                radial-gradient(circle at 88% 8%, rgba(16,185,129,0.10), transparent 40%),
                var(--bg);
    color: var(--text);
    font-family: "Ubuntu Sans", "Noto Sans", "Liberation Sans", sans-serif;
  }}
  .mono, code {{
    font-family: "Ubuntu Mono", "Noto Sans Mono", "DejaVu Sans Mono", monospace;
  }}
  .topbar {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-bottom: 14px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 16px;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 12px;
  }}
  .logo {{
    width: 40px;
    height: 40px;
    border-radius: 10px;
    background: linear-gradient(135deg, var(--cyan), var(--sol-green));
    display: grid;
    place-items: center;
    font-weight: 800;
    color: #061019;
    font-size: 18px;
  }}
  h1 {{ margin: 0; font-size: 22px; letter-spacing: -0.02em; }}
  .subtitle {{ color: var(--muted); font-size: 13px; margin-top: 2px; }}
  .pill-row {{ display: flex; gap: 8px; align-items: center; }}
  .pill {{
    padding: 6px 11px;
    border-radius: 999px;
    background: var(--panel);
    border: 1px solid var(--border);
    font-size: 12px;
    color: var(--cyan);
  }}
  .telemetry {{
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 12px;
    margin-bottom: 16px;
  }}
  .stat {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 11px 14px;
  }}
  .stat-k {{ color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; }}
  .stat-v {{ font-size: 19px; font-weight: 700; margin-top: 4px; }}
  .stat-sub {{ color: var(--muted); font-size: 11px; margin-top: 2px; }}
  .cards {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px;
  }}
  .card {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 15px 18px;
    box-shadow: 0 16px 36px rgba(0, 0, 0, 0.35);
  }}
  .card-block {{ border-top: 4px solid var(--red); }}
  .card-pass {{ border-top: 4px solid var(--sol-green); }}
  .card-head {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 11px;
  }}
  .eyebrow {{ color: var(--muted); font-size: 11px; letter-spacing: 0.07em; display: flex; align-items: center; gap: 6px; }}
  .route-tag {{
    padding: 2px 7px;
    border-radius: 5px;
    font-weight: 700;
    font-size: 10px;
  }}
  .route-jito {{ background: rgba(56,189,248,0.16); color: var(--cyan); border: 1px solid rgba(56,189,248,0.4); }}
  .route-std {{ background: rgba(148,163,184,0.14); color: var(--muted); border: 1px solid rgba(148,163,184,0.3); }}
  .card h2 {{ margin: 4px 0 0; font-size: 16px; }}
  .badge {{
    padding: 5px 10px;
    border-radius: 7px;
    font-weight: 800;
    font-size: 12px;
    letter-spacing: 0.06em;
  }}
  .badge-block {{ background: rgba(239,68,68,0.16); color: var(--red); border: 1px solid rgba(239,68,68,0.45); }}
  .badge-pass {{ background: rgba(16,185,129,0.15); color: var(--sol-green); border: 1px solid rgba(16,185,129,0.45); }}
  .compare-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
    margin-bottom: 10px;
  }}
  .metric-box {{
    background: var(--panel-2);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 9px 12px;
  }}
  .metric-box-focus {{ border-color: #36507A; }}
  .metric-label {{ color: var(--muted); font-size: 11px; }}
  .metric-val {{ font-size: 25px; font-weight: 800; margin: 2px 0; }}
  .metric-sub {{ color: var(--muted); font-size: 11px; }}
  .num-naive {{ color: var(--amber); }}
  .num-block {{ color: var(--red); }}
  .num-pass {{ color: var(--sol-green); }}
  .ledger {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  .ledger td {{ padding: 4.5px 3px; border-bottom: 1px dashed rgba(148,163,184,0.16); }}
  .ledger td:last-child {{ text-align: right; }}
  .pos {{ color: var(--sol-green); }}
  .neg {{ color: #FCA5A5; }}
  .warn {{ color: var(--amber); }}
  .muted {{ color: var(--muted); }}
  .total-row td {{ border-bottom: none; padding-top: 7px; font-weight: 700; font-size: 13.5px; }}
  .reason-bar {{
    margin-top: 10px;
    padding: 8px 10px;
    border-radius: 8px;
    font-size: 11.5px;
    word-break: break-word;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }}
  .meta-sub {{ font-size: 11px; opacity: 0.9; white-space: nowrap; }}
  .badge-block-bar {{ background: rgba(239,68,68,0.11); border: 1px solid rgba(239,68,68,0.35); color: #FFD2DA; }}
  .badge-pass-bar {{ background: rgba(16,185,129,0.10); border: 1px solid rgba(16,185,129,0.35); color: #C9FDE5; }}
</style>
</head>
<body>
  <header class="topbar">
    <div class="brand">
      <div class="logo mono">SG</div>
      <div>
        <h1>SolGuard EV v0.2 &mdash; Pre-Sign Net-EV &amp; Route Diagnostic Console</h1>
        <div class="subtitle">Zero-dependency Decimal gate: ATA Rent + Scoped CU Fees + Jito/MEV Break-Even + Jupiter v6 + Drawdown Breaker</div>
      </div>
    </div>
    <div class="pill-row mono">
      <span class="pill">{html.escape(rpc_badge)}</span>
      <span class="pill">SLOT #{snap.slot:,}</span>
    </div>
  </header>

  <section class="telemetry">
    <div class="stat">
      <div class="stat-k">SPL ATA Rent (165 B)</div>
      <div class="stat-v mono">{ata_sol:.8f} SOL</div>
      <div class="stat-sub">{snap.ata_rent_lamports:,} lamports</div>
    </div>
    <div class="stat">
      <div class="stat-k">Scoped Priority Fee</div>
      <div class="stat-v mono">{snap.priority_fee_microlamports_per_cu:,} &micro;L/CU</div>
      <div class="stat-sub">USDC + Jupiter v6 p90</div>
    </div>
    <div class="stat">
      <div class="stat-k">Gate Summary</div>
      <div class="stat-v mono"><span class="num-block">{blocked_n} BLOCKED</span> / <span class="num-pass">{passed_n} PASSED</span></div>
      <div class="stat-sub">MEV Saved: +${total_mev_saved:.4f}</div>
    </div>
    <div class="stat">
      <div class="stat-k">Hidden Loss Avoided</div>
      <div class="stat-v mono num-pass">{fmt_usd(avoided_loss, signed=False)}</div>
      <div class="stat-sub">Pre-sign traps blocked</div>
    </div>
    <div class="stat">
      <div class="stat-k">Circuit Breaker</div>
      <div class="stat-v mono {breaker_cls}">{html.escape(breaker_status)}</div>
      <div class="stat-sub mono">{html.escape(breaker_detail)}</div>
    </div>
  </section>

  <main class="cards">
    {''.join(cards_html)}
  </main>
</body>
</html>
"""


def write_dashboard_html(
    results: Sequence[SolGuardResult],
    output_path: str | Path,
    *,
    session_summary: dict[str, Any] | None = None,
) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_dashboard_html(results, session_summary=session_summary),
        encoding="utf-8",
    )
    return path
