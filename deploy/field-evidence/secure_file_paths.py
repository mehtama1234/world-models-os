"""Bounded regular-file reads and private exclusive writes without symlink traversal."""

from __future__ import annotations

import os
import re
import secrets
import stat
import time
import math
from pathlib import Path


MAX_READ_CHUNK = 1024 * 1024
PRIVATE_ARTIFACT_TEMP = re.compile(r"^\.worldos-artifact-[0-9a-f]{24}\.tmp$")


def _directory_fd(path: Path) -> int:
    if (os.name != "posix" or not all(hasattr(os, item) for item in ("O_NOFOLLOW", "O_DIRECTORY"))
            or os.open not in os.supports_dir_fd):
        raise ValueError("platform must support no-follow directory-relative file access")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    current_fd: int | None = None
    try:
        if path.is_absolute():
            current_fd = os.open("/", flags)
            parts = path.parts[1:]
        else:
            current_fd = os.open(".", flags)
            parts = path.parts
        for part in parts:
            if part in {"", ".", ".."}:
                raise ValueError("file paths must not contain empty, current, or parent components")
            next_fd = os.open(part, flags, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd
        return current_fd
    except Exception as exc:
        if current_fd is not None:
            try:
                os.close(current_fd)
            except OSError:
                pass
        if isinstance(exc, OSError):
            raise ValueError("file path must not traverse symlinked directories") from exc
        raise


def read_bounded_regular_file(path: Path, limit: int, label: str) -> bytes:
    if type(limit) is not int or limit < 0:
        raise ValueError("file size limit must be a nonnegative integer")
    parent_fd = _directory_fd(path.parent)
    try:
        if path.name in {"", ".", ".."}:
            raise ValueError("file path must name a regular file")
        try:
            file_fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent_fd)
        except OSError as exc:
            raise ValueError(f"{label} must be a readable regular file without symlink traversal") from exc
        try:
            before = os.fstat(file_fd)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError(f"{label} must be a regular file")
            if before.st_size > limit:
                raise ValueError(f"{label} exceeds {limit} bytes")
            chunks: list[bytes] = []
            size = 0
            while size <= limit:
                chunk = os.read(file_fd, min(MAX_READ_CHUNK, limit + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            if size > limit:
                raise ValueError(f"{label} exceeds {limit} bytes")
            after = os.fstat(file_fd)
            identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            if identity_before != identity_after or size != before.st_size:
                raise ValueError(f"{label} changed while being read")
            return b"".join(chunks)
        finally:
            os.close(file_fd)
    finally:
        os.close(parent_fd)


def read_owned_private_regular_file(path: Path, limit: int, label: str) -> bytes:
    """Read an owned private regular file through a stable no-follow descriptor."""
    if type(limit) is not int or limit < 0:
        raise ValueError("file size limit must be a nonnegative integer")
    parent_fd = _directory_fd(path.parent)
    try:
        if path.name in {"", ".", ".."}:
            raise ValueError(f"{label} path must name a regular file")
        try:
            file_fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent_fd)
        except OSError as exc:
            raise ValueError(f"{label} must be readable without symlink traversal") from exc
        try:
            before = os.fstat(file_fd)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError(f"{label} must be a regular file")
            if before.st_uid != os.geteuid() or stat.S_IMODE(before.st_mode) & 0o077:
                raise ValueError(f"{label} must be an owned regular file with private permissions")
            if before.st_size > limit:
                raise ValueError(f"{label} exceeds {limit} bytes")
            chunks: list[bytes] = []
            size = 0
            while size <= limit:
                chunk = os.read(file_fd, min(MAX_READ_CHUNK, limit + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            if size > limit:
                raise ValueError(f"{label} exceeds {limit} bytes")
            after = os.fstat(file_fd)
            identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            if identity_before != identity_after or size != before.st_size:
                raise ValueError(f"{label} changed while being read")
            return b"".join(chunks)
        finally:
            os.close(file_fd)
    finally:
        os.close(parent_fd)


def write_private_file_exclusive(path: Path, content: bytes, label: str = "output") -> None:
    parent_fd = _directory_fd(path.parent)
    try:
        directory = os.fstat(parent_fd)
        if (not stat.S_ISDIR(directory.st_mode) or stat.S_IMODE(directory.st_mode) & 0o077
                or directory.st_uid != os.geteuid()):
            raise ValueError(f"{label} directory must be owned by the current user and private mode-0700")
        if path.name in {"", ".", ".."}:
            raise ValueError(f"{label} path must name a new file")
        for _ in range(8):
            temporary_name = f".worldos-artifact-{secrets.token_hex(12)}.tmp"
            try:
                file_fd = os.open(
                    temporary_name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=parent_fd,
                )
                break
            except FileExistsError:
                continue
        else:
            raise FileExistsError("could not allocate a unique private temporary artifact")

        created = os.fstat(file_fd)
        created_identity = (created.st_dev, created.st_ino)
        published = False
        try:
            with os.fdopen(file_fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                # A hard link publishes the fully written inode atomically and
                # fails if the destination already exists; no partial final file
                # is visible and no existing artifact is replaced.
                os.link(
                    temporary_name,
                    path.name,
                    src_dir_fd=parent_fd,
                    dst_dir_fd=parent_fd,
                    follow_symlinks=False,
                )
            except FileExistsError as exc:
                raise ValueError(f"{label} already exists; refusing to overwrite") from exc
            published = True
            os.unlink(temporary_name, dir_fd=parent_fd)
            os.fsync(parent_fd)
        except BaseException:
            removed = False
            candidates = [(temporary_name, created_identity)]
            if published:
                candidates.append((path.name, created_identity))
            for candidate, identity in candidates:
                try:
                    current = os.stat(candidate, dir_fd=parent_fd, follow_symlinks=False)
                    if (stat.S_ISREG(current.st_mode)
                            and (current.st_dev, current.st_ino) == identity):
                        os.unlink(candidate, dir_fd=parent_fd)
                        removed = True
                except OSError:
                    # Preserve the original write/sync failure. Cleanup is best
                    # effort when the filesystem is already reporting I/O errors.
                    pass
            if removed:
                try:
                    os.fsync(parent_fd)
                except OSError:
                    pass
            raise
    finally:
        os.close(parent_fd)


def unlink_private_file(path: Path, label: str = "output") -> None:
    """Remove a named private artifact through its validated parent directory."""
    parent_fd = _directory_fd(path.parent)
    try:
        directory = os.fstat(parent_fd)
        if (not stat.S_ISDIR(directory.st_mode) or stat.S_IMODE(directory.st_mode) & 0o077
                or directory.st_uid != os.geteuid()):
            raise ValueError(f"{label} directory must be owned by the current user and private mode-0700")
        if path.name in {"", ".", ".."}:
            raise ValueError(f"{label} path must name a file")
        try:
            metadata = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f"{label} must be a regular file")
        os.unlink(path.name, dir_fd=parent_fd)
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)


def inspect_private_artifact_temps(
    directory: Path,
    minimum_age_seconds: int,
    max_entries: int = 1000,
    now: float | None = None,
) -> dict[str, object]:
    """List recognized artifact staging files without changing the directory."""
    if type(minimum_age_seconds) is not int or minimum_age_seconds < 0:
        raise ValueError("minimum artifact age must be a nonnegative integer")
    if type(max_entries) is not int or not 1 <= max_entries <= 10000:
        raise ValueError("maximum inventory entries must be an integer from 1 to 10000")
    parent_fd = _directory_fd(directory)
    try:
        metadata = os.fstat(parent_fd)
        if (not stat.S_ISDIR(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) & 0o077
                or metadata.st_uid != os.geteuid()):
            raise ValueError("artifact directory must be owned by the current user and private mode-0700")
        current_time = time.time() if now is None else now
        if not math.isfinite(current_time):
            raise ValueError("inventory reference time must be finite")
        findings: list[dict[str, object]] = []
        truncated = False
        with os.scandir(parent_fd) as entries:
            for entry in entries:
                if not PRIVATE_ARTIFACT_TEMP.fullmatch(entry.name):
                    continue
                if len(findings) == max_entries:
                    truncated = True
                    break
                try:
                    item = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    findings.append({"name": entry.name, "status": "DISAPPEARED", "size_bytes": None, "age_seconds": None})
                    continue
                age_seconds = max(0, int(current_time - item.st_mtime))
                safe = (
                    stat.S_ISREG(item.st_mode)
                    and item.st_uid == os.geteuid()
                    and not (stat.S_IMODE(item.st_mode) & 0o077)
                )
                status = (
                    "STALE_CANDIDATE" if safe and age_seconds >= minimum_age_seconds
                    else "RECENT" if safe
                    else "UNSAFE"
                )
                findings.append({
                    "name": entry.name,
                    "status": status,
                    "size_bytes": item.st_size if stat.S_ISREG(item.st_mode) else None,
                    "age_seconds": age_seconds,
                })
        findings.sort(key=lambda item: item["name"])
        return {"findings": findings, "truncated": truncated}
    finally:
        os.close(parent_fd)
