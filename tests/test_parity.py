"""Fails if the solver or ledger changes without regenerating what the website tests against."""

from tests.make_parity import OUT, render


def test_browser_fixture_is_current() -> None:
    assert OUT.read_text(encoding="utf-8") == render(), "run: python -m tests.make_parity"
