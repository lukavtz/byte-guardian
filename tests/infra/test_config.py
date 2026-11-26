from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings

VALID_TOKEN = "123456:" + "A" * 30


def test_webhook_mode_rejects_short_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(
            bot_token=VALID_TOKEN,
            bot_mode="webhook",
            webhook_secret="a" * 15,
            _env_file=None,
        )


def test_webhook_mode_accepts_16_char_secret() -> None:
    settings = Settings(
        bot_token=VALID_TOKEN,
        bot_mode="webhook",
        webhook_secret="a" * 16,
        _env_file=None,
    )
    assert settings.webhook_secret == "a" * 16


def test_polling_mode_does_not_require_secret() -> None:
    settings = Settings(bot_token=VALID_TOKEN, _env_file=None)
    assert settings.bot_mode == "polling"
    assert settings.webhook_secret == ""
