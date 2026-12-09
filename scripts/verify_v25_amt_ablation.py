"""MERIDIX v2.5 Head-to-Head AMT Ablation Study (`scripts/verify_v25_amt_ablation.py`).

Compares 4 Core Tier-1 Assets (BTC 1H + PAXG 4H + LINK 1H + DOGE 1H) on 1Y real data ($250 start):
- Baseline v2.4 (No AMT)
- v2.5a (v2.4 + AMT Acceptance Confluence & Anti-Trap Wall-Veto)
- v2.5b (v2.5a + AMT Failed Auction / 80% Rule in Balance)
Across 1.0x Cost, 2.0x Stress Cost, and Blind OOS (Jul-Dec 2026).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.terminal.unified_signal_pipeline import run_unified_backtest_and_replay

CORE_4 = ("BTC", "PAXG", "LINK", "DOGE")
CORE_5 = ("BTC", "PAXG", "LINK", "DOGE", "SUI")


def _fmt_row(label: str, r1: dict, r2: dict, roos: dict) -> str:
    return (
        f"  {label:30s} | 1x: ${r1['final_equity_usd']:10,.2f} ({r1['net_return_pct']:+7.1f}%, T={r1['trades_count']:3d}, "
        f"W/BEP={r1['win_bep_rate_pct']:5.1f}%, PF={r1['profit_factor']:4.2f}, DD={r1['max_drawdown_pct']:4.1f}%) | "
        f"2x: ${r2['final_equity_usd']:10,.2f} (PF={r2['profit_factor']:4.2f}) | "
        f"OOS: ${roos['final_equity_usd']:8,.2f} (PF={roos['profit_factor']:4.2f})"
    )


def main() -> None:
    print("=== MERIDIX v2.5 AMT Ablation Study (4 Core Assets: BTC + PAXG + LINK + DOGE | Start=$250) ===")
    variants = [
        ("Baseline v2.4 (No AMT)", False, False, False),
        ("v2.5a (AMT Boost + WallVeto)", True, True, False),
        ("v2.5b (+ Failed Auction 80%)", True, True, True),
    ]
    for name, c_on, v_on, fa_on in variants:
        r1 = run_unified_backtest_and_replay(
            symbols=CORE_4, start_date="2025-12-07", initial_usd=250.0, cost_mult=1.0,
            enable_amt_confluence=c_on, enable_amt_wall_veto=v_on, enable_amt_failed_auction_80=fa_on,
        )
        r2 = run_unified_backtest_and_replay(
            symbols=CORE_4, start_date="2025-12-07", initial_usd=250.0, cost_mult=2.0,
            enable_amt_confluence=c_on, enable_amt_wall_veto=v_on, enable_amt_failed_auction_80=fa_on,
        )
        roos = run_unified_backtest_and_replay(
            symbols=CORE_4, start_date="2026-07-01", initial_usd=250.0, cost_mult=1.0,
            enable_amt_confluence=c_on, enable_amt_wall_veto=v_on, enable_amt_failed_auction_80=fa_on,
        )
        print(_fmt_row(name, r1, r2, roos))
    print("\n=== MERIDIX v2.6 Core 5-Asset Portfolio (BTC + PAXG + LINK + DOGE + SUI | Start=$250) ===")
    c5_1 = run_unified_backtest_and_replay(symbols=CORE_5, start_date="2025-12-07", initial_usd=250.0, cost_mult=1.0)
    c5_2 = run_unified_backtest_and_replay(symbols=CORE_5, start_date="2025-12-07", initial_usd=250.0, cost_mult=2.0)
    c5_o = run_unified_backtest_and_replay(symbols=CORE_5, start_date="2026-07-01", initial_usd=250.0, cost_mult=1.0)
    print(_fmt_row("v2.6 Core 5 (+SUI, AMT+MidLock)", c5_1, c5_2, c5_o))


if __name__ == "__main__":
    main()
