"""The Gemini client and settings every call shares."""

import os
from datetime import UTC, date, datetime

import google.genai as genai
from google.genai import types

# Stable, with no shutdown date as of 2026-12-23: https://ai.google.dev/gemini-api/docs/deprecations
# It thinks a little before answering, and that counts against max_output_tokens, so leave room.
# Don't send temperature: it's deprecated for this model and later ones may reject it.
MODEL = "gemini-3.5-flash-lite"

# Up to two retries when Gemini is busy (503) or rate-limited (429), about 1 and 2 seconds apart.
# Off by default in the library, and one failed call can turn a follow-up into an unrelated search.
HTTP_OPTIONS = types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=3))

_api_key = os.environ.get("GEMINI_API_KEY", "")
client = genai.Client(api_key=_api_key, http_options=HTTP_OPTIONS) if _api_key else None


def today_line(today: date | None) -> str:
    """`today` is the user's own date. The server's (UTC) is already tomorrow in a US evening."""
    today = today or datetime.now(UTC).date()
    return f"Today is {today:%A, %B} {today.day}, {today.year}."
