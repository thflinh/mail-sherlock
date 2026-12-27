"""Saves a reply that Sherlock wrote as a draft in the user's Gmail. Only the user's click gets here, and nothing here can
send: the permission from Google would allow it, so this file has the only call that uses it."""

import asyncio
import base64
import json
import re
from email.mime.text import MIMEText
from email.utils import formataddr, getaddresses

import gmail
from action_tools import recipient


def is_allowed(account: dict) -> bool:
    return gmail.DRAFTS_SCOPE in json.loads(account.get("token_json") or "{}").get("scopes", [])


def _reply(headers: dict, account: str, text: str) -> str:
    """The reply as Gmail wants it. These headers put it into the conversation, also for the person who gets it."""
    to = recipient({"sender": headers.get("from", ""), "to": headers.get("to", "")}, [account])
    name, address = getaddresses([to or ""])[0]
    if not address:
        raise ValueError("The email has no address to reply to")
    subject, answered = headers.get("subject", ""), headers.get("message-id")
    message = MIMEText(text, "plain", "utf-8")
    message["To"] = formataddr((name, address))
    message["Subject"] = subject if re.match("re:", subject, re.IGNORECASE) else f"Re: {subject}"
    if answered:
        message["In-Reply-To"] = answered
        message["References"] = f"{headers.get('references', '')} {answered}".strip()
    return base64.urlsafe_b64encode(message.as_bytes()).decode()


async def save(db, account: dict, email_id: str, text: str) -> None:
    """Save the text as a draft that answers this email. Raises Google's errors."""
    creds = await gmail.fresh_credentials(db, account)

    def run() -> None:
        users = gmail.build("gmail", "v1", credentials=creds).users()
        email = users.messages().get(userId="me", id=email_id, format="metadata").execute(num_retries=gmail.RETRIES)
        headers = {h["name"].lower(): " ".join(h["value"].split()) for h in email["payload"]["headers"]}
        message = {"threadId": email["threadId"], "raw": _reply(headers, account["email"], text)}
        users.drafts().create(userId="me", body={"message": message}).execute()  # a second try could save it twice

    await asyncio.to_thread(run)
