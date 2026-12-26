"""Turn a Gmail message payload into the canonical body text that Sherlock stores and indexes.

Flow: walk the MIME tree -> choose plain text or HTML -> decode with the part's charset ->
convert HTML to text -> normalize -> mark body / quote / signature sections -> hash.

The canonical body never changes after normalization: section offsets (and, later, chunk
offsets) point into this exact string.
"""

from __future__ import annotations

import base64
import hashlib
import re

import html2text

# A plain-text part this much shorter than the HTML text is a stub ("View this email in
# your browser"), not the real content.
_PLAIN_STUB_RATIO = 0.2

_CHARSET_RE = re.compile(r"""charset\s*=\s*["']?([^"';\s]+)""", re.IGNORECASE)
INVISIBLE_RE = re.compile("[​‌‍⁠﻿͏­]")
_QUOTE_LINE_RE = re.compile(r"^\s*>")
_ON_WROTE_START_RE = re.compile(r"^\s*On\b")
_OUTLOOK_SEPARATOR_RE = re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.IGNORECASE)


def parse_message(payload: dict) -> dict:
    """Canonical body, its sections, a content hash, and attachment file names."""
    plains: list[str] = []
    htmls: list[str] = []
    attachments: list[str] = []
    collect_parts(payload, plains, htmls, attachments)

    plain = "\n\n".join(p for p in plains if p.strip())
    html_text = "\n\n".join(t for t in (html_to_text(h) for h in htmls) if t.strip())
    use_plain = plain.strip() and not (html_text and len(plain.strip()) < _PLAIN_STUB_RATIO * len(html_text))
    body = normalize(plain if use_plain else html_text)
    return {
        "body": body,
        "body_sections": mark_sections(body),
        "content_hash": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "attachment_names": attachments,
    }


def collect_parts(part: dict, plains: list[str], htmls: list[str], attachments: list[str]) -> None:
    """Collect leaf parts. Containers (multipart/*) only hold other parts."""
    children = part.get("parts") or []
    if children:
        for child in children:
            collect_parts(child, plains, htmls, attachments)
        return
    if part.get("filename"):  # attachment or inline file: keep the name, never the contents
        attachments.append(part["filename"])
        return
    mime = (part.get("mimeType") or "").lower()
    if mime == "text/plain":
        plains.append(_decode(part))
    elif mime == "text/html":
        htmls.append(_decode(part))


def _charset(headers: list[dict]) -> str:
    for h in headers:
        if (h.get("name") or "").lower() == "content-type":
            match = _CHARSET_RE.search(h.get("value") or "")
            if match:
                charset = match.group(1).lower()
                # Senders often label UTF-8 text as ASCII; UTF-8 decodes ASCII identically.
                return "utf-8" if charset in ("us-ascii", "ascii") else charset
    return "utf-8"


def _decode(part: dict) -> str:
    data = (part.get("body") or {}).get("data")
    if not data:
        return ""
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    try:
        return raw.decode(_charset(part.get("headers") or []), errors="replace")
    except LookupError:  # unknown charset name
        return raw.decode("utf-8", errors="replace")


def html_to_text(html: str) -> str:
    """Readable text: no head/style/script, paragraphs as blank lines, lists as `* item`,
    table rows as `cell| cell`, entities unescaped, link text kept without URLs."""
    if not html.strip():
        return ""
    converter = html2text.HTML2Text()
    converter.body_width = 0  # no hard wrapping
    converter.ignore_links = True
    converter.ignore_images = True
    converter.ignore_emphasis = True
    converter.unicode_snob = True  # keep "–" and "é" rather than ASCII stand-ins
    return converter.handle(html)


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = INVISIBLE_RE.sub("", text)
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines).strip("\n")
    return re.sub(r"\n{3,}", "\n\n", text)


def _is_on_wrote_header(lines: list[str], i: int) -> bool:
    """`On <date>, <name> wrote:`, which mail clients often wrap onto a second line."""
    if not _ON_WROTE_START_RE.match(lines[i]):
        return False
    return lines[i].endswith("wrote:") or (i + 1 < len(lines) and lines[i + 1].endswith("wrote:"))


def _is_outlook_header(lines: list[str], i: int) -> bool:
    if _OUTLOOK_SEPARATOR_RE.match(lines[i]):
        return True
    return lines[i].startswith("From:") and any(line.startswith("Sent:") for line in lines[i + 1 : i + 4])


def mark_sections(body: str) -> list[dict]:
    """Label every line as body, quote, or signature; return contiguous [start, end) spans.

    Quotes: `On ... wrote:` headers and `>` lines, or everything after an Outlook
    `From:/Sent:` header. Signature: from a `-- ` line until the next quote. Nothing is
    removed; later stages decide how to use each section.
    """
    if not body:
        return []
    lines = body.split("\n")
    kinds: list[str] = []
    mode = "body"
    i = 0
    while i < len(lines):
        line = lines[i]
        if _is_outlook_header(lines, i):
            kinds += ["quote"] * (len(lines) - i)
            break
        if _is_on_wrote_header(lines, i):
            span = 1 if line.endswith("wrote:") else 2
            kinds += ["quote"] * span
            mode = "body"  # a signature ends where the quoted message begins
            i += span
            continue
        if _QUOTE_LINE_RE.match(line):
            kinds.append("quote")
            mode = "body"
        elif line == "--":  # "-- " after normalize strips trailing spaces
            mode = "signature"
            kinds.append("signature")
        elif not line.strip() and kinds:
            kinds.append(kinds[-1])  # blank lines join the section they follow
        else:
            kinds.append(mode)
        i += 1

    sections: list[dict] = []
    offset = 0
    for line, kind in zip(lines, kinds):
        end = offset + len(line) + 1  # + newline
        if sections and sections[-1]["type"] == kind:
            sections[-1]["end"] = end
        else:
            sections.append({"type": kind, "start": offset, "end": end})
        offset = end
    sections[-1]["end"] = len(body)  # the last line has no trailing newline
    return sections
