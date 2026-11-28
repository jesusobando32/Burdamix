import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import const
import download_diagnostics
from gui import backend


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_allowed_links_blocks_spoofed_hosts_schemes_and_ports():
    assert backend._is_allowed_link("https://open.spotify.com/track/123")
    assert backend._is_allowed_link("https://developer.spotify.com/dashboard")
    assert backend._is_allowed_link("https://github.com/jesusobando32/Burdamix")
    assert backend._is_allowed_link("https://github.com/jesusobando32/Burdamix/issues")

    for bad in (
        "http://open.spotify.com/track/123",
        "javascript:alert(1)",
        "file:///C:/Windows/win.ini",
        "https://open.spotify.com.evil.com/",
        "https://github.com/jesusobando32/BurdamixFake",
        "https://user:pass@open.spotify.com/",
        "https://open.spotify.com:8443/",
        None,
    ):
        assert not backend._is_allowed_link(bad), bad


def test_is_inside_prevents_path_traversal_and_prefix_confusion(tmp_path):
    root = tmp_path / "downloads"
    sibling = tmp_path / "downloads_secret"
    root.mkdir()
    sibling.mkdir()
    assert backend._is_inside(str(root), str(root / "tracks" / "a.mp3")) is True
    assert backend._is_inside(str(root), str(root)) is False
    assert backend._is_inside(str(root), str(root / ".." / "downloads_secret" / "x.mp3")) is False
    assert backend._is_inside(str(root), str(sibling / "x.mp3")) is False


def test_utils_uses_list_args_without_shell_true():
    with open(os.path.join(ROOT, "utils.py"), encoding="utf-8") as f:
        src = f.read()
    assert "shell=True" not in src


def test_web_activity_hardens_webview_and_url_schemes():
    with open(os.path.join(ROOT, "android", "app", "src", "main", "java", "app", "burdamix", "WebActivity.kt"), encoding="utf-8") as f:
        kt = f.read()
    assert "allowFileAccess = false" in kt
    assert "allowContentAccess = false" in kt
    assert 'scheme != "https" && scheme != "http"' in kt


def test_diagnostics_report_never_exposes_spotify_secrets(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(const, "data_dir", lambda: str(data_dir))
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "SUPER_SECRET_VALUE_999")
    (data_dir / "tekore_cfg.ini").write_text("SPOTIFY_CLIENT_SECRET=CFG_SECRET_888\n", encoding="utf-8")
    dl = tmp_path / "dl"
    dl.mkdir()
    rep = download_diagnostics.diagnose(str(dl))
    text = str(rep)
    assert "SUPER_SECRET_VALUE_999" not in text
    assert "CFG_SECRET_888" not in text
