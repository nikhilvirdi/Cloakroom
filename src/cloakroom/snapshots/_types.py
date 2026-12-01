"""Records shared by the snapshot store, backends, and engine."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from cloakroom.errors import SnapshotError

BlobMode = Literal["absent", "aesgcm", "reflink", "none"]
_MODES = ("absent", "aesgcm", "reflink", "none")


@dataclass(frozen=True, slots=True, repr=False)
class Blob:
    """Checksum and storage mode for one captured state of a target."""

    checksum: str
    mode: BlobMode
    size: int
    fmode: int | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "checksum": self.checksum,
            "mode": self.mode,
            "size": self.size,
            "fmode": self.fmode,
        }

    @classmethod
    def from_json(cls, raw: object) -> Blob:
        if not isinstance(raw, dict):
            raise SnapshotError() from None
        checksum, mode, size, fmode = (raw.get(k) for k in ("checksum", "mode", "size", "fmode"))
        if (
            type(checksum) is not str
            or mode not in _MODES
            or type(size) is not int
            or not (fmode is None or type(fmode) is int)
        ):
            raise SnapshotError() from None
        return cls(checksum, mode, size, fmode)

    @property
    def stored(self) -> bool:
        """Whether restorable or diffable content exists for this state."""
        return self.mode in ("aesgcm", "reflink")


@dataclass(slots=True, repr=False)
class Staged:
    """Verified pre-state content held ready for restoration."""

    data: bytes | None = None
    path: Path | None = None
