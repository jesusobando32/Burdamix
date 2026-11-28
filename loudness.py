"""Track loudness measurement and ReplayGain reading for optional volume normalization.

Disabled by default; enabled only when the user turns on volume normalization in Settings.
"""
import os
import re
import subprocess

from mutagen import File as MutagenFile

import utils

TARGET_LUFS = -14.0
MIN_GAIN_DB = -12.0
MAX_GAIN_DB = 6.0

_LUFS_RE = re.compile(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS\b")
_DB_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")


def _clamp_db(value: float) -> float:
    return round(max(MIN_GAIN_DB, min(MAX_GAIN_DB, float(value))), 2)


def read_gain_db(path: str) -> float | None:
    """Read ReplayGain / R128 track gain (in dB) from audio tags if present."""
    if not path or not os.path.isfile(path):
        return None
    try:
        audio = MutagenFile(path)
        tags = getattr(audio, "tags", None)
        if not tags:
            return None
        for key in ("TXXX:REPLAYGAIN_TRACK_GAIN", "replaygain_track_gain", "TXXX:replaygain_track_gain"):
            if key in tags:
                raw = tags[key]
                text = str(raw[0] if isinstance(raw, (list, tuple)) else getattr(raw, "text", [raw])[0])
                m = _DB_RE.search(text)
                if m:
                    return _clamp_db(float(m.group(1)))
        if "R128_TRACK_GAIN" in tags:
            raw = tags["R128_TRACK_GAIN"]
            val = float(raw[0] if isinstance(raw, (list, tuple)) else raw)
            # R128 tags use Q7.8 fixed-point dB centered at -23 LUFS
            return _clamp_db((val / 256.0) + (TARGET_LUFS - (-23.0)))
    except Exception:
        return None
    return None


def measure_gain_db(path: str, timeout: float = 12.0) -> float | None:
    """Measure integrated EBU R128 loudness via FFmpeg and return gain adjustment toward -14 LUFS."""
    tagged = read_gain_db(path)
    if tagged is not None:
        return tagged
    if not path or not os.path.isfile(path):
        return None
    try:
        ffmpeg = utils.ffmpeg_command()
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-nostats",
                "-i",
                path,
                "-af",
                "ebur128=framelog=quiet",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    matches = _LUFS_RE.findall(proc.stderr or "")
    if not matches:
        return None
    try:
        lufs = float(matches[-1])
    except ValueError:
        return None
    return _clamp_db(TARGET_LUFS - lufs)


def _no_window_kwargs() -> dict:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}
