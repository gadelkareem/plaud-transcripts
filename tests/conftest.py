"""Shared fixtures. All data is made up; no test touches the network or a real library."""
import os
import socket
import sys
import tempfile
from pathlib import Path

import pytest

# Before the project is imported: never fall back to the real library or login.
_scratch = tempfile.mkdtemp()
os.environ["RECORDER_LIBRARY"] = _scratch
os.environ["PLAUD_TOKEN_FILE"] = str(Path(_scratch) / "tokens.json")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sync  # noqa: E402


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Point sync.py at an empty temporary library."""
    data = tmp_path / "data"
    for name, value in {
        "LIBRARY": tmp_path, "AUDIO_DIR": tmp_path / "audio", "TEXT_DIR": tmp_path / "transcripts",
        "DATA_DIR": data, "MANIFEST": data / "manifest.json",
    }.items():
        monkeypatch.setattr(sync, name, value)
    monkeypatch.setattr(sync, "_working", {})
    return tmp_path
