"""The code around the local models (parsing replies, labelling speakers); no model is loaded."""
import pytest

import diarize
import summarize


@pytest.mark.parametrize("reply", [
    '{"title": "Budget talk", "summary": "- one"}',
    'Sure: {“title”: “Budget talk”, “summary”: “- one”}',
    '{"title": "Budget talk", "summary": ["one"]}',
    '{"title": "Budget talk", "summary": "- one"',  # cut off
])
def test_parse_model_reply(reply):
    assert summarize._parse(reply) == ("Budget talk", "- one")


def test_parse_rejects_nonsense():
    with pytest.raises(ValueError):
        summarize._parse("no idea")


def test_sample_keeps_start_and_end():
    text = "START" + "a" * 50_000 + "END"
    excerpt, note = summarize._sample(text, 8_000)
    assert excerpt.startswith("START") and excerpt.endswith("END") and note
    assert len(excerpt) < 8_100
    assert summarize._sample("short", 8_000) == ("short", "")


def test_tags_are_cleaned(monkeypatch):
    reply = '{"tags": ["#Work", "work", "phone_call", "会议", "a", "b", "c", "d"]}'
    monkeypatch.setattr(summarize, "_ask", lambda *args: reply)
    assert summarize.tags_for("t", "body", "model") == ["work", "phone call", "a", "b", "c"]


def test_speaker_labels_are_numbered_by_first_appearance():
    segments = [{"s": 0, "e": 5000}, {"s": 5000, "e": 10000}, {"s": 10000, "e": 15000}]
    count = diarize.label(segments, [(0, 5000, 7), (5000, 10000, 2), (10000, 15000, 7)])
    assert count == 2
    assert [s["sp"] for s in segments] == ["Speaker 1", "Speaker 2", "Speaker 1"]


def test_tiny_speaker_is_folded_into_a_neighbour():
    segments = [{"s": 0, "e": 60000, "sp": "a"}, {"s": 60000, "e": 60100, "sp": "noise"},
                {"s": 90000, "e": 150000, "sp": "b"}]
    assert diarize.merge_minor(segments, 0.02) == 2
    assert [s["sp"] for s in segments] == ["Speaker 1", "Speaker 1", "Speaker 2"]


def test_threshold_rises_with_length():
    assert diarize.default_threshold(5) == 0.55
    assert diarize.default_threshold(60) == diarize.default_threshold(600) == 0.7
