"""FIX-02 WebSocket Stability, Client Timeframe Respect & Zero Subscriber Leak Tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api.engine_service import SignalIntelligenceService
from src.api.main import create_app


def test_websocket_respects_client_timeframe_and_cleans_up_subscribers() -> None:
    svc = SignalIntelligenceService(sqlite_override=":memory:", enable_live_rss=False)
    test_app = create_app(service_override=svc)

    with TestClient(test_app) as client:
        # 1. Verify structured JSON refresh respects client timeframe (15m, NOT hardcoded 1H)
        with client.websocket_connect("/ws/signals") as ws:
            ws.send_text('{"action": "subscribe", "timeframe": "15m"}')
            # Drain initial snapshots until subscribed ack
            acked = False
            for _ in range(10):
                msg = ws.receive_json()
                if msg.get("type") == "subscribed":
                    assert msg["timeframe"] == "15m"
                    acked = True
                    break
            assert acked is True

            ws.send_text('{"action": "refresh", "timeframe": "15m"}')
            got_15m = False
            for _ in range(6):
                msg = ws.receive_json()
                if msg.get("type") == "signal_live":
                    assert msg["data"]["timeframe"] == "15m"
                    got_15m = True
                    break
            assert got_15m is True

        # 2. Open and close 20 consecutive WebSocket connections -> subscriber count MUST return to 0
        for _ in range(20):
            with client.websocket_connect("/ws/signals") as ws:
                ws.send_text("ping")
                for _ in range(5):
                    m = ws.receive_json()
                    if m.get("type") == "pong":
                        break

        assert len(svc.bus._subscribers) == 0
