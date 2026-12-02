"""Persistent plugin files. All paths are server-generated; metadata stays beside data."""
import errno
import hashlib
import json
import os
import re
import stat
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

try:
    import fcntl
except ImportError:  # Keep the checklist available on Windows too.
    fcntl = None

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES = 500
CHUNK_BYTES = 64 * 1024
ID = re.compile(r"[a-f0-9]{32}\Z")
DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


class FileError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def safe_filename(value):
    name = str(value or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if not unicodedata.category(char).startswith("C")).strip(" .")
    # Keep response headers and filesystem-independent metadata small.
    name = name.encode("utf-8")[:180].decode("utf-8", errors="ignore").strip(" .")
    if not name:
        raise FileError("Выберите файл с названием.")
    return name


def _open_existing(path, flags, *, dir_fd=None, directory=False):
    """Reject links explicitly, including runtimes with imperfect O_NOFOLLOW support."""
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    before = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
    if not expected_type(before.st_mode):
        raise FileError("Файл недоступен.", 404)
    descriptor = os.open(path, flags | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        opened = os.fstat(descriptor)
        current = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        identity = (opened.st_dev, opened.st_ino)
        if (not expected_type(opened.st_mode) or not expected_type(current.st_mode)
                or identity != (before.st_dev, before.st_ino)
                or identity != (current.st_dev, current.st_ino)):
            raise FileError("Файл недоступен.", 404)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


class MediaStore:
    def __init__(self, root):
        self.root = Path(root)

    @contextmanager
    def _root(self):
        # The parent is the platform-owned data directory. Never resolve a media symlink.
        if fcntl is None or not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
            raise FileError("Файлы доступны после развёртывания либо локально на macOS и Linux.", 503)
        try:
            try:
                existing = self.root.lstat()
            except FileNotFoundError:
                self.root.mkdir(mode=0o700, exist_ok=True)
            else:
                if not stat.S_ISDIR(existing.st_mode):
                    raise FileError("Хранилище файлов временно недоступно.", 503)
            descriptor = _open_existing(self.root, DIRECTORY_FLAGS, directory=True)
            try:
                yield descriptor
            finally:
                os.close(descriptor)
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT):
                raise FileError("Место приложения закончилось. Удалите ненужные файлы.", 507) from error
            raise FileError("Хранилище файлов временно недоступно.", 503) from error

    @contextmanager
    def _lock(self, root):
        try:
            descriptor = os.open(".lock", os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=root)
        except FileExistsError:
            descriptor = _open_existing(".lock", os.O_RDWR, dir_fd=root)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise FileError("Хранилище файлов временно недоступно.", 503)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)

    @contextmanager
    def _entry(self, root, identifier):
        if not ID.fullmatch(identifier):
            raise FileError("Файл не найден.", 404)
        try:
            descriptor = _open_existing(identifier, DIRECTORY_FLAGS, dir_fd=root, directory=True)
        except OSError as error:
            if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                raise FileError("Файл не найден.", 404) from error
            raise
        try:
            yield descriptor
        finally:
            os.close(descriptor)

    @staticmethod
    def _read(entry, filename):
        descriptor = _open_existing(filename, os.O_RDONLY | os.O_NONBLOCK, dir_fd=entry)
        return os.fdopen(descriptor, "rb")

    def _metadata(self, entry, identifier):
        try:
            with self._read(entry, "metadata.json") as source:
                raw = source.read(4097)
            metadata = json.loads(raw) if len(raw) <= 4096 else None
            if (not isinstance(metadata, dict) or metadata.get("id") != identifier
                    or not isinstance(metadata.get("name"), str)
                    or metadata["name"] != safe_filename(metadata["name"])
                    or type(metadata.get("size")) is not int or not 0 <= metadata["size"] <= MAX_FILE_BYTES
                    or type(metadata.get("author_id")) is not int
                    or not isinstance(metadata.get("author_name"), str)
                    or not isinstance(metadata.get("created_at"), str)
                    or not isinstance(metadata.get("sha256"), str)):
                raise ValueError("Invalid file metadata")
            return {key: metadata[key] for key in (
                "id", "name", "size", "author_id", "author_name", "created_at", "sha256")}
        except (OSError, ValueError, TypeError, FileError) as error:
            raise FileError("Файл недоступен.", 404) from error

    def list(self):
        items = []
        with self._root() as root, self._lock(root):
            for identifier in os.listdir(root):
                if ID.fullmatch(identifier):
                    with self._entry(root, identifier) as entry:
                        metadata = self._metadata(entry, identifier)
                        with self._read(entry, "content") as source:
                            if os.fstat(source.fileno()).st_size != metadata["size"]:
                                raise FileError("Файл недоступен.", 404)
                        items.append(metadata)
        return sorted(items, key=lambda item: item["created_at"], reverse=True)

    def save(self, source, filename, user):
        """Save a binary stream, including BytesIO for a generated export, for this viewer."""
        name = safe_filename(filename)
        identifier = uuid4().hex
        temporary = ".upload-" + identifier
        with self._root() as root, self._lock(root):
            if sum(bool(ID.fullmatch(name)) for name in os.listdir(root)) >= MAX_FILES:
                raise FileError("Слишком много файлов. Удалите ненужные перед загрузкой.", 409)
            os.mkdir(temporary, mode=0o700, dir_fd=root)
            entry = _open_existing(temporary, DIRECTORY_FLAGS, dir_fd=root, directory=True)
            published = False
            try:
                descriptor = os.open("content", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                     0o600, dir_fd=entry)
                size, checksum = 0, hashlib.sha256()
                with os.fdopen(descriptor, "wb") as target:
                    while chunk := source.read(CHUNK_BYTES):
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            raise FileError("Файл должен быть не больше 10 МиБ.", 413)
                        target.write(chunk)
                        checksum.update(chunk)
                    target.flush()
                    os.fsync(target.fileno())
                metadata = {"id": identifier, "name": name, "size": size,
                            "author_id": user["id"],
                            "author_name": str(user.get("display_name") or user.get("name") or "Участник")[:200],
                            "created_at": datetime.now(timezone.utc).isoformat(), "sha256": checksum.hexdigest()}
                descriptor = os.open("metadata.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                     0o600, dir_fd=entry)
                with os.fdopen(descriptor, "w", encoding="utf-8") as target:
                    json.dump(metadata, target, ensure_ascii=False)
                    target.flush()
                    os.fsync(target.fileno())
                os.rename(temporary, identifier, src_dir_fd=root, dst_dir_fd=root)
                published = True
                return metadata
            finally:
                try:
                    if not published:
                        for name in ("content", "metadata.json"):
                            try:
                                os.unlink(name, dir_fd=entry)
                            except FileNotFoundError:
                                pass
                        os.rmdir(temporary, dir_fd=root)
                finally:
                    os.close(entry)

    def open(self, identifier):
        """Return metadata and a safe binary handle; callers must close the handle."""
        with self._root() as root, self._lock(root), self._entry(root, identifier) as entry:
            metadata = self._metadata(entry, identifier)
            source = self._read(entry, "content")
            if os.fstat(source.fileno()).st_size != metadata["size"]:
                source.close()
                raise FileError("Файл недоступен.", 404)
            return metadata, source

    def delete(self, identifier, user):
        with self._root() as root, self._lock(root), self._entry(root, identifier) as entry:
            metadata = self._metadata(entry, identifier)
            if metadata["author_id"] != user["id"]:
                raise FileError("Удалить файл может его автор.", 403)
            # Hide the whole record atomically before removing its two fixed files.
            if set(os.listdir(entry)) != {"content", "metadata.json"}:
                raise FileError("Файл временно недоступен для удаления.", 409)
            temporary = ".delete-" + uuid4().hex
            os.rename(identifier, temporary, src_dir_fd=root, dst_dir_fd=root)
            os.unlink("content", dir_fd=entry)
            os.unlink("metadata.json", dir_fd=entry)
            os.rmdir(temporary, dir_fd=root)
