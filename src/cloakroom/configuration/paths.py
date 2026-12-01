"""Local storage and transport locations for the kernel."""

from dataclasses import dataclass, field
from hashlib import sha256
from ntpath import normcase
from pathlib import Path
from sys import platform

from cloakroom.errors import ConfigProblem, ConfigurationError


def _default_root() -> Path:
    try:
        return Path.home() / ".cloak"
    except (OSError, RuntimeError, ValueError):
        pass
    raise ConfigurationError(ConfigProblem.RUNTIME_PATH) from None


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    """Resolve names under one local profile without creating any files."""

    root: Path = field(default_factory=_default_root, repr=False)

    def __post_init__(self) -> None:
        if not self.root.is_absolute():
            raise ConfigurationError(ConfigProblem.RUNTIME_PATH) from None

    @property
    def vault_db(self) -> Path:
        return self.root / "vault.db"

    @property
    def ledger_db(self) -> Path:
        return self.root / "ledger.db"

    @property
    def snapshots_dir(self) -> Path:
        return self.root / "snapshots"

    @property
    def mcp_lock(self) -> Path:
        return self.root / "mcp.lock.json"

    @property
    def tool_bindings(self) -> Path:
        return self.root / "tool_bindings.yaml"

    @property
    def run_dir(self) -> Path:
        return self.root / "run"

    @property
    def daemon_lock(self) -> Path:
        return self.run_dir / "cloakd.lock"

    @property
    def ipc_address(self) -> str:
        """Return a Unix socket path or a profile-specific Windows pipe name."""
        if platform == "win32":
            profile = sha256(normcase(str(self.root)).encode("utf-8")).hexdigest()
            return rf"\\.\pipe\cloakd-{profile}"
        return str(self.run_dir / "cloakd.sock")
