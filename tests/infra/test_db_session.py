"""Engine keeps statement parameters out of its logger."""

from __future__ import annotations

from typing import Any

from app.db.session import create_engine


def test_engine_hides_statement_parameters() -> None:
    engine: Any = create_engine("postgresql://user:pass@localhost:5432/app")

    assert engine is not None
    assert engine.sync_engine.hide_parameters is True


def test_blank_url_yields_no_engine() -> None:
    assert create_engine("") is None