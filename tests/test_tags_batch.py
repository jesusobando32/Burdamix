import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from apis.song_info import SongInfo
from gui.tags_jobs import TagJobs


def _wait_idle(jobs: TagJobs, timeout=6.0):
    deadline = time.time() + timeout
    while jobs.busy and time.time() < deadline:
        time.sleep(0.02)
    assert not jobs.busy


class _FakeIdentifyResult:
    def __init__(self, path):
        self.tags = None
        self.error = None
        self.sure = True
        self.candidates = [SongInfo(title=os.path.basename(path), artist="Artist", album="Album", year="2023", track_number=1)]


class _FakeTagger:
    def __init__(self, slow_event=None):
        self.slow_event = slow_event
        self.active_per_path = {}
        self.overlap_detected = False
        self.guard = threading.Lock()

    def identify(self, path, title=None, artist=None):
        if self.slow_event is not None:
            self.slow_event.wait(0.05)
        return _FakeIdentifyResult(path)

    @staticmethod
    def changes(tags, candidate):
        return []

    def apply(self, path, info, rename=False, style="artist_title"):
        with self.guard:
            if self.active_per_path.get(path):
                self.overlap_detected = True
            self.active_per_path[path] = True
        try:
            time.sleep(0.01)
            return {"path": path, "cover": False, "genre": "Pop", "cover_problem": None, "cover_thumb": None}
        finally:
            with self.guard:
                self.active_per_path[path] = False


def test_tag_jobs_batching_and_progress_events(tmp_path):
    files = []
    for i in range(12):
        p = tmp_path / f"song_{i}.mp3"
        p.write_bytes(b"MP3")
        files.append(str(p))

    qpath = tmp_path / "tags_queue.json"
    jobs = TagJobs(tagger=_FakeTagger(), queue_path=str(qpath), batch_size=5, workers=2)
    import tagwriter
    original_read = tagwriter.read_tags
    tagwriter.read_tags = lambda p: tagwriter.TagInfo(path=p, title="", artist="", duration=10.0)
    try:
        res = jobs.identify(files, skip_complete=False)
        assert res["ok"] is True
        _wait_idle(jobs)
    finally:
        tagwriter.read_tags = original_read

    events = jobs.get_events()
    progress_batches = {e["batch"] for e in events if e["kind"] == "progress" and e.get("batch")}
    assert progress_batches >= {1, 2, 3}
    assert events[-1]["kind"] == "finished" and events[-1]["total"] == 12 and events[-1]["error"] is None
    assert jobs.pending_recovery() is None  # cleaned after successful completion


def test_tag_jobs_pause_resume_and_persistent_cancel_recovery(tmp_path):
    files = []
    for i in range(8):
        p = tmp_path / f"track_{i}.mp3"
        p.write_bytes(b"MP3")
        files.append(str(p))

    gate = threading.Event()
    qpath = tmp_path / "tags_queue.json"
    jobs = TagJobs(tagger=_FakeTagger(slow_event=gate), queue_path=str(qpath), batch_size=4, workers=1)

    import tagwriter
    original_read = tagwriter.read_tags
    tagwriter.read_tags = lambda p: tagwriter.TagInfo(path=p, title="", artist="", duration=10.0)
    try:
        assert jobs.identify(files, skip_complete=False)["ok"]
        assert jobs.pause() is True
        assert jobs.status()["paused"] is True
        assert jobs.resume() is True
        assert jobs.status()["paused"] is False
        time.sleep(0.05)
        jobs.cancel()
        gate.set()
        _wait_idle(jobs)
    finally:
        tagwriter.read_tags = original_read

    assert qpath.exists()
    recovery = jobs.pending_recovery()
    assert recovery is not None and recovery["job"] == "identify" and len(recovery["paths"]) >= 1


def test_per_file_lock_prevents_concurrent_corruption(tmp_path):
    song = str(tmp_path / "same.mp3")
    with open(song, "wb") as f:
        f.write(b"MP3")
    fake = _FakeTagger()
    jobs = TagJobs(tagger=fake)
    info = SongInfo(title="X", artist="Y")

    import tagwriter
    orig_safe = jobs._safe_tags
    jobs._safe_tags = lambda p: None
    try:
        threads = [threading.Thread(target=jobs._apply_one, args=(song, info, False, "artist_title")) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        jobs._safe_tags = orig_safe

    assert fake.overlap_detected is False
