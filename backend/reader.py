"""Turns one email into the blocks that the reading panel shows.

The page never gets the HTML of an email. Scripts, styles, pictures and hidden text stay here, and the
page builds what it shows from text and checked links.

A block is {"kind": "heading" | "text" | "item", "parts": [...], "quote": bool}, and an item of a
numbered list also has a "number". A part is {"text": str, "href": str | None, "bold": bool}.
"""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from email_parser import INVISIBLE_RE, collect_parts, mark_sections, normalize

# An HTML version with this much less text than the plain one is made of pictures.
_PICTURES_RATIO = 0.2
_LONGEST_LINK_NAME = 40
_WRAPPED_LINE = 60  # a plain-text line this long goes on in the next line,
_MAYBE_WRAPPED_LINE = 40  # and one this long if the next line starts with a small letter

_BLOCK_TAGS = {
    "address", "article", "blockquote", "center", "dd", "div", "dl", "dt", "footer", "form", "h1", "h2", "h3", "h4",
    "h5", "h6", "header", "hr", "li", "main", "ol", "p", "pre", "section", "table", "tr", "ul",
}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_VOID_TAGS = {"area", "base", "br", "col", "hr", "img", "input", "link", "meta", "source", "wbr"}
_HIDDEN_TAGS = {"script", "style", "title", "template", "noscript", "svg", "select", "textarea"}
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|max-height\s*:\s*0(?![.\d]*[1-9])", re.IGNORECASE)
_QUOTE_CLASS = re.compile(r"\b(gmail_quote|yahoo_quoted)\b")

_LINK = re.compile(r"(?:https?://|mailto:|tel:)[^\s<>\"]+", re.IGNORECASE)
_LOOKS_LIKE_LINK = re.compile(r"(?:https?://|www\.)\S+|(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?", re.IGNORECASE)
_DECORATION = re.compile(r"[\s\-–—_=*~|/\\#.<>+·•]*")
_PICTURE = re.compile(r"!\[([^\]\n]*)\]\([^)\n]*\)|\[(?:image|cid):[^\]\n]*\]", re.IGNORECASE)
_SIGNATURE_PICTURE = re.compile(r"image\d+\.\w+", re.IGNORECASE)  # what Outlook calls them
_ESCAPED = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|<>~])")
_HEADING_LINE = re.compile(r"#{1,6}\s+(.+?)[\s#]*")
_ITEM_LINE = re.compile(r"(?:[-*•·]|(\d{1,3})[.)])\s+(.+)")
_MARKED = re.compile(
    r"\[(?P<name>[^\]\n]*)\]\(\s*<?(?P<target>(?:https?://|mailto:|tel:)[^\s)>]+)>?[^)\n]*\)"
    r"|<?(?P<link>(?:https?://|mailto:)[^\s<>\"]+)>?"
    r"|(?<![\w*])\*{1,2}(?P<bold>[^\s*](?:[^*\n]*[^\s*])?)\*{1,2}(?![\w*])"
    r"|(?<![\w_])_{1,2}(?P<slanted>[^\s_](?:[^_\n]*[^\s_])?)_{1,2}(?![\w_])",
    re.IGNORECASE,
)


def _checked(url: str | None) -> str | None:
    """The link, or None if it isn't a web, mail or phone link."""
    url = re.sub(r"\s", "", url or "")
    if not _LINK.fullmatch(url):
        return None
    try:
        return url if url.lower().startswith(("mailto:", "tel:")) or urlsplit(url).hostname else None
    except ValueError:  # for example "http://[broken"
        return None


def _short_name(url: str) -> str:
    """ "meet.google.com/abc-defg", or only the site if the rest is long. Always where the link really goes."""
    if url.lower().startswith(("mailto:", "tel:")):
        return url.split(":", 1)[1].split("?")[0]
    link = urlsplit(url)
    site = link.hostname.removeprefix("www.")
    name = site + link.path.rstrip("/")
    return name if len(name) <= _LONGEST_LINK_NAME else site


class _Blocks:
    """Collects parts, and turns them into a block when the paragraph ends."""

    def __init__(self):
        self.blocks: list[dict] = []
        self.parts: list[dict] = []

    def add(self, text: str, href: str | None = None, bold: bool = False) -> None:
        """Text as the sender wrote it, which can have links and markdown marks in it."""
        if href:
            self._part(text.replace("**", ""), href, bold)
            return
        end = 0
        for m in _MARKED.finditer(text):
            self._part(text[end : m.start()], None, bold)
            end = m.end()
            if m["target"]:
                self._part(m["name"].replace("**", ""), _checked(m["target"]), bold)
            elif m["link"]:
                url = m["link"].rstrip(".,;:!?)*]'")
                self._part(url, _checked(url), bold)
                if not m[0].endswith(">"):
                    end = m.start("link") + len(url)
            else:
                self.add(m["bold"] or m["slanted"], None, bold or bool(m["bold"]))
        self._part(text[end:], None, bold)

    def _part(self, text: str, href: str | None, bold: bool) -> None:
        if not href:
            text = text.replace("**", "")
        if not self.parts or self.parts[-1]["text"].endswith((" ", "\n")):
            text = text.lstrip(" ")
        if not text:
            return
        last = self.parts[-1] if self.parts else None
        if last and (last["href"], last["bold"]) == (href, bold):
            last["text"] += text
        else:
            self.parts.append({"text": text, "href": href, "bold": bold})

    def ends_with(self, end: str) -> bool:
        return bool(self.parts) and self.parts[-1]["text"].endswith(end)

    def end(self, kind: str = "text", quote: bool = False, number: str | None = None) -> bool:
        """Finish the block. False if there was nothing to show in it."""
        parts, self.parts = self.parts, []
        for part in parts:
            part["text"] = re.sub(r" *\n *", "\n", part["text"])
            # The name of a link must not hide where it goes, and a long address is no name.
            if part["href"] and _LOOKS_LIKE_LINK.fullmatch(part["text"].strip()):
                part["text"] = _short_name(part["href"])
        while parts and not (text := parts[0]["text"].lstrip(" \n·")):
            parts.pop(0)
        if parts:
            parts[0]["text"] = text
        while parts and not (text := parts[-1]["text"].rstrip(" \n·")):
            parts.pop()
        if parts:
            parts[-1]["text"] = text
        if _DECORATION.fullmatch("".join(p["text"] for p in parts)):
            return False
        block = {"kind": kind, "parts": parts, "quote": quote}
        self.blocks.append({**block, "number": number} if number else block)
        return True


class _HtmlReader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out = _Blocks()
        # The element that hides its content, or that holds the earlier messages, and how many of the
        # same name are open in it. Emails often leave other elements open.
        self.hidden: list | None = None
        self.quote: list | None = None
        self.href: str | None = None
        self.bold = self.pre = 0
        self.kind = "text"
        self.number: str | None = None
        self.lists: list[int | None] = []  # the last number of each open list, None for one with dots

    def end_block(self) -> None:
        if self.out.end(self.kind, self.quote is not None, self.number) and self.kind == "item":
            self.kind, self.number = "text", None  # a second paragraph of the item has no dot

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            self.hidden[1] += tag == self.hidden[0]
            return
        attr = {name: value or "" for name, value in attrs}
        if tag not in _VOID_TAGS and (
            tag in _HIDDEN_TAGS or "hidden" in attr or _HIDDEN_STYLE.search(attr.get("style", ""))
        ):
            self.hidden = [tag, 1]
            return
        if tag in _BLOCK_TAGS:
            self.end_block()
        if self.quote:
            self.quote[1] += tag == self.quote[0]
        elif _QUOTE_CLASS.search(attr.get("class", "")) or (tag == "blockquote" and attr.get("type") == "cite"):
            self.end_block()
            self.quote = [tag, 1]
        elif attr.get("id", "").endswith("divRplyFwdMsg"):  # Outlook: everything from here on
            self.quote = ["", 1]

        if tag == "br":
            if self.out.ends_with("\n"):
                self.end_block()
            else:
                self.out.add("\n", self.href)
        elif tag == "img" and self.href and (self.out.blocks or self.out.parts):  # the first one is a logo
            self.out.add(attr.get("alt", ""), self.href)  # often a picture is the button
        elif tag == "a":
            self.href = _checked(attr.get("href"))
        elif tag in ("b", "strong"):
            self.bold += 1
        elif tag in ("td", "th") and self.out.parts and not self.out.ends_with("· "):
            self.out.add(" · ")
        elif tag == "pre":
            self.pre += 1
        elif tag in _HEADINGS:
            self.kind = "heading"
        elif tag in ("ul", "ol"):
            self.lists.append(0 if tag == "ol" else None)
        elif tag == "li":
            self.kind, self.number = "item", None
            if self.lists and self.lists[-1] is not None:
                self.lists[-1] += 1
                self.number = str(self.lists[-1])

    def handle_endtag(self, tag):
        if self.hidden:
            self.hidden[1] -= tag == self.hidden[0]
            if not self.hidden[1]:
                self.hidden = None
            return
        if tag in _BLOCK_TAGS:
            self.end_block()
        if self.quote:
            self.quote[1] -= tag == self.quote[0]
            if not self.quote[1]:
                self.end_block()
                self.quote = None
        if tag == "a":
            self.href = None
        elif tag in ("b", "strong"):
            self.bold = max(0, self.bold - 1)
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
        elif tag in _HEADINGS or tag == "li":
            self.kind, self.number = "text", None
        elif tag in ("ul", "ol") and self.lists:
            self.lists.pop()

    def handle_data(self, data):
        if not self.hidden:
            data = INVISIBLE_RE.sub("", data)
            self.out.add(data if self.pre else re.sub(r"\s+", " ", data), self.href, self.bold > 0)


def _from_html(html: str) -> list[dict]:
    reader = _HtmlReader()
    reader.feed(html)
    reader.close()
    reader.end_block()
    return reader.out.blocks


def _from_text(text: str) -> list[dict]:
    text = normalize(text)
    out = _Blocks()
    for section in mark_sections(text):
        quote = section["type"] == "quote"
        kind, number, before = "text", None, ""
        lines = [line.lstrip("> ") if quote else line.strip() for line in text[section["start"] : section["end"]].split("\n")]
        lines = [_ESCAPED.sub(r"\1", _PICTURE.sub(r"\1", line)).strip() for line in lines]
        i = 0
        while i < len(lines):
            line = lines[i]
            i += 1
            heading, item = _HEADING_LINE.fullmatch(line), _ITEM_LINE.fullmatch(line)
            if _DECORATION.fullmatch(line) or heading or item:
                out.end(kind, quote, number)
                kind, number, before = "text", None, ""
            if _DECORATION.fullmatch(line):
                continue
            if heading:
                out.add(heading[1])
                out.end("heading", quote)
                continue
            if item:
                kind, number, line = "item", item[1], item[2]
            if before:
                wrapped = len(before) >= (_MAYBE_WRAPPED_LINE if line[0].islower() else _WRAPPED_LINE)
                out.add(" " if wrapped else "\n")
            # "Join with Google Meet", and its link alone in the next line.
            link = lines[i].strip("<>()") if i < len(lines) else ""
            if _LINK.fullmatch(link) and "://" not in line and len(line) <= 80 and line[-1] not in ".!?,;":
                out.add(line.rstrip(":"), _checked(link))
                before = "\n"
                i += 1
                continue
            if "|" in line and "://" not in line:  # the cells of a table
                line = re.sub(r"\s*\|\s*", " · ", line.strip("| "))
            out.add(line)
            before = line
        out.end(kind, quote, number)
    return out.blocks


def _text_length(blocks: list[dict]) -> int:
    return sum(len(p["text"]) for b in blocks for p in b["parts"])


def read_email(doc: dict, payload: dict | None) -> dict:
    """What the panel shows of a stored email. Without `payload`, its Gmail message, links have no targets."""
    plains: list[str] = []
    htmls: list[str] = []
    if payload:
        collect_parts(payload, plains, htmls, [])
    blocks = _from_html("\n".join(htmls))
    plain = _from_text("\n\n".join(plains) or doc.get("body") or "")
    if _text_length(blocks) < _PICTURES_RATIO * _text_length(plain):
        blocks = plain

    # Apple Mail writes "On Friday, Kim wrote:" above the earlier message, not in it.
    for before, block in zip(blocks, blocks[1:]):
        if block["quote"] and not before["quote"] and before["parts"][-1]["text"].endswith("wrote:"):
            before["quote"] = True
    # The panel folds earlier messages. In a forwarded email they are what it is about.
    if re.match(r"\s*fwd?:", doc.get("subject", ""), re.IGNORECASE) or all(b["quote"] for b in blocks):
        for block in blocks:
            block["quote"] = False
    return {
        "id": doc["id"],
        "subject": doc.get("subject", ""),
        "sender": doc.get("sender", ""),
        "date": doc.get("date", ""),
        "attachments": [n for n in doc.get("attachment_names", []) if not _SIGNATURE_PICTURE.fullmatch(n)],
        "blocks": blocks,
    }
