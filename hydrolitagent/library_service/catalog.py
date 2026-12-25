"""Read-only projections for one deployment-owned vault."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from hydrolitagent.archive import query
from hydrolitagent.common import Problem, clean
from hydrolitagent.storage.drive import MIB, Drive
from hydrolitagent.storage.local import Local
from hydrolitagent.topics.config import TopicsError

from .context import is_vault_alias

OPERATIONS = {"list", "show", "route", "search"}
CONTENT_TOOLS = {"read_web_note", "read_video_note", "list_recent_videos"}


@dataclass(frozen=True)
class Library:
    source: Path | str
    vault: str
    marker: str

    def __post_init__(self):
        if not is_vault_alias(self.vault) or not clean(self.marker, 256):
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
            or op not in OPERATIONS | CONTENT_TOOLS
            or not isinstance(args, dict)
        ):
            raise Problem("INVALID_REQUEST")
        try:
            reader = self._reader()
            if reader.marker() != self.marker:
                raise Problem("VAULT_MISMATCH")
            if op in CONTENT_TOOLS:
                from hydrolitagent.archive import content

                data = content.read(reader, op, args)
            else:
                data = query.run(reader, op, args)
            if reader.marker() != self.marker:
                raise Problem("VAULT_MISMATCH")
        except TopicsError as exc:
            raise Problem(exc.code) from None
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            raise Problem("VAULT_UNAVAILABLE") from None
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
