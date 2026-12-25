"""Local read-only access to a one-deployment library vault."""

import os
import stat
from contextlib import contextmanager
from pathlib import Path

from hydrolitagent.common import Problem
from hydrolitagent.storage.drive import MIB, checked
from hydrolitagent.topics.config import is_redirected


class Local:
    """Supply a pinned local vault to read-only query operations."""

    def __init__(self, root):
        self.root = Path(root)
        self.remaining = 64 * MIB
        try:
            self.identity = self.root.stat()
        except (OSError, RuntimeError):
            raise Problem("VAULT_UNAVAILABLE") from None

    def _same_root(self, identity):
        if not os.path.samestat(self.identity, identity):
            raise Problem("VAULT_MISMATCH")

    @contextmanager
    def _directory(self, folder):
        # Pin each component, including while enumerating attachment names.
        # Check identity again for each open in case of an intervening remount.
        if os.open not in os.supports_dir_fd:
            self._same_root(self.root.stat())
            if folder.resolve(strict=True) != folder:
                raise Problem("UNSAFE_PATH")
            yield None
            return
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory = os.open(self.root, flags)
        try:
            self._same_root(os.fstat(directory))
            for part in folder.relative_to(self.root).parts:
                child = os.open(part, flags, dir_fd=directory)
                os.close(directory)
                directory = child
            yield directory
        finally:
            os.close(directory)

    def _read(self, path, limit):
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        with self._directory(path.parent) as directory:
            if directory is None:
                try:
                    if path.resolve() != path or is_redirected(path):
                        raise Problem("UNSAFE_PATH")
                    fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
                except FileNotFoundError:
                    raise Problem("VAULT_UNAVAILABLE") from None
            else:
                fd = os.open(path.name, flags, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not self._valid_file(path, os.fstat(fd), fd):
                raise Problem("UNSAFE_PATH")
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise Problem("METADATA_LIMIT")
        return data

    def _valid_file(self, path, info, fd):
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1

    def marker(self):
        if not self.root.is_absolute() or self.root.resolve() != self.root:
            raise Problem("UNSAFE_PATH")
        try:
            data = self._read(self.root / ".obsidian/mylibrary.id", 512)
            text = data.decode("utf-8").strip()
        except FileNotFoundError:
            raise Problem("VAULT_UNAVAILABLE") from None
        except UnicodeDecodeError:
            raise Problem("UNSAFE_PATH") from None
        if not text:
            raise Problem("UNSAFE_PATH")
        return text

    def _entries(self, folder):
        # glob() and is_file() can silently swallow I/O errors. Only an absent
        # optional directory may look empty. Never follow a material symlink.
        opened = False
        try:
            with self._directory(folder) as directory:
                opened = True
                with os.scandir(folder if directory is None else directory) as entries:
                    for entry in entries:
                        if entry.name.startswith("."):
                            continue
                        path = folder / entry.name
                        mode = entry.stat(follow_symlinks=False).st_mode
                        if directory is None and is_redirected(path):
                            raise Problem("UNSAFE_PATH")
                        yield path, mode
        except FileNotFoundError:
            if opened:
                raise Problem("INCOMPLETE_SNAPSHOT") from None

    def list_files(self, patterns, *, names_only=False):
        found = {}

        def add(path, mode):
            if len(found) >= 10000:
                raise Problem("METADATA_LIMIT")
            if not stat.S_ISREG(mode):
                raise Problem("UNSAFE_PATH")
            found[checked(path.relative_to(self.root).as_posix())] = None

        # Only patterns constructed by the storage/query caller are accepted.
        # Enumerate material trees recursively, but list metadata by exact name.
        for pattern in patterns:
            rel = checked(pattern.removeprefix("/"))
            parent, name = rel.rsplit("/", 1)
            if names_only and name == "**":
                pending = [self.root / parent]
                while pending:
                    for path, mode in self._entries(pending.pop()):
                        if stat.S_ISDIR(mode):
                            pending.append(path)
                        elif stat.S_ISREG(mode):
                            add(path, mode)
                continue
            if name == "*.md" and parent in ("sources/videos", "sources/web"):
                for path, mode in self._entries(self.root / parent):
                    if path.suffix == ".md":
                        add(path, mode)
                continue
            if name not in (
                "_registry.toml",
                "mapping.toml",
                "index.md",
                "refs.toml",
            ):
                raise Problem("UNSAFE_PATH")
            if parent == "topics/*":
                folders = []
                for path, mode in self._entries(self.root / "topics"):
                    if path.name.startswith("_"):
                        continue
                    if stat.S_ISLNK(mode):
                        raise Problem("UNSAFE_PATH")
                    if stat.S_ISDIR(mode):
                        folders.append(path)
            else:
                folders = [self.root / parent]
            for folder in folders:
                for path, mode in self._entries(folder):
                    if path.name == name:
                        add(path, mode)
        return found

    def timed_files(self, parent):
        """Return modification times for direct Markdown children of ``parent``.

        Args:
            parent: A vault-relative folder such as ``sources/videos``.

        Returns:
            A mapping of vault-relative POSIX paths to ``st_mtime_ns``
            values.  A missing folder maps to an empty dict; symlinks and
            non-regular Markdown entries are rejected like ``list_files``
            so callers never follow a redirected path.  Hard-link counts
            are enforced when a body is later read through a pinned file
            descriptor (directory entries do not carry a usable count on
            every platform).

        Raises:
            Problem: For unsafe parents, non-regular entries or an
                unbounded folder.
        """

        rel_parent = checked(parent)
        folder = self.root / rel_parent
        found = {}
        opened = False
        try:
            with self._directory(folder) as directory:
                opened = True
                with os.scandir(folder if directory is None else directory) as items:
                    for entry in items:
                        if entry.name.startswith(".") or not entry.name.endswith(".md"):
                            continue
                        if len(found) >= 10000:
                            raise Problem("METADATA_LIMIT")
                        path = folder / entry.name
                        info = entry.stat(follow_symlinks=False)
                        if directory is None and is_redirected(path):
                            raise Problem("UNSAFE_PATH")
                        if not stat.S_ISREG(info.st_mode):
                            raise Problem("UNSAFE_PATH")
                        found[checked(path.relative_to(self.root).as_posix())] = (
                            info.st_mtime_ns
                        )
        except FileNotFoundError:
            if opened:
                raise Problem("INCOMPLETE_SNAPSHOT") from None
            return {}
        return found

    def retrieve(self, root, files, wanted):
        for name in sorted(wanted.intersection(files)):
            data = self._read(
                self.root / checked(name),
                min(self.remaining, 8 * MIB),
            )
            self.remaining -= len(data)
            target = root / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(data)
