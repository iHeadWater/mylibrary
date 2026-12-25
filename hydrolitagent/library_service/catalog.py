"""Expose the existing PC/phone topic projection for one deployment-owned vault."""

import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from hydrolitagent.daoyuan import query
from hydrolitagent.daoyuan.drive import MIB, Drive, checked
from hydrolitagent.topics.config import TopicsError, is_redirected
from scripts.hermes_video_preflight import Problem, clean

OPERATIONS = {"list", "show", "route", "search"}


class Local:
    """Supply metadata to query.checkout. Never run materialization on the source."""

    def __init__(self, root):
        self.root = Path(root)
        self.remaining = 64 * MIB
        self.identity = self.root.stat()

    def _same_root(self, identity):
        if not os.path.samestat(self.identity, identity):
            raise Problem("VAULT_MISMATCH")

    @contextmanager
    def _directory(self, folder):
        # Pin each component, including while enumerating attachment names.
        # Check identity again for each open in case of an intervening remount.
        if os.open not in os.supports_dir_fd:  # Windows test checkouts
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
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
        with self._directory(path.parent) as directory:
            if directory is None:
                if path.resolve() != path or is_redirected(path):
                    raise Problem("UNSAFE_PATH")
                fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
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
        return self._read(self.root / ".obsidian/mylibrary.id", 512).decode().strip()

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

        for pattern in patterns:  # Only patterns constructed by query.checkout.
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
            if name not in ("_registry.toml", "mapping.toml", "index.md", "refs.toml"):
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

    def retrieve(self, root, files, wanted):
        for name in sorted(wanted.intersection(files)):
            data = self._read(self.root / checked(name), min(self.remaining, 8 * MIB))
            self.remaining -= len(data)
            target = root / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(data)


@dataclass(frozen=True)
class Library:
    source: Path | str
    vault: str
    marker: str

    def __post_init__(self):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", self.vault) or not clean(
            self.marker, 256
        ):
            raise Problem("INVALID_BINDING")

    @classmethod
    def local(cls, root, vault, marker):
        return cls(Path(root), vault, marker)

    @classmethod
    def drive(cls, remote, vault, marker):
        Drive(remote)  # validate the fixed name and relative My Drive path
        return cls(remote, vault, marker)

    def _reader(self):
        return Local(self.source) if isinstance(self.source, Path) else Drive(self.source)

    def read(self, vault, op, args):
        if self.vault != vault:
            raise Problem("VAULT_MISMATCH")
        if (
            not isinstance(op, str)
            or op not in OPERATIONS
            or not isinstance(args, dict)
        ):
            raise Problem("INVALID_REQUEST")
        try:
            reader = self._reader()
            if reader.marker() != self.marker:
                raise Problem("VAULT_MISMATCH")
            data = query.run(reader, op, args)
            if reader.marker() != self.marker:
                raise Problem("VAULT_MISMATCH")
        except TopicsError as exc:
            raise Problem(exc.code) from None
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            raise Problem("VAULT_UNAVAILABLE") from exc
        encoded = json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
        if len(encoded) > MIB:
            raise Problem("RESULT_TOO_LARGE")
        # Fingerprint the returned page, never claim a multi-file transactional snapshot.
        return dict(
            ok=True,
            api_version=1,
            vault=vault,
            result_sha256=hashlib.sha256(encoded).hexdigest(),
            **data,
        )
