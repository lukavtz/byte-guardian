"""Offline tests for scripts/deploy/verify_polling.py; Telegram is faked."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from scripts.deploy import verify_polling

TOKEN = "123456:TESTTOKEN-SECRET"
POLLING_LOG = "INFO aiogram.dispatcher.dispatcher: Run polling for bot @ByteTisbi_bot id=1 - 'polling'\n"


class FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._body = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def fake_urlopen(
    outcomes: list[dict[str, Any] | Exception],
) -> Any:
    queue = list(outcomes)

    def _open(url: str, timeout: float | None = None, **kwargs: object) -> FakeResponse:
        outcome = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(outcome)

    return _open


OK_PAYLOAD: dict[str, Any] = {"ok": True, "result": {"url": "", "pending_update_count": 0}}


def run_probe(
    tmp_path: Path,
    monkeypatch: Any,
    outcomes: list[dict[str, Any] | Exception],
    log_text: str | None = POLLING_LOG,
    capsys: Any = None,
) -> tuple[int, str]:
    log = tmp_path / "bot.log"
    if log_text is not None:
        log.write_text(log_text, encoding="utf-8")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen(outcomes))
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    code = verify_polling.main(["--log", str(log), "--attempts", "2", "--sleep", "0"])
    captured = capsys.readouterr() if capsys is not None else None
    return code, "" if captured is None else captured.out + captured.err


def test_log_with_polling_marker_passes(tmp_path: Path) -> None:
    log = tmp_path / "bot.log"
    log.write_text(POLLING_LOG, encoding="utf-8")
    assert verify_polling.log_problems(log, 200) == []


def test_ok_webhook_json_passes(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    code, output = run_probe(tmp_path, monkeypatch, [OK_PAYLOAD], capsys=capsys)
    assert code == 0
    assert "ok" in output


def test_log_missing_polling_marker_fails(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    code, output = run_probe(
        tmp_path, monkeypatch, [OK_PAYLOAD], log_text="INFO startup\n", capsys=capsys
    )
    assert code == 1
    assert "never entered polling" in output


def test_conflict_streak_fails(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    log_text = POLLING_LOG + "ERROR TelegramConflictError: Conflict: terminated by other getUpdates\n" * 3
    code, output = run_probe(tmp_path, monkeypatch, [OK_PAYLOAD], log_text=log_text, capsys=capsys)
    assert code == 1
    assert "polling keeps failing" in output


def test_webhook_url_set_fails(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    payload = {"ok": True, "result": {"url": "https://example.com/hook", "pending_update_count": 0}}
    code, output = run_probe(tmp_path, monkeypatch, [payload], capsys=capsys)
    assert code == 1
    assert "webhook is set" in output


def test_pending_updates_only_warn(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    payload = {"ok": True, "result": {"url": "", "pending_update_count": 2}}
    code, output = run_probe(tmp_path, monkeypatch, [payload], capsys=capsys)
    assert code == 0
    assert "polling check WARNING" in output
    assert "pending_update_count" in output


def test_transient_network_error_then_ok_passes(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    code, _ = run_probe(tmp_path, monkeypatch, [urllib.error.URLError("boom"), OK_PAYLOAD], capsys=capsys)
    assert code == 0


def test_all_unreachable_returns_2(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    code, output = run_probe(tmp_path, monkeypatch, [urllib.error.URLError("boom")], capsys=capsys)
    assert code == 2
    assert "unreachable" in output


def test_token_never_printed(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    payload = {"ok": True, "result": {"url": "https://example.com/hook", "pending_update_count": 1}}
    _, output = run_probe(tmp_path, monkeypatch, [payload], capsys=capsys)
    assert TOKEN not in output


def test_script_never_calls_get_updates() -> None:
    source = Path(verify_polling.__file__).read_text(encoding="utf-8")
    assert "/getUpdates" not in source
