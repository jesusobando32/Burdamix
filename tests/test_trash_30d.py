import importlib.util
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import const
from gui import backend


def _load_host_module():
    host_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "android",
        "app",
        "src",
        "main",
        "python",
        "burdamix_host.py",
    )
    spec = importlib.util.spec_from_file_location("burdamix_host_test", host_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_purge_old_trash_removes_only_items_older_than_30_days(tmp_path):
    host = _load_host_module()
    tdir = tmp_path / "papelera"
    tdir.mkdir()
    old_file = tdir / "1000-vieja.mp3"
    old_meta = tdir / "1000-vieja.mp3.meta.json"
    new_file = tdir / "9999-reciente.mp3"
    old_file.write_bytes(b"old")
    old_meta.write_text("{}", encoding="utf-8")
    new_file.write_bytes(b"new")

    old_ts = time.time() - (31 * 86400)
    os.utime(old_file, (old_ts, old_ts))
    os.utime(old_meta, (old_ts, old_ts))

    host._purge_old_trash(str(tdir))
    assert not old_file.exists() and not old_meta.exists()
    assert new_file.exists()


def test_trash_list_restore_and_empty_safely(tmp_path, monkeypatch):
    monkeypatch.setattr(const, "data_dir", lambda: str(tmp_path / "data"))
    dl_dir = tmp_path / "Music" / "Burdamix"
    (dl_dir / "tracks").mkdir(parents=True)
    tdir = tmp_path / "papelera"
    tdir.mkdir()

    api = backend.Api()
    monkeypatch.setattr(api, "_downloads_dir", lambda: str(dl_dir))
    api._trash_dir = str(tdir)

    trashed = tdir / "1700000000-Mora - Volando.mp3"
    trashed.write_bytes(b"AUDIO")
    orig_target = str(dl_dir / "tracks" / "Mora - Volando.mp3")
    (tdir / "1700000000-Mora - Volando.mp3.meta.json").write_text(
        json.dumps({"original_path": orig_target, "deleted_at": time.time(), "name": "Mora - Volando.mp3"}),
        encoding="utf-8",
    )

    listed = api.trash_list()
    assert listed["supported"] is True and len(listed["items"]) == 1
    assert listed["items"][0]["days_left"] >= 29

    res = api.trash_restore([trashed.name])
    assert res["ok"] is True and res["restored"] == 1
    assert os.path.isfile(orig_target) and open(orig_target, "rb").read() == b"AUDIO"
    assert api.trash_list()["items"] == []

    # Escape attempt via meta original_path outside downloads_dir is deflected safely inside restored/
    escaped = tdir / "1700000001-evil.mp3"
    escaped.write_bytes(b"SAFE")
    (tdir / "1700000001-evil.mp3.meta.json").write_text(
        json.dumps({"original_path": str(tmp_path / "outside.mp3"), "deleted_at": time.time(), "name": "evil.mp3"}),
        encoding="utf-8",
    )
    res2 = api.trash_restore([escaped.name])
    assert res2["restored"] == 1
    assert not (tmp_path / "outside.mp3").exists()
    assert (dl_dir / "restored" / "evil.mp3").is_file()

    # Empty remaining bin
    (tdir / "1700000002-drop.mp3").write_bytes(b"X")
    emptied = api.trash_empty()
    assert emptied == {"ok": True, "removed": 1}
    assert os.listdir(tdir) == []
