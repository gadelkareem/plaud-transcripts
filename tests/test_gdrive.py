"""The Google Drive source, with a made-up Drive: rclone and ffprobe are never run."""
import json

import pytest

import gdrive
import sync


@pytest.fixture
def drive(monkeypatch):
    """A fake Drive folder: {"files": [...]}; records every download."""
    state = {"files": [], "downloads": [], "calls": []}

    def rclone(*args, timeout):
        state["calls"].append(args)
        if args[0] == "lsjson":
            return json.dumps(state["files"])
        if args[:2] == ("backend", "copyid"):
            state["downloads"].append(args[3])
            with open(args[4], "wb") as fh:
                fh.write(b"audio " + args[3].encode())
            return ""
        raise AssertionError(f"unexpected rclone call: {args}")

    monkeypatch.setenv("GDRIVE_FOLDER_ID", "folder123")
    monkeypatch.delenv("GDRIVE_DEVICE", raising=False)
    monkeypatch.setattr(gdrive, "_rclone", rclone)
    monkeypatch.setattr(gdrive, "probe", lambda path: ("2026-03-04T08:15:00.000000Z", 61_000))
    return state


def drive_file(file_id, path, md5):
    return {"ID": file_id, "Name": path.split("/")[-1], "Path": path, "Size": 9,
            "ModTime": "2026-05-06T07:08:09.000Z", "Hashes": {"md5": md5}}


def test_off_without_a_folder_id(library, monkeypatch):
    monkeypatch.delenv("GDRIVE_FOLDER_ID", raising=False)
    monkeypatch.setattr(gdrive, "_rclone", lambda *a, **k: pytest.fail("rclone was called"))
    manifest = {}
    assert sync.fetch_gdrive(manifest) == 0 and manifest == {}


def test_new_file_is_imported_once(library, drive):
    drive["files"] = [drive_file("AAA111", "Recording.m4a", "m1"), drive_file("DOC", "notes.pdf", "m9")]
    manifest = {}
    assert sync.fetch_gdrive(manifest) == 1
    entry = manifest["gdrive-AAA111"]
    assert entry["origin"] == "gdrive" and entry["device"] == "phone"
    assert entry["gdrive_id"] == "AAA111" and entry["md5"] == "m1"
    assert entry["duration_ms"] == 61_000 and entry["start_utc"].startswith("2026-03-04T08:15:00")
    assert entry["audio"].endswith(".m4a") and (library / entry["audio"]).read_bytes() == b"audio AAA111"
    assert "source" not in entry  # so the normal passes transcribe it
    assert [p.name for p in (library / "audio").iterdir()] == [entry["audio"].split("/")[1]]
    # The saved manifest is enough to skip it next time.
    assert sync.fetch_gdrive(sync.load_manifest()) == 0
    assert drive["downloads"] == ["AAA111"]


def test_same_names_are_separate_recordings(library, drive):
    drive["files"] = [drive_file("AAA111", "Recording.m4a", "m1"), drive_file("BBB222", "Recording.m4a", "m2")]
    manifest = {}
    assert sync.fetch_gdrive(manifest) == 2
    assert len({e["audio"] for e in manifest.values()}) == 2


def test_same_audio_under_another_id_is_not_imported_twice(library, drive):
    drive["files"] = [drive_file("AAA111", "Recording.m4a", "m1")]
    manifest = {}
    sync.fetch_gdrive(manifest)
    drive["files"].append(drive_file("CCC333", "Recording (1).m4a", "m1"))
    assert sync.fetch_gdrive(manifest) == 0
    assert sync.fetch_gdrive(manifest) == 0
    assert list(manifest) == ["gdrive-AAA111"] and manifest["gdrive-AAA111"]["gdrive_same"] == ["CCC333"]
    assert drive["downloads"] == ["AAA111"]


def test_subfolder_names_the_device(library, drive, monkeypatch):
    drive["files"] = [drive_file("WWW444", "Watch/New Recording 3.m4a", "m4")]
    manifest = {}
    sync.fetch_gdrive(manifest)
    assert manifest["gdrive-WWW444"]["device"] == "watch"
    monkeypatch.setenv("GDRIVE_DEVICE", "iPhone")
    assert gdrive.device_of("Recording.m4a") == "iphone"


def test_watch_voice_memo_is_told_by_its_encoder_tag(monkeypatch, tmp_path):
    monkeypatch.delenv("GDRIVE_DEVICE", raising=False)
    audio = tmp_path / "a.m4a"
    monkeypatch.setattr(gdrive, "encoder_of", lambda path: "com.apple.VoiceMemos (Watch Version 27.2 (Build 1))")
    assert gdrive.device_of("Recording.m4a", audio) == "watch"
    assert gdrive.device_of("Folder/Recording.m4a", audio) == "folder"  # a subfolder wins
    monkeypatch.setattr(gdrive, "encoder_of", lambda path: "com.apple.VoiceMemos (iPhone Version 27.2)")
    assert gdrive.device_of("Recording.m4a", audio) == "phone"
    monkeypatch.setattr(gdrive, "encoder_of", lambda path: "")
    assert gdrive.device_of("Recording.m4a", audio) == "phone"


def test_drive_is_only_listed_and_downloaded(library, drive):
    drive["files"] = [drive_file("AAA111", "Recording.m4a", "m1")]
    sync.fetch_gdrive({})
    assert {call[0] if call[0] != "backend" else call[1] for call in drive["calls"]} == {"lsjson", "copyid"}


def test_failed_download_leaves_nothing_behind(library, drive, monkeypatch):
    drive["files"] = [drive_file("AAA111", "Recording.m4a", "m1")]

    def broken(file_id, dest):
        dest.write_bytes(b"half")
        raise gdrive.DriveError("network down")

    monkeypatch.setattr(gdrive, "download", broken)
    manifest = {}
    with pytest.raises(gdrive.DriveError):
        sync.fetch_gdrive(manifest)
    assert manifest == {} and list((library / "audio").iterdir()) == []


def test_recording_time_falls_back_to_the_drive_time(library, drive, monkeypatch):
    monkeypatch.setattr(gdrive, "probe", lambda path: ("", 0))
    drive["files"] = [drive_file("AAA111", "Recording.m4a", "m1")]
    manifest = {}
    sync.fetch_gdrive(manifest)
    assert manifest["gdrive-AAA111"]["start_utc"].startswith("2026-05-06T07:08:09")


def test_drive_recordings_join_the_passes_newest_first(library, drive):
    manifest = {
        "p": {"id": "p", "start_utc": "2026-09-01T00:00:00+00:00"},
        "gdrive-a": {"id": "gdrive-a", "origin": "gdrive", "start_utc": "2026-01-01T00:00:00+00:00"},
        "gdrive-b": {"id": "gdrive-b", "origin": "gdrive", "start_utc": "2026-02-01T00:00:00+00:00"},
    }
    assert sync.gdrive_recordings(manifest) == [{"id": "gdrive-b"}, {"id": "gdrive-a"}]
    assert sync.gdrive_recordings(manifest, 1) == [{"id": "gdrive-b"}]


def test_untitled_drive_recording_gets_a_hint_title(library):
    entry = {"id": "gdrive-AAA111", "base": "b", "name": "Recording", "origin": "gdrive",
             "device": "phone", "gdrive_id": "AAA111", "source": "whisper"}
    sync.write_transcript(entry, [{"s": 0, "e": 1, "sp": "", "t": "buy milk"}], "")
    sync.add_title_hints({entry["id"]: entry})
    assert entry["title"] == "No summary · buy milk"
    text = (library / entry["transcript"]).read_text(encoding="utf-8")
    assert "Google Drive (phone), file id AAA111" in text and "Plaud id" not in text
