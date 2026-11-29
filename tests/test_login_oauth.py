"""Tests for login.py OAuth2/INI replacement (tekore/pydantic-free for Android & Desktop parity)."""
import ast
import os
import sys
import urllib.parse

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import login  # noqa: E402


def test_login_module_does_not_import_tekore_or_pydantic():
    src_path = os.path.join(ROOT, "login.py")
    tree = ast.parse(open(src_path, encoding="utf-8").read())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "tekore" not in imported
    assert "pydantic" not in imported


def test_config_read_write_preserves_keys_and_matches_tekore_format(tmp_path, monkeypatch):
    cfg = tmp_path / "tekore_cfg.ini"
    monkeypatch.setattr(login, "cfg_filename", str(cfg))
    monkeypatch.setattr(login, "legacy_cfg_filename", str(tmp_path / "none.ini"))

    login._write_config(("cid_1", "sec_1", "http://127.0.0.1:5000/callback", None))
    assert login.is_client_configured()
    assert not login.is_user_logged_in()
    assert login._read_config(str(cfg), return_refresh=True) == (
        "cid_1", "sec_1", "http://127.0.0.1:5000/callback", None,
    )

    # Partial update preserves previous credentials while setting refresh token.
    login._write_config((None, None, None, "ref_tok_123"))
    assert login.is_user_logged_in()
    assert login._read_config(str(cfg), return_refresh=True) == (
        "cid_1", "sec_1", "http://127.0.0.1:5000/callback", "ref_tok_123",
    )

    # Cross-check compatibility with tekore.config_from_file in desktop dev env.
    import tekore as tk
    assert tk.config_from_file(str(cfg), return_refresh=True) == (
        "cid_1", "sec_1", "http://127.0.0.1:5000/callback", "ref_tok_123",
    )


def test_token_exchange_and_user_auth_flow(tmp_path, monkeypatch):
    cfg = tmp_path / "tekore_cfg.ini"
    monkeypatch.setattr(login, "cfg_filename", str(cfg))
    monkeypatch.setattr(login, "legacy_cfg_filename", str(tmp_path / "none.ini"))
    login._write_config(("my_cid", "my_sec", "http://127.0.0.1:5000/callback", None))

    with pytest.raises(ValueError, match="RefreshToken"):
        login.get_user_token()

    calls = []

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    def fake_post(url, auth=None, data=None, timeout=None):
        calls.append((url, auth, data))
        if data["grant_type"] == "client_credentials":
            return FakeResp({"access_token": "client_tok"})
        if data["grant_type"] == "authorization_code":
            return FakeResp({"access_token": "user_acc", "refresh_token": "user_ref"})
        return FakeResp({"access_token": "refreshed_acc"})

    monkeypatch.setattr(login.requests, "post", fake_post)

    assert login._request_client_token("my_cid", "my_sec") == "client_tok"
    auth = login._UserAuth("my_cid", "my_sec", "http://127.0.0.1:5000/callback", login.login_scope)
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(auth.url).query)
    assert qs["client_id"] == ["my_cid"]
    assert qs["state"] == [auth.state]
    assert qs["response_type"] == ["code"]

    with pytest.raises(ValueError, match="state"):
        auth.request_token("code_1", "wrong_state")

    tok = auth.request_token("code_1", auth.state)
    assert tok.access_token == "user_acc"
    assert tok.refresh_token == "user_ref"

    login._write_config((None, None, None, tok.refresh_token))
    refreshed = login.get_user_token()
    assert refreshed.access_token == "refreshed_acc"
    assert len(calls) == 3
