import pytest

import mcp_server
import sync


@pytest.fixture
def archive(library, monkeypatch):
    monkeypatch.setattr(mcp_server, "LIBRARY", library)
    monkeypatch.setattr(mcp_server, "DATA_DIR", library / "data")
    manifest = {}
    for number, word in [(1, "apples"), (2, "bananas")]:
        entry = {"id": f"rec{number}", "base": f"b{number}", "name": f"Recording {number}",
                 "start_utc": f"2026-01-0{number}T10:00:00", "start_local": f"2026-01-0{number} 10:00",
                 "source": "whisper", "duration_ms": 60_000}
        sync.write_transcript(entry, [{"s": 1000, "e": 2000, "sp": "", "t": f"we talked about {word}"}], "")
        manifest[entry["id"]] = entry
    sync.save_manifest(manifest)


def test_list_is_newest_first_and_filters_by_date(archive):
    assert [r["id"] for r in mcp_server.list_recordings()["recordings"]] == ["rec2", "rec1"]
    assert mcp_server.list_recordings(date_to="2026-01-01")["total"] == 1


def test_search_and_read(archive):
    found = mcp_server.search_transcripts("APPLES")
    assert [r["id"] for r in found["results"]] == ["rec1"]
    assert found["results"][0]["snippets"][0]["at"] == "00:01"
    assert "apples" in mcp_server.get_transcript("rec1")["text"]


@pytest.mark.parametrize("bad", ["../secret", "..\\secret", "a/b", ""])
def test_ids_cannot_leave_the_library(archive, bad):
    assert mcp_server._content(bad) == {"segments": [], "summary": ""}


def test_unknown_id(archive):
    assert "error" in mcp_server.get_recording("nope")
