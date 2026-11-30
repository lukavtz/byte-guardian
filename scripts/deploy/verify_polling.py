#!/usr/bin/env python3
"""Non-invasive liveness check for the polling bot.

Warns when the bot log shows no polling start or a repeated conflict/fetch-error
streak, and verifies through ``getWebhookInfo`` that polling is the active mode.
Updates still draining after a restart are reported as a warning, not a failure.
``getUpdates`` is NEVER called: a stray consumer would steal updates from the
running bot.

Exit codes: 0 pass, 1 fail, 2 Telegram API unreachable.
``BOT_TOKEN`` is read from the environment and is never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Sequence
from pathlib import Path

API_URL = "https://api.telegram.org/bot{token}/getWebhookInfo"

POLLING_MARKER = "Run polling for bot @"
ERROR_MARKERS = ("TelegramConflictError", "Failed to fetch updates")
# ponytail: fixed line windows instead of timestamp parsing; bump if log lines get noisy.
ERROR_STREAK_THRESHOLD = 3


def log_problems(path: Path, lines: int) -> list[str]:
    """Check the tail of the bot log for a polling start and a stale error streak."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            tail = deque(handle, maxlen=lines)
    except OSError as exc:
        return [f"cannot read bot log {path}: {exc.strerror or exc}"]

    if not any(POLLING_MARKER in line for line in tail):
        return [f"no {POLLING_MARKER!r} in the last {lines} log lines: bot never entered polling"]

    streak = sum(1 for line in tail if any(marker in line for marker in ERROR_MARKERS))
    if streak >= ERROR_STREAK_THRESHOLD:
        return [f"polling keeps failing: {streak} conflict/fetch errors in the last {lines} log lines"]
    return []


def webhook_problems(
    token: str, attempts: int, sleep: float
) -> tuple[list[str], list[str], bool]:
    """Query getWebhookInfo. Returns problems, warnings and whether Telegram stayed unreachable."""
    url = API_URL.format(token=token)
    payload: dict[str, object] = {}
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                payload = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return [f"getWebhookInfo rejected with HTTP {exc.code}"], [], False
        except (urllib.error.URLError, OSError, ValueError):
            if attempt == attempts:
                return [], [], True
            time.sleep(sleep)
            continue
        break

    if payload.get("ok") is not True:
        return ["getWebhookInfo returned ok=false"], [], False

    result = payload.get("result")
    if not isinstance(result, dict):
        return ["getWebhookInfo result is not an object"], [], False

    problems: list[str] = []
    warnings: list[str] = []
    if result.get("url"):
        problems.append("a webhook is set: polling receives nothing until deleteWebhook")
    pending = result.get("pending_update_count")
    # ponytail: informational only -- updates queued during restart drain within seconds.
    if not isinstance(pending, int) or pending > 0:
        warnings.append(
            f"pending_update_count={pending!r}: updates are still draining; verify the bot replies"
        )
    return problems, warnings, False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that the prod bot is alive and polling.")
    parser.add_argument("--log", type=Path, default=Path("/var/log/bytebot-bot.log"))
    parser.add_argument("--lines", type=int, default=200, help="log tail size")
    parser.add_argument("--attempts", type=int, default=3, help="getWebhookInfo attempts")
    parser.add_argument("--sleep", type=float, default=2.0, help="pause between attempts")
    args = parser.parse_args(argv)

    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        print("BOT_TOKEN is not set", file=sys.stderr)
        return 2

    problems = log_problems(args.log, max(args.lines, 1))
    api_problems, api_warnings, unreachable = webhook_problems(
        token, max(args.attempts, 1), max(args.sleep, 0.0)
    )
    problems += api_problems

    for warning in api_warnings:
        print(f"polling check WARNING: {warning}", file=sys.stderr)

    if problems:
        for problem in problems:
            print(f"polling check FAILED: {problem}", file=sys.stderr)
        return 1
    if unreachable:
        print("polling check UNKNOWN: Telegram API unreachable", file=sys.stderr)
        return 2

    print("polling check: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
