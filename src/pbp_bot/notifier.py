"""Pluggable notifier. Telegram when TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID are set, else no-op."""
from __future__ import annotations

import logging

import requests

log = logging.getLogger("pbp")


class Notifier:
    def send(self, text: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class NoopNotifier(Notifier):
    def send(self, text: str) -> None:
        log.info("notify (noop): %s", text)


class TelegramNotifier(Notifier):
    def __init__(self, token: str, chat_id: str):
        self._token, self.chat_id = token, chat_id

    def send(self, text: str) -> None:
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{self._token}/sendMessage",
                json={"chat_id": self.chat_id, "text": text[:4000]},
                timeout=15,
            )
            if r.status_code != 200:
                log.warning("telegram send failed: HTTP %s", r.status_code)
        except requests.RequestException as e:  # never crash the run on notify failure
            log.warning("telegram send error: %s", type(e).__name__)


def make_notifier(token: str, chat_id: str) -> Notifier:
    return TelegramNotifier(token, chat_id) if token and chat_id else NoopNotifier()
