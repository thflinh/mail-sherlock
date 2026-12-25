"""The Claude client and settings every call shares."""

import os
from datetime import UTC, date, datetime

import anthropic

# The model thinks a little before answering, and that counts against max_tokens, so leave room.
# Don't send temperature: this model rejects it.
SETTINGS = {"model": "claude-haiku-5-5", "output_config": {"effort": "low"}}

# The library asks again, up to twice, when Claude is busy or rate-limited.
_api_key = os.environ.get("ANTHROPIC_API_KEY", "")
client = anthropic.AsyncAnthropic(api_key=_api_key) if _api_key else None
sync_client = anthropic.Anthropic(api_key=_api_key) if _api_key else None  # for work done in threads


def parsed(response):
    """The answer to a `parse` call. Raises if Claude declined or was cut off."""
    if response.stop_reason != "end_turn":
        raise RuntimeError(f"Claude stopped early: {response.stop_reason}")
    return response.parsed_output


def today_line(today: date | None) -> str:
    """`today` is the user's own date. The server's (UTC) is already tomorrow in a US evening."""
    today = today or datetime.now(UTC).date()
    return f"Today is {today:%A, %B} {today.day}, {today.year}."


def written_by(email: dict) -> str:
    """The sender, or "you" for mail the user wrote, so Claude can tell who said what."""
    account, sender = email.get("accountEmail") or "", email.get("sender", "")
    return "you" if account and account.lower() in sender.lower() else sender
