"""Renaming a speaker: made-up library, no network, no HTTP."""
import json

import pytest

import rename
import sync


@pytest.fixture
def library(tmp_path, monkeypatch):
    for name, value in (("DATA_DIR", tmp_path / "data"), ("MANIFEST", tmp_path / "data" / "manifest.json"),
                        ("TEXT_DIR", tmp_path / "transcripts")):
        monkeypatch.setattr(sync, name, value)
    entry = {"id": "r1", "base": "2026-03-04_0815_Talk_r1", "name": "Talk", "title": "A talk",
             "start_local": "2026-03-04 08:15", "duration_ms": 61000, "source": "whisper"}
    segments = [{"s": 0, "e": 1000, "sp": "Speaker 1", "t": "Hello."},
                {"s": 1000, "e": 2000, "sp": "Speaker 2", "t": "Hi."},
                {"s": 2000, "e": 3000, "sp": "Speaker 1", "t": "Bye."}]
    sync.write_transcript(entry, segments, "A summary.")
    sync.save_manifest({"r1": entry})
    return entry


def test_every_line_of_the_speaker_changes_in_json_and_markdown(library):
    result = rename.rename_speaker("r1", "Speaker 1", "  Walid ")
    assert result == {"changed": 2, "name": "Walid", "speakers": ["Walid", "Speaker 2"]}
    data = sync.read_transcript(library)
    assert [seg["sp"] for seg in data["segments"]] == ["Walid", "Speaker 2", "Walid"]
    assert data["summary"] == "A summary."
    text = (sync.TEXT_DIR / f"{library['base']}.md").read_text(encoding="utf-8")
    assert "**Walid:** Hello." in text and "Speaker 1" not in text


def test_renaming_to_an_existing_name_merges(library):
    result = rename.rename_speaker("r1", "Speaker 2", "Speaker 1")
    assert result["speakers"] == ["Speaker 1"]


def test_manifest_is_left_alone(library):
    before = sync.MANIFEST.read_text(encoding="utf-8")
    rename.rename_speaker("r1", "Speaker 1", "Walid")
    assert sync.MANIFEST.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("entry_id,old,new,status", [
    ("nope", "Speaker 1", "X", 404), ("r1", "Speaker 9", "X", 404), ("r1", "Speaker 1", " *_` ", 400)])
def test_bad_requests_are_refused(library, entry_id, old, new, status):
    with pytest.raises(rename.RenameError) as err:
        rename.rename_speaker(entry_id, old, new)
    assert err.value.status == status


def test_label_is_one_short_plain_line():
    assert rename.clean_label("a\n**b**_c_\t[d]") == "a b c d"
    assert len(rename.clean_label("x" * 100)) == rename.MAX_LABEL
