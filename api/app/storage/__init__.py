import posixpath
from pathlib import Path
from typing import Any, Protocol

from app.config import get_settings


class Storage(Protocol):
    """Blob storage keyed by relative path. Swap in another backend (see FsspecStorage) by implementing these four methods."""

    def save(self, key: str, data: bytes) -> None: ...
    def read(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root):
            raise ValueError(f"Storage key escapes root: {key!r}")
        return p

    def save(self, key: str, data: bytes) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class FsspecStorage:
    """Any fsspec filesystem: `file:///dir`, `s3://bucket/prefix` (needs the s3 extra: s3fs), `memory://` in tests.
    Everything goes through bytes, so nothing needs a local path (PDFs are opened from memory)."""

    def __init__(self, url: str, **storage_options: Any):
        import fsspec.core

        self.fs, root = fsspec.core.url_to_fs(url, **storage_options)
        self.root = root.rstrip("/")

    def _path(self, key: str) -> str:
        norm = posixpath.normpath(key)
        if key.startswith("/") or norm == ".." or norm.startswith("../") or norm == ".":
            raise ValueError(f"Storage key escapes root: {key!r}")
        return f"{self.root}/{norm}"

    def save(self, key: str, data: bytes) -> None:
        p = self._path(key)
        self.fs.makedirs(posixpath.dirname(p), exist_ok=True)  # a no-op on object stores
        with self.fs.open(p, "wb") as f:
            f.write(data)

    def read(self, key: str) -> bytes:
        return self.fs.cat_file(self._path(key))

    def exists(self, key: str) -> bool:
        return bool(self.fs.exists(self._path(key)))

    def delete(self, key: str) -> None:
        try:
            self.fs.rm(self._path(key))
        except FileNotFoundError:
            pass


def get_storage() -> Storage:
    s = get_settings()
    if s.storage_url:
        return FsspecStorage(s.storage_url)
    return LocalStorage(s.storage_dir)
