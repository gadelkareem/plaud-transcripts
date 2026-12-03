import json
import threading
import time
import urllib.error

import pytest

import sync


def viewer_rows(library):
    text = (library / "data" / "index.js").read_text(encoding="utf-8")
    return {r["id"]: r for r in json.loads(text.split("window.RECORDER_INDEX = ")[1].split(";\nwindow.RECORDER_BUILT")[0])}


def recording(number, name):
    return {"id": f"rec{number:06d}", "name": name, "start_at": f"2026-01-{number:02d}T10:00:00", "duration": 1000}


# --------------------------------------------------------------------------- pure helpers
def test_slugify():
    assert sync.slugify('a/b: "c"?') == "a-b-c"
    assert sync.slugify("2026-01-02 10:30:00") == ""
    assert len(sync.slugify("x" * 200)) == 60


def test_fmt_clock():
    assert sync.fmt_clock(65_000) == "01:05"
    assert sync.fmt_clock(3_661_000) == "1:01:01"


def test_audio_extension():
    assert sync.audio_extension("https://example.com/a/b.OGG?sig=1") == ".ogg"
    assert sync.audio_extension("https://example.com/download") == ".mp3"


def test_plan_languages_ignores_a_stray_window():
    guesses = [("en", 0.9)] * 40 + [("fr", 0.9)] + [("en", 0.2)]
    assert sync.plan_languages(guesses) == ["en"] * 42


def test_plan_languages_keeps_a_real_switch():
    plan = sync.plan_languages([("en", 0.9)] * 3 + [("ar", 0.9)] * 3)
    assert plan == ["en"] * 3 + ["ar"] * 3
    assert sync.language_label(plan) in ("en+ar", "ar+en")


def test_drop_repeats():
    segs = [{"t": t} for t in ["hello", "thank you", "thank you", "thank you", "bye", "go go go go go"]]
    assert [s["t"] for s in sync.drop_repeats(segs)] == ["hello", "bye"]


def test_long_audio_is_transcribed_in_pieces(monkeypatch):
    sizes = []

    def fake(piece, model, language):
        sizes.append(len(piece))
        return [(0.0, 1.0, f"piece {len(sizes)}")]

    monkeypatch.setattr(sync, "_transcribe_piece", fake)
    windows = sync.MAX_PIECE_WINDOWS * 2 + 5
    size = sync.WINDOW_SECONDS * 16000
    segs = sync.whisper_segments(range(windows * size), "model", ["en"] * windows)
    assert max(sizes) == sync.MAX_PIECE_WINDOWS * size and len(sizes) == 3
    assert [s["s"] for s in segs] == [0, 1_800_000, 3_600_000]


# --------------------------------------------------------------------------- API limits
@pytest.fixture
def clock(monkeypatch):
    """A fake clock: sleeping moves it on at once."""
    state = {"now": 1000.0, "slept": []}

    def sleep(seconds):
        state["slept"].append(seconds)
        state["now"] += seconds

    monkeypatch.setattr(sync.time, "monotonic", lambda: state["now"])
    monkeypatch.setattr(sync.time, "sleep", sleep)
    monkeypatch.setattr(sync, "_calls", [])
    return state


def test_throttle_never_exceeds_the_limit(clock):
    times = []
    for _ in range(30):
        sync._throttle()
        times.append(clock["now"])
    for start in times:
        assert sum(1 for t in times if start <= t < start + 60) <= sync.MAX_CALLS_PER_MINUTE


@pytest.mark.parametrize("header, wait", [({"Retry-After": "7"}, 7), ({}, 60)])
def test_429_waits_before_retrying(clock, monkeypatch, header, wait):
    replies = [urllib.error.HTTPError("u", 429, "slow down", header, None), b'{"ok": true}']

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return replies_left

    def urlopen(request, timeout):
        nonlocal replies_left
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        replies_left = item
        return Reply()

    replies_left = b""
    monkeypatch.setattr(sync, "access_token", lambda force_refresh=False: "test-token")
    monkeypatch.setattr(sync.urllib.request, "urlopen", urlopen)
    assert sync.api_get("/x") == {"ok": True}
    assert clock["slept"] == [wait]


def test_list_recordings_pages_and_removes_duplicates(monkeypatch):
    pages = [[{"id": str(i)} for i in range(100)], [{"id": "99"}, {"id": "100"}]]
    monkeypatch.setattr(sync, "api_get", lambda path: {"data": pages.pop(0)})
    assert len(sync.list_recordings()) == 101


# --------------------------------------------------------------------------- storage, viewer
def test_transcript_round_trip(library):
    entry = {"id": "rec000001", "base": "b", "name": "n"}
    segments = [{"s": 0, "e": 900, "sp": "Speaker 1", "t": "مرحبا ); , { hello"}]
    sync.write_transcript(entry, segments, "- a summary")
    assert sync.read_transcript(entry) == {"segments": segments, "summary": "- a summary"}
    assert entry["has_summary"] and entry["chars"] == len(segments[0]["t"])


def test_viewer_shows_progress_but_never_saves_it(library):
    manifest = {
        "a": {"id": "a", "audio": "audio/a.mp3"},
        "b": {"id": "b"},
        "c": {"id": "c", "source": "plaud"},
        "d": {"id": "d", "audio": "audio/d.mp3"},
    }
    sync.working(manifest, manifest["d"], "Transcribing")
    sync.save_manifest(manifest)
    rows = viewer_rows(library)
    assert rows["a"]["progress"] == "Waiting for transcription"
    assert rows["b"]["progress"] == "Waiting for audio"
    assert "progress" not in rows["c"]
    assert rows["d"]["progress"] == "Transcribing" and rows["d"]["audio"]
    assert "progress" not in (library / "data" / "manifest.json").read_text(encoding="utf-8")


def test_saving_while_another_thread_changes_the_manifest(library):
    manifest = {str(i): {"id": str(i), "start_utc": "x"} for i in range(300)}
    stop = threading.Event()

    def churn():
        n = 0
        while not stop.is_set():
            n += 1
            manifest[str(300 + n % 2000)] = {"id": str(300 + n % 2000)}
            manifest["1"][f"k{n % 50}"] = n
            manifest["1"].pop(f"k{(n + 25) % 50}", None)

    thread = threading.Thread(target=churn)
    thread.start()
    try:
        for _ in range(60):
            sync.save_manifest(manifest)
            sync.build_viewer(manifest)
            sync.add_title_hints(manifest)
    finally:
        stop.set()
        thread.join()


# --------------------------------------------------------------------------- new recordings
@pytest.fixture
def plaud(monkeypatch):
    """A fake Plaud account: append to the returned list to add a recording."""
    listed = []
    monkeypatch.setattr(sync, "list_recordings", lambda since=None: list(listed))
    monkeypatch.setattr(sync, "api_get", lambda path: {"presigned_url": "https://example.com/a.mp3"})
    monkeypatch.setattr(sync, "download_audio", lambda url, dest: dest.write_bytes(b"x"))
    return listed


class Args:
    force_local = False


def test_fetch_new_downloads_only_what_is_new(library, plaud):
    done = {"id": "rec000001", "base": "done", "audio": "audio/done.mp3", "source": "whisper"}
    manifest = {done["id"]: dict(done)}
    plaud.extend([recording(1, "Old"), recording(2, "New")])
    sync.fetch_new(manifest, None, Args())
    assert manifest["rec000001"] == done
    assert (library / manifest["rec000002"]["audio"]).exists()
    assert viewer_rows(library)["rec000001"]["id"] and not sync._working


def test_fetch_new_survives_one_bad_recording(library, plaud, monkeypatch):
    def download(url, dest):
        if "Bad" in dest.name:
            raise OSError("download failed")
        dest.write_bytes(b"x")

    monkeypatch.setattr(sync, "download_audio", download)
    manifest = {}
    plaud.extend([recording(1, "Bad"), recording(2, "Good")])
    sync.fetch_new(manifest, None, Args())
    assert manifest["rec000001"]["error"] == "download failed"
    assert manifest["rec000002"]["audio"] and not sync._working


def test_new_recording_appears_while_another_is_transcribed(library, plaud, monkeypatch):
    plaud.append(recording(1, "Old"))
    original = sync.Watcher.__init__
    monkeypatch.setattr(sync.Watcher, "__init__",
                        lambda self, m, s, a, interval: original(self, m, s, a, 0.05))
    monkeypatch.setenv("DIARIZE", "0")
    monkeypatch.setattr(sync.sys, "argv", ["sync.py", "--no-summary"])
    seen = {}

    def slow_transcription(path):
        plaud.append(recording(2, "New"))  # arrives while the main run is busy
        deadline = time.time() + 10
        while time.time() < deadline:
            rows = viewer_rows(library)
            if rows.get("rec000002", {}).get("progress") == "Waiting for transcription":
                break
            time.sleep(0.05)
        seen.update(viewer_rows(library))
        raise RuntimeError("no model in tests")

    monkeypatch.setattr(sync, "load_samples", slow_transcription)
    before = threading.active_count()
    assert sync.main() == 1  # the fake transcription "fails"
    assert seen["rec000001"]["progress"] == "Transcribing" and seen["rec000001"]["audio"]
    assert seen["rec000002"]["progress"] == "Waiting for transcription" and seen["rec000002"]["audio"]
    assert sync.load_manifest()["rec000002"]["audio"]
    assert threading.active_count() == before  # the watcher stopped
