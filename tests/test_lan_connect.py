"""Tests for LAN Connect: UDP discovery parsing, PIN/QR pairing, remote control, Range streaming, and handoff."""
import json
import os
import sys
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import lan_connect  # noqa: E402


class _Lib:
    def __init__(self, paths):
        self._paths = paths

    def path_of(self, track_id):
        return self._paths.get(track_id)


def test_parse_connect_qr_and_http_url():
    url, pid, pin = lan_connect.parse_connect_qr(
        "burdamix-connect://1?url=http%3A%2F%2F192.168.1.40%3A51000&id=abc123&pin=0429"
    )
    assert url == "http://192.168.1.40:51000"
    assert pid == "abc123"
    assert pin == "0429"

    u2, pid2, pin2 = lan_connect.parse_connect_qr("http://192.168.1.40:51000/")
    assert u2 == "http://192.168.1.40:51000"
    assert pid2 == "" and pin2 == ""

    for bad in ("", "burdamix-connect://1?url=ftp://x:21&pin=1234", "http://192.168.1.40"):
        with pytest.raises(ValueError):
            lan_connect.parse_connect_qr(bad)


def test_pairing_remote_commands_handoff_and_range_streaming(tmp_path):
    mp3_a = tmp_path / "song_a.mp3"
    payload = bytes(range(256)) * 40  # 10240 bytes
    mp3_a.write_bytes(payload)

    srv_a = lan_connect.ConnectService(
        str(tmp_path / "a_peers.json"),
        _Lib({"t1": str(mp3_a)}),
        device_name="PC-Casa",
        platform="desktop",
        host_ip="127.0.0.1",
        enable_discovery=False,
    )
    srv_b = lan_connect.ConnectService(
        str(tmp_path / "b_peers.json"),
        _Lib({}),
        device_name="Pixel-B",
        platform="android",
        host_ip="127.0.0.1",
        enable_discovery=False,
    )
    srv_a.start()
    srv_b.start()
    try:
        pair_info = srv_a.begin_pairing()
        assert len(pair_info["pin"]) == 4
        assert pair_info["qr_uri"].startswith("data:image/svg+xml;base64,")

        # Bad PIN is rejected
        with pytest.raises(urllib.error.HTTPError) as bad_pin:
            lan_connect.pair_with_peer(srv_b, pair_info["url"], pin="9999")
        assert bad_pin.value.code == 403

        # Good QR pairs cleanly and persists trusted peer
        paired = lan_connect.pair_with_peer(srv_b, pair_info["code"])
        assert paired["ok"] is True
        assert paired["peer"]["name"] == "PC-Casa"
        assert srv_b.status()["trusted"][0]["id"] == srv_a.device_id
        assert srv_a.status()["trusted"][0]["id"] == srv_b.device_id

        # Simulate UDP discovery between peers on LAN
        pkt = json.dumps({
            "app": lan_connect.DISCOVERY_APP,
            "v": 1,
            "type": "announce",
            "id": srv_b.device_id,
            "name": "Pixel-B",
            "platform": "android",
            "port": srv_b.port,
        }).encode("utf-8")
        srv_a._on_udp_packet(pkt, ("127.0.0.1", 47621), None)
        assert any(p["id"] == srv_b.device_id and p["paired"] for p in srv_a.discovered_peers())

        # Local state & remote fetch
        srv_b.report_local_state({"playing": True, "pos": 14.5, "duration": 180.0, "volume": 0.7, "track": {"id": "x", "title": "Luna"}})
        rem = lan_connect.fetch_remote_state(srv_a, srv_b.device_id)
        assert rem["playing"] is True
        assert rem["track"]["title"] == "Luna"

        # Handoff A -> B generates valid authenticated HTTP Range stream URL
        ho = lan_connect.send_handoff(
            srv_a,
            srv_b.device_id,
            {"track": {"id": "t1", "title": "Normal", "artist": "Feid"}, "queue": [{"id": "t1", "title": "Normal", "artist": "Feid"}], "pos": 12.0, "playing": True},
        )
        assert ho["ok"] is True
        cmds = srv_b.poll_commands()
        assert len(cmds) == 1
        assert cmds[0]["action"] == "handoff"
        stream_url = cmds[0]["payload"]["track"]["stream_url"]
        assert f"/connect/stream/t1" in stream_url

        req = urllib.request.Request(stream_url, headers={"Range": "bytes=100-199"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 206
            assert resp.headers.get("Content-Range") == f"bytes 100-199/{len(payload)}"
            assert resp.read() == payload[100:200]

        # Remote command without valid peer/token fails
        unauth = urllib.request.Request(
            f"{srv_a.base_url()}/connect/stream/t1?peer={srv_b.device_id}&token=fake"
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(unauth, timeout=5)
        assert exc.value.code == 401

        # Forget peer revokes access
        srv_a.forget_peer(srv_b.device_id)
        with pytest.raises(urllib.error.HTTPError) as revoked:
            urllib.request.urlopen(urllib.request.Request(stream_url), timeout=5)
        assert revoked.value.code == 401
    finally:
        srv_a.stop()
        srv_b.stop()
