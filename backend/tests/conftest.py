import json
import re
import secrets
import zlib
from types import SimpleNamespace

import gmail
import numpy as np
import pytest
from evals import harness
from fastapi.testclient import TestClient

main = harness.import_main(live=False)  # blanks the database URI and Claude key before import


def fake_encode(texts: list[str]) -> np.ndarray:
    """Deterministic bag-of-words vectors, so tests never download the embedding model.

    Without the line with the date: its hour and minute can fall on the same number as a word of the question, and then the
    result depends on when the tests run.
    """
    out = np.zeros((len(texts), 384), dtype=np.float32)
    for i, text in enumerate(texts):
        for token in re.findall(r"[a-z0-9]+", re.sub(r"^Date: .*", "", text, flags=re.MULTILINE).lower()):
            out[i, zlib.crc32(token.encode()) % 384] += 1.0
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.where(norms == 0, 1, norms)


def fake_count_tokens(text: str) -> int:
    """Roughly what a WordPiece tokenizer counts: words and punctuation marks."""
    return len(re.findall(r"\w+|[^\w\s]", text))


@pytest.fixture(autouse=True)
def no_embedding_model(monkeypatch):
    import chunk_index
    import embeddings
    import search

    for module in (search, embeddings, chunk_index):
        monkeypatch.setattr(module, "encode", fake_encode)
    for module in (embeddings, chunk_index):
        monkeypatch.setattr(module, "count_tokens", fake_count_tokens)


class FakeFlow:
    """Google's consent screen. The `code` it returns is the address the user picked."""

    redirect_uri = "http://localhost:8000/auth/callback"
    code_verifier = "verifier"

    @classmethod
    def from_client_config(cls, _config, scopes, redirect_uri):
        return cls()

    def authorization_url(self, **_):
        state = secrets.token_hex(8)
        return f"https://accounts.google.com/?state={state}", state

    def fetch_token(self, code):
        self.credentials = SimpleNamespace(account=code, granted_scopes=gmail.SCOPES, to_json=lambda: json.dumps({"refresh_token": f"{code}-token"}))


class FakeProfile:
    """The one Gmail call the sign-in makes."""

    def __init__(self, address):
        self._address = address

    def users(self):
        return self

    def getProfile(self, userId):
        return self

    def execute(self):
        return {"emailAddress": self._address}


@pytest.fixture
def sign_in(monkeypatch):
    """Returns a function that signs a browser in through the real login endpoints, with Google faked."""
    monkeypatch.setattr(main, "Flow", FakeFlow)
    monkeypatch.setattr(main, "_load_credentials_config", dict)
    monkeypatch.setattr(main, "build", lambda *_, credentials, **__: FakeProfile(credentials.account))
    monkeypatch.setattr(main, "start_sync", lambda *_: None)  # signing in starts one; tests run it when they need it

    def sign_in(address: str, browser: TestClient | None = None) -> TestClient:
        browser = browser or TestClient(main.app)
        google = browser.get("/auth/login", follow_redirects=False).headers["location"]
        response = browser.get("/auth/callback", params={"code": address, "state": google.split("state=")[1]})
        assert response.status_code == 200, response.text
        return browser

    return sign_in
