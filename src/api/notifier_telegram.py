"""Real-Time Telegram Signal Alert Dispatcher (`src/api/notifier_telegram.py`)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from src.core.schemas import CompositeSignal, SignalDirection


def format_telegram_signal_message(signal: CompositeSignal) -> str:
    """Format actionable CompositeSignal + RiskPlan + Bull/Bear thesis into clean Markdown/HTML."""
    f = signal.factors
    lines = [
        f"<b>[{signal.direction.value}] {signal.asset.value} ({signal.timeframe})</b>",
        f"Composite Score: <code>{signal.composite_score:+.2f} / 100</code> | HTF Bias: <code>{signal.htf_bias:+.2f}</code>",
        f"Session: <code>{signal.session_tag}</code>",
        "",
        "<b>Factor Confluence:</b>",
        (
            f"• Trend: <code>{f.trend_score:+.2f}</code> | Fund: <code>{f.fundamental_score:+.2f}</code> | "
            f"Flow: <code>{f.orderflow_score:+.2f}</code>"
        ),
        (
            f"• Mom: <code>{f.momentum_score:+.2f}</code> | Kronos: <code>{f.kronos_score:+.2f}</code> | "
            f"News: <code>{f.news_score:+.2f}</code>"
        ),
    ]

    if signal.risk_plan is not None:
        rp = signal.risk_plan
        lines.extend(
            [
                "",
                "<b>ATR Execution & Risk Ladder:</b>",
                f"• Entry: <code>{rp.entry_price:,.2f}</code> | Stop-Loss: <code>{rp.stop_loss:,.2f}</code>",
                f"• TP1 (40%): <code>{rp.take_profit_1:,.2f}</code> | TP2 (40%): <code>{rp.take_profit_2:,.2f}</code>",
                f"• TP3 (20%): <code>{rp.trailing_stop_rule}</code>",
                f"• R:R: <code>1:{rp.risk_reward_ratio:.2f}</code> | Risk: <code>{rp.suggested_risk_pct:.2f}%</code> (Qty: <code>{rp.suggested_position_qty:,.4f}</code>)",
            ]
        )

    if signal.agent_synthesis is not None:
        syn = signal.agent_synthesis
        lines.extend(
            [
                "",
                f"<b>Regime:</b> {syn.macro_regime_summary}",
                f"<b>Bull:</b> {syn.bull_thesis[0] if syn.bull_thesis else 'N/A'}",
                f"<b>Risk:</b> {syn.bear_thesis[0] if syn.bear_thesis else 'N/A'}",
                f"<b>Invalidation:</b> <code>{syn.key_invalidation_level:,.2f}</code>",
            ]
        )

    return "\n".join(lines)


class TelegramSignalNotifier:
    """Dispatches actionable signals to Telegram Bot API (< 5s latency target)."""

    TELEGRAM_URL = "https://api.telegram.org/bot{token}/sendMessage"

    def __init__(self, bot_token: str = "", chat_id: str = "") -> None:
        self._bot_token = bot_token
        self._chat_id = chat_id
        self.dispatched_messages: list[str] = []
        self._last_sent: dict[tuple[str, str], datetime] = {}
        self.dedupe_minutes = 45

    @property
    def is_configured(self) -> bool:
        return bool(self._bot_token and self._chat_id)

    async def notify_if_actionable(self, signal: CompositeSignal) -> bool:
        if signal.direction == SignalDirection.NEUTRAL or signal.blackout_active:
            return False

        key = (signal.asset.value, signal.direction.value)
        now = datetime.now(UTC)
        last = self._last_sent.get(key)
        if last is not None and now - last < timedelta(minutes=self.dedupe_minutes):
            return False  # same asset+direction already alerted recently (avoid spam every bar)
        self._last_sent[key] = now

        msg = format_telegram_signal_message(signal)
        self.dispatched_messages.append(msg)
        if len(self.dispatched_messages) > 100:
            del self.dispatched_messages[: len(self.dispatched_messages) - 100]

        if not self.is_configured:
            return True

        url = self.TELEGRAM_URL.format(token=self._bot_token)
        payload = {
            "chat_id": self._chat_id,
            "text": msg,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
            return True
        except Exception:
            return False

    async def send_text(self, text: str) -> bool:
        """Send a plain operational message (trade opened/closed, autopilot health)."""
        self.dispatched_messages.append(text)
        if not self.is_configured:
            return True
        url = self.TELEGRAM_URL.format(token=self._bot_token)
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.post(
                    url,
                    json={"chat_id": self._chat_id, "text": text, "disable_web_page_preview": True},
                )
                resp.raise_for_status()
            return True
        except Exception:
            return False
