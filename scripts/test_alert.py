"""Sends ONE test message to the alert service (prompt 15.3). Run it by hand, never from a scheduler.

Run:   python scripts/test_alert.py
It needs ALERT_BOT_TOKEN and ALERT_CHAT_ID in the .env file (type them by hand; never share them).
It prints only the outcome (never the token or the chat) and records the event TEST_ALERT_SENT.
Exit code: 0 sent; 2 not sent (keys missing or service refused); 3 configuration error.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.monitoring import alerts, events  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    events.configure(ROOT)
    name = cfg["settings"]["alerts"]["system_name"]
    outcome = alerts.send_alert("INFO", f"[TEST] {name}\nThis is a test message. No action needed.", cfg, ROOT)
    events.emit("INFO", "TEST_ALERT_SENT", f"test alert: {'sent' if outcome.sent else 'NOT sent'}: {outcome.detail}",
                {"sent": outcome.sent})
    print(("Test message SENT: check your chat." if outcome.sent else f"Test message NOT sent: {outcome.detail}"))
    return 0 if outcome.sent else 2


if __name__ == "__main__":
    sys.exit(main())
