"""Streaming SHA-256 of files with bounded memory."""
from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass

CHUNK = 1024 * 1024


@dataclass(frozen=True)
class FileDigest:
    size: int
    sha256: str | None  # None when hashing was skipped because the size already differs


def _open_nofollow(path: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    return os.open(path, flags)


def sha256_file(path: str, expected_size: int | None = None) -> FileDigest:
    """Hash `path`, reading through one open handle (size and bytes come from the same file).

    If `expected_size` is given and the opened file has a different size, the hash is skipped.
    Raises OSError on failure and ValueError if the opened object is not a regular file.
    """
    fd = _open_nofollow(path)
    with os.fdopen(fd, "rb", buffering=0) as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not a regular file")
        if expected_size is not None and st.st_size != expected_size:
            return FileDigest(st.st_size, None)
        h = hashlib.sha256()
        buf = bytearray(CHUNK)
        view = memoryview(buf)
        total = 0
        while True:
            n = fh.readinto(view)
            if not n:
                break
            h.update(view[:n])
            total += n
        return FileDigest(total, h.hexdigest())


def snapshot_file(src: str, dst: str, expected_size: int | None = None) -> FileDigest:
    """Copy `src` to a new file `dst` and hash the bytes as they are copied (one read of one open handle).

    The digest describes exactly the bytes now in `dst`, so a reader of `dst` sees the hashed bytes even if
    `src` changes afterwards. `dst` must not exist (it is created exclusively). If `expected_size` is given and
    differs from the opened file's size, nothing is copied and the digest's sha256 is None.
    Raises OSError on failure and ValueError if `src` is not a regular file.
    """
    fd = _open_nofollow(src)
    with os.fdopen(fd, "rb", buffering=0) as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not a regular file")
        if expected_size is not None and st.st_size != expected_size:
            return FileDigest(st.st_size, None)
        out_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(out_fd, "wb", buffering=0) as out:
            h = hashlib.sha256()
            buf = bytearray(CHUNK)
            view = memoryview(buf)
            total = 0
            while True:
                n = fh.readinto(view)
                if not n:
                    break
                h.update(view[:n])
                out.write(view[:n])
                total += n
        return FileDigest(total, h.hexdigest())
