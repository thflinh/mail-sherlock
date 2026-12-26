"""read_email: what the reading panel gets, from the HTML and the plain text of an email."""

import pytest
from reader import read_email
from test_email_parser import leaf, multipart


def read(payload=None, **doc) -> list[dict]:
    return read_email({"id": "e1", **doc}, payload)["blocks"]


def html(text: str, **doc) -> list[dict]:
    return read(leaf("text/html", text), **doc)


def plain(text: str, **doc) -> list[dict]:
    return read(leaf("text/plain", text), **doc)


def text_of(blocks: list[dict]) -> list[str]:
    return ["".join(p["text"] for p in b["parts"]) for b in blocks]


def links(blocks: list[dict]) -> list[tuple]:
    return [(p["text"], p["href"]) for b in blocks for p in b["parts"] if p["href"]]


INVITE = """This event has been updated
Changed: title, description


Interview with Nora Lind
Tuesday Dec 15, 2026 ⋅ 2pm – 2:45pm

Location
Video call (instructions in description)
https://www.maps.example/search/Video+call+(instructions+in+description)?hl=en

Join the video call
https://meet.example.com/abc-defg-hij?hs=224


Join by phone
(US) +1 555-0100
PIN: 000000000

Location: This is a web conference.
You can join this meeting from your computer, tablet, or smartphone.
https://calendar.example/events/5e7822d8-cb1a-4058-ba55-000000000000/video_call

View all guest info
https://calendar.example/event?action=VIEW&eid=am80a2wyZzZsMXEwazJoNHY2ZmlvMGM1ZTAgdHJ1bmduZ3V5&tok=MTkjYWJi

~~//~~
Invitation from the calendar: https://calendar.example/calendar/

You are receiving this email because you are subscribed to calendar
notifications. To stop receiving these emails, go to
https://calendar.example/calendar/r/settings, select this calendar.
"""


def test_plain_invite_has_named_links_and_no_long_addresses():
    blocks = plain(INVITE)
    assert ("Join the video call", "https://meet.example.com/abc-defg-hij?hs=224") in links(blocks)
    assert "View all guest info" in dict(links(blocks))
    assert "calendar.example" in dict(links(blocks))  # below a sentence: only the site
    shown = "\n".join(text_of(blocks))
    assert "https://" not in shown and "~~" not in shown and "eid=" not in shown
    assert "Interview with Nora Lind\nTuesday Dec 15, 2026" in shown  # short lines stay lines
    assert "calendar notifications. To stop receiving these emails, go to calendar.example/" in shown  # one sentence


def test_markdown_marks_become_formatting():
    blocks = plain(
        "## Your *order*\n\n**Total:** $42.10\n\n* Blue mug\n- Tea\\_pot\n\n1. Open the box\n2. Drink\n\n---\n\n"
        "![logo](https://shop.example/logo.png)\n[Track it](https://shop.example/t?x=1) or [image: Shop] write _today_."
    )
    assert [(b["kind"], b.get("number")) for b in blocks] == [
        ("heading", None), ("text", None), ("item", None), ("item", None), ("item", "1"), ("item", "2"), ("text", None)]
    assert text_of(blocks) == [
        "Your order", "Total: $42.10", "Blue mug", "Tea_pot", "Open the box", "Drink", "logo\nTrack it or  write today."]
    assert blocks[1]["parts"][0] == {"text": "Total:", "href": None, "bold": True}
    assert links(blocks) == [("Track it", "https://shop.example/t?x=1")]


NEWSLETTER = """<!doctype html><html><head><title>News</title><style>.a{color:red}</style></head><body>
<div style="display:none;max-height:0">Preview text for the inbox &#847;&zwnj;</div>
<table><tr><td><table><tr><td><a href="https://shop.example"><img src="https://shop.example/logo.png" alt="The Shop"></a></td></tr></table>
<h1>Winter   sale</h1><p>Everything is <b>20% off</b><br>until Friday.</p>
<ul><li><p>Mugs</p></li><li>Tea pots</li></ul><ol><li>Pick<li>Pay</ol>
<a href="https://shop.example/tea"><img src="https://shop.example/tea.png" alt="See the teas"></a>
<a href="https://click.example/track/9f8e7d6c5b4a?u=1"><table><tr><td>Shop&nbsp;now</td></tr></table></a>
<table><tr><td>Mug</td><td></td><td>$5</td></tr><tr><td>Total</td><td>$5</td></tr></table>
<img src="https://click.example/pixel.gif" width="1"></td></tr></table><script>track()</script></body></html>"""


def test_html_newsletter_becomes_blocks():
    blocks = html(NEWSLETTER)
    assert [(b["kind"], t) for b, t in zip(blocks, text_of(blocks))] == [
        ("heading", "Winter sale"), ("text", "Everything is 20% off\nuntil Friday."),
        ("item", "Mugs"), ("item", "Tea pots"), ("item", "Pick"), ("item", "Pay"),
        ("text", "See the teas"), ("text", "Shop now"), ("text", "Mug · $5"), ("text", "Total · $5")]
    assert [b.get("number") for b in blocks[2:6]] == [None, None, "1", "2"]
    assert ("Shop now", "https://click.example/track/9f8e7d6c5b4a?u=1") in links(blocks)


@pytest.mark.parametrize("href", ["javascript:alert(1)", " java\nscript:alert(1)", "data:text/html,x", "http://[broken", "/local"])
def test_only_web_mail_and_phone_links_are_links(href):
    blocks = html(f'<p>Please <a href="{href}">click here</a></p>')
    assert text_of(blocks) == ["Please click here"] and links(blocks) == []
    assert links(plain(f"Please [click here]({href})")) == []


def test_a_link_named_like_an_address_shows_where_it_goes():
    blocks = html('<a href="https://bank.example@evil.example/login">https://www.bank.example/login</a>')
    assert links(blocks) == [("evil.example/login", "https://bank.example@evil.example/login")]
    assert text_of(html('<a href="https://evil.example">bank.example</a>')) == ["evil.example"]


def test_html_is_used_unless_it_is_only_pictures():
    words = "The parcel arrives on Friday between nine and noon."
    named = leaf("text/html", f'<p>{words} <a href="https://post.example/1">Track</a></p>')
    assert links(read(multipart("alternative", leaf("text/plain", words), named))) == [("Track", "https://post.example/1")]
    assert text_of(read(multipart("alternative", leaf("text/plain", words), leaf("text/html", "<img src='x'>")))) == [words]


@pytest.mark.parametrize("earlier", [
    '<div class="gmail_quote">On Fri, Kim wrote:<blockquote>Lunch?</blockquote></div>',
    'On Fri, Kim wrote:<blockquote type="cite"><div>Lunch?</div></blockquote>',
])
def test_earlier_messages_are_marked(earlier):
    blocks = html(f"<div>Yes!</div>{earlier}<p>Kind regards</p>")
    assert [(t, b["quote"]) for b, t in zip(blocks, text_of(blocks))] == [
        ("Yes!", False), ("On Fri, Kim wrote:", True), ("Lunch?", True), ("Kind regards", False)]


def test_earlier_messages_in_plain_text_are_marked_without_arrows():
    blocks = plain("Yes!\n\nOn Fri, Kim wrote:\n> Lunch?\n>\n> > At noon")
    assert [(t, b["quote"]) for b, t in zip(blocks, text_of(blocks))] == [
        ("Yes!", False), ("On Fri, Kim wrote:\nLunch?", True), ("At noon", True)]


def test_a_forwarded_email_is_not_folded():
    text = '<div>See below</div><div class="gmail_quote">---------- Forwarded message ---------<br>From: Kim<p>Lunch?</p></div>'
    assert {b["quote"] for b in html(text, subject="Fwd: Lunch")} == {False}
    assert {b["quote"] for b in html('<div class="gmail_quote">Lunch?</div>', subject="Lunch")} == {False}


def test_stored_text_is_shown_when_gmail_cannot_be_reached():
    seen = read_email({"id": "e1", "subject": "Fees", "body": "Pottery| $145\n\nSee you", "attachment_names": ["image001.png", "a.pdf"]}, {})
    assert text_of(seen["blocks"]) == ["Pottery · $145", "See you"]
    assert seen["attachments"] == ["a.pdf"] and "body" not in seen


def test_an_email_without_text():
    assert html("<img src='x'>") == [] and read({}) == []
