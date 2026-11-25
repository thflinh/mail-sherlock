"""parse_message: MIME walking, body choice, charset, HTML to text, normalization, sections."""

import base64

from email_parser import mark_sections, normalize, parse_message


def _data(text: str, encoding: str = "utf-8") -> str:
    return base64.urlsafe_b64encode(text.encode(encoding)).decode("ascii")


def leaf(mime: str, text: str, *, charset: str | None = None, encoding: str = "utf-8") -> dict:
    headers = [{"name": "Content-Type", "value": f"{mime}; charset={charset}"}] if charset else []
    return {"mimeType": mime, "headers": headers, "body": {"data": _data(text, encoding)}}


def multipart(kind: str, *parts: dict) -> dict:
    return {"mimeType": f"multipart/{kind}", "body": {"size": 0}, "parts": list(parts)}


def attachment(filename: str) -> dict:
    # Gmail returns attachment bytes only through attachmentId; inline data would never be read either.
    return {"mimeType": "application/pdf", "filename": filename, "body": {"attachmentId": "a1", "size": 1024}}


RECEIPT_HTML = (
    "<html><head><style>.price{color:#333}</style><title>Receipt</title></head><body>"
    "<h2>Arts &amp; Crafts</h2><table><tr><th>Program</th><th>Fee</th></tr>"
    "<tr><td>Pottery Wheel Basics</td><td>$145</td></tr></table>"
    "<p>Questions? <a href='https://example.com/help'>Contact us</a></p><script>track()</script></body></html>"
)


def test_plain_text_message():
    parsed = parse_message(leaf("text/plain", "Hi Alex,\n\nYour order shipped."))
    assert parsed["body"] == "Hi Alex,\n\nYour order shipped."
    assert parsed["attachment_names"] == []


def test_html_only_message_becomes_readable_text():
    body = parse_message(leaf("text/html", RECEIPT_HTML))["body"]
    assert "Arts & Crafts" in body and "Pottery Wheel Basics| $145" in body
    assert "Contact us" in body and "https://" not in body
    for noise in ("<", "color:", "track()", "Receipt"):
        assert noise not in body


def test_alternative_prefers_plain_text():
    payload = multipart("alternative", leaf("text/plain", "Plain version with the full details of your order."),
                        leaf("text/html", "<p>HTML version with the full details of your order.</p>"))
    assert parse_message(payload)["body"] == "Plain version with the full details of your order."


def test_stub_plain_part_falls_back_to_html():
    payload = multipart("alternative", leaf("text/plain", "View this email in your browser."),
                        leaf("text/html", RECEIPT_HTML * 3))
    assert "Pottery Wheel Basics" in parse_message(payload)["body"]


def test_html_body_with_attachment_is_not_empty():
    payload = multipart("mixed", multipart("alternative", leaf("text/html", RECEIPT_HTML)), attachment("invoice.pdf"))
    parsed = parse_message(payload)
    assert "$145" in parsed["body"]
    assert parsed["attachment_names"] == ["invoice.pdf"]


def test_declared_charset_is_used():
    payload = leaf("text/plain", "Le café ouvre à 8 h.", charset="windows-1252", encoding="cp1252")
    assert parse_message(payload)["body"] == "Le café ouvre à 8 h."


def test_unknown_charset_falls_back_to_utf8():
    assert parse_message(leaf("text/plain", "Café", charset="x-made-up"))["body"] == "Café"


def test_normalize_line_endings_spaces_and_invisible_characters():
    text = "Hello Alex,\r\n\r\n\r\n\r\nSee​ you   \r\nsoon\n\n"
    assert normalize(text) == "Hello Alex,\n\nSee you\nsoon"


def test_content_hash_follows_the_text():
    a = parse_message(leaf("text/plain", "Same text"))["content_hash"]
    assert a == parse_message(leaf("text/html", "<p>Same text</p>"))["content_hash"]
    assert a != parse_message(leaf("text/plain", "Other text"))["content_hash"]


def _labeled(body: str) -> list[tuple[str, str]]:
    return [(s["type"], body[s["start"]:s["end"]]) for s in mark_sections(body)]


def test_sections_cover_the_whole_body_without_gaps():
    body = "Thanks!\n\n--\nPriya\n\nOn Tue, Alex wrote:\n> See you at 2."
    sections = mark_sections(body)
    assert sections[0]["start"] == 0 and sections[-1]["end"] == len(body)
    assert all(a["end"] == b["start"] for a, b in zip(sections, sections[1:]))


def test_reply_signature_and_quote():
    body = (
        "Perfect, see you then!\n\n--\nPriya Shah\n\n"
        "On Tue, Alex Rivera <alex@example.com> wrote:\n"
        "> How about Blue Door Cafe at 2 PM?\n>\n"
        "> On Mon, Priya wrote:\n>> Want to catch up Saturday?"
    )
    labeled = _labeled(body)
    assert [kind for kind, _ in labeled] == ["body", "signature", "quote"]
    assert "Blue Door Cafe" in labeled[2][1]  # quoted text is kept, only labeled


def test_on_wrote_header_wrapped_over_two_lines():
    body = "Sounds good.\n\nOn Tue, Nov 11, 2026 at 9:14 AM Alex Rivera <alex@example.com>\nwrote:\n> Lunch Friday?"
    labeled = _labeled(body)
    assert [kind for kind, _ in labeled] == ["body", "quote"]
    assert labeled[1][1].startswith("On Tue")


def test_outlook_header_quotes_the_rest():
    body = "Approved.\n\nFrom: Jordan Lee\nSent: Monday, November 10, 2026 4:02 PM\nTo: Alex\nSubject: Budget\n\nPlease approve."
    assert [kind for kind, _ in _labeled(body)] == ["body", "quote"]


def test_inline_replies_return_to_body():
    body = "> Can you make Thursday?\nYes, Thursday works.\n> And the room?\nRoom 204."
    assert [kind for kind, _ in _labeled(body)] == ["quote", "body", "quote", "body"]


def test_empty_message():
    parsed = parse_message({"mimeType": "text/plain", "body": {"size": 0}})
    assert parsed["body"] == "" and parsed["body_sections"] == []
