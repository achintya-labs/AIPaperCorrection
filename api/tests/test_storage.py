"""The Storage protocol, run against every backend: the local folder and fsspec (its in-memory filesystem here)."""

import uuid

import pytest

from app.config import get_settings
from app.storage import FsspecStorage, LocalStorage, get_storage


@pytest.fixture(params=["local", "fsspec-memory", "fsspec-file"])
def store(request, tmp_path):
    if request.param == "local":
        return LocalStorage(tmp_path)
    if request.param == "fsspec-file":
        return FsspecStorage(f"file://{tmp_path}")
    return FsspecStorage(f"memory://{uuid.uuid4().hex}")


def test_round_trip_exists_delete(store):
    assert not store.exists("a/b/c.bin")
    store.save("a/b/c.bin", b"\x00\x01data")
    assert store.exists("a/b/c.bin")
    assert store.read("a/b/c.bin") == b"\x00\x01data"
    store.save("a/b/c.bin", b"new")  # overwrite
    assert store.read("a/b/c.bin") == b"new"
    store.delete("a/b/c.bin")
    assert not store.exists("a/b/c.bin")
    store.delete("a/b/c.bin")  # deleting a missing key is not an error


def test_missing_read_raises(store):
    with pytest.raises(FileNotFoundError):
        store.read("nope.pdf")


@pytest.mark.parametrize("key", ["../x", "a/../../x", "/etc/passwd"])
def test_keys_cannot_escape_the_root(store, key):
    with pytest.raises(ValueError):
        store.save(key, b"x")


def test_get_storage_picks_the_backend(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    monkeypatch.delenv("STORAGE_URL", raising=False)
    get_settings.cache_clear()
    try:
        assert isinstance(get_storage(), LocalStorage)
        monkeypatch.setenv("STORAGE_URL", "memory://picked")
        get_settings.cache_clear()
        assert isinstance(get_storage(), FsspecStorage)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
