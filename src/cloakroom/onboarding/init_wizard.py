"""``cloak init``: move a host's MCP servers behind one Cloakroom gateway entry.

The wizard backs up every file it will change, then:

1. replaces the host's downstream entries with a single ``cloakroom`` entry that runs
   ``cloak serve --stdio`` (entries it cannot represent safely stay in the host untouched);
2. records the moved servers in Cloakroom's ``servers.yaml``;
3. moves every ``env`` value into the OS keychain, leaving only the variable *names* in a
   sidecar file, so no secret remains on disk after a run;
4. applies the curated bindings and asks the operator to classify any other tool, defaulting
   to "leave unbound" (the registry then treats it as R4, open world, approval required);
5. shows each tool's full description and schema and pins it only after an explicit yes.
   There is no accept-all option and no silent trust on first use.

Running it again is a no-op unless something new appears. Files are written atomically and the
host config is rewritten last, so a failure at any step leaves the host config as it was.
"""

from __future__ import annotations

import json
import os
import re
import secrets as _secrets
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

import yaml

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import CloakroomError

GATEWAY_NAME = "cloakroom"
SERVER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
KEYCHAIN_SERVICE_PREFIX = "cloakroom.server."  # matches the gateway's credential lookup
APPROVER = "local_user"

_SUPPORTED_ENTRY_KEYS = frozenset({"command", "args", "env"})
_SINKS_BY_CLASS = {
    "R0": ("LOCAL_CLOSED", "LOCAL_DEVICE", "OPEN_WORLD"),
    "R2": ("LOCAL_CLOSED", "LOCAL_DEVICE"),
    "R4": ("OPEN_WORLD", "EXTERNAL_RECIPIENT", "LOCAL_DEVICE"),
}


class OnboardingError(CloakroomError):
    """Initialization could not complete. ``reason`` is operator-facing and holds no secret."""

    message = "Initialization failed."

    def __init__(self, reason: str = "") -> None:
        super().__init__()
        self.reason = reason or self.message


class HostKind(StrEnum):
    CLAUDE_DESKTOP = "claude-desktop"
    CURSOR = "cursor"
    CLAUDE_CODE = "claude-code"


def default_host_config_path(
    kind: HostKind,
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
    cwd: Path | None = None,
) -> Path:
    """Where each supported host keeps its MCP server list.

    Claude Code's project file is ``.mcp.json`` in the project directory. Its user-level list lives
    in ``~/.claude.json``, which also holds unrelated state, so it is never the default; pass it with
    ``--host-config`` if you want it.
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else home
    if kind is HostKind.CLAUDE_CODE:
        return (Path.cwd() if cwd is None else cwd) / ".mcp.json"
    if kind is HostKind.CURSOR:
        return home / ".cursor" / "mcp.json"
    if platform == "win32":
        base = Path(environ.get("APPDATA") or home / "AppData" / "Roaming")
        return base / "Claude" / "claude_desktop_config.json"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return home / ".config" / "Claude" / "claude_desktop_config.json"


# -- collaborators supplied by the caller ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ServerDefinition:
    """One downstream server. ``env`` exists only in memory and is never written to a file."""

    server_id: str
    command: str
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict, repr=False)
    credentials: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PinHashes:
    structural_hash: str
    description_hash: str
    # The normalised description that was hashed. Stored in the pin so a later change is judged
    # on the words it adds, not on the whole text.
    description: str | None = None


class ToolLister(Protocol):
    async def list_tools(self, server: ServerDefinition) -> list[dict[str, Any]]:
        """Start the server, read its tools, and stop it. Raise on any failure."""
        ...


class PinHasher(Protocol):
    def hash_tool(
        self, server_id: str, tool: Mapping[str, Any], binding: Mapping[str, Any]
    ) -> PinHashes:
        """Hash a tool exactly as the registry will verify it, given its final binding."""
        ...


class SecretStore(Protocol):
    def store(self, server_id: str, name: str, value: str) -> None: ...


class WizardIO(Protocol):
    def show(self, text: str) -> None: ...

    def confirm(self, question: str) -> bool: ...

    def choose(self, question: str, options: Sequence[str], default: str) -> str: ...

    def ask(self, question: str, default: str = "") -> str: ...


class ConsoleIO:
    """Plain terminal prompts. Empty input takes the default; confirmations default to no."""

    def show(self, text: str) -> None:
        print(text)

    def confirm(self, question: str) -> bool:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")

    def choose(self, question: str, options: Sequence[str], default: str) -> str:
        answer = input(f"{question} ({'/'.join(options)}) [{default}] ").strip()
        return answer if answer in options else default

    def ask(self, question: str, default: str = "") -> str:
        return input(f"{question} [{default}] ").strip() or default


class KeychainSecretStore:
    """Store a server's environment values where the gateway looks them up at spawn time."""

    def store(self, server_id: str, name: str, value: str) -> None:
        try:
            if any(key.upper().startswith("KEYRING_PROPERTY_") for key in os.environ):
                raise OnboardingError("The keychain backend is overridden by the environment.")
            match sys.platform:
                case "win32":
                    module, cls = "keyring.backends.Windows", "WinVaultKeyring"
                case "darwin":
                    module, cls = "keyring.backends.macOS", "Keyring"
                case "linux":
                    module, cls = "keyring.backends.SecretService", "Keyring"
                case _:
                    raise OnboardingError("No supported keychain on this platform.")
            backend = getattr(import_module(module), cls)()
            backend.set_password(KEYCHAIN_SERVICE_PREFIX + server_id, name, value)
        except OnboardingError:
            raise
        except Exception:
            raise OnboardingError("The keychain refused to store a server secret.") from None


# -- results ---------------------------------------------------------------------------------------


@dataclass(slots=True)
class InitReport:
    changed: bool = False
    dry_run: bool = False
    backups: list[Path] = field(default_factory=list)
    migrated: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    bindings_added: list[str] = field(default_factory=list)
    pinned: list[str] = field(default_factory=list)
    unpinned: list[str] = field(default_factory=list)
    drifted: list[str] = field(default_factory=list)
    unreachable: dict[str, str] = field(default_factory=dict)
    credentials_stored: dict[str, list[str]] = field(default_factory=dict)


# -- file helpers ------------------------------------------------------------------------------------


def _atomic_write(path: Path, content: str | bytes, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.tmp-{_secrets.token_hex(6)}")
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(temp, flags, 0o600 if private else 0o644)
        with os.fdopen(fd, "wb") as handle:
            handle.write(content.encode("utf-8") if isinstance(content, str) else content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except OSError:
        raise OnboardingError(f"Could not write {path.name}.") from None
    finally:
        if temp.exists():
            temp.unlink()


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        raise OnboardingError(f"Could not read {path.name}.") from None


def _load_yaml(path: Path) -> dict[str, Any]:
    text = _read_text(path)
    if text is None:
        return {}
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError:
        raise OnboardingError(f"{path.name} is not valid YAML.") from None
    if document is None:
        return {}
    if type(document) is not dict:
        raise OnboardingError(f"{path.name} must contain a mapping.")
    return document


def _dump_yaml(document: Mapping[str, Any]) -> str:
    return yaml.safe_dump(dict(document), sort_keys=False, default_flow_style=False)


def _dump_json(document: Mapping[str, Any]) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:64]


# -- the wizard ---------------------------------------------------------------------------------------


class InitWizard:
    """Run the setup steps in order; nothing in the host config changes until the last one."""

    def __init__(
        self,
        io: WizardIO,
        tools: ToolLister,
        hasher: PinHasher,
        secrets: SecretStore | None = None,
        *,
        curated_bindings: Path | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._io = io
        self._tools = tools
        self._hasher = hasher
        self._secrets = secrets
        self._curated = curated_bindings
        self._clock = clock

    # -- host configuration -----------------------------------------------------------------------

    @staticmethod
    def _gateway_entry(host: HostKind) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "command": "cloak",
            "args": ["serve", "--stdio", "--host", host.value],
        }
        if host is HostKind.CLAUDE_CODE:
            entry = {"type": "stdio", **entry}  # Claude Code writes the transport explicitly
        return entry

    def _read_host(self, path: Path) -> dict[str, Any]:
        text = _read_text(path)
        if text is None:
            raise OnboardingError("The host configuration file does not exist.")
        try:
            document = json.loads(text)
        except ValueError:
            raise OnboardingError("The host configuration is not valid JSON.") from None
        servers = document.get("mcpServers") if type(document) is dict else None
        if type(servers) is not dict:
            raise OnboardingError("The host configuration has no mcpServers mapping.")
        return cast(dict[str, Any], document)

    def _plan(
        self, servers: Mapping[str, Any], known: Mapping[str, Any], report: InitReport
    ) -> dict[str, ServerDefinition]:
        """Decide which host entries move. Anything unclear stays in the host config."""
        moving: dict[str, ServerDefinition] = {}
        for name, entry in servers.items():
            if name == GATEWAY_NAME:
                continue
            reason = self._unsupported(entry)
            server_id = _slug(name)
            if reason is None and not SERVER_ID.fullmatch(server_id):
                reason = "the name has no usable identifier"
            if reason is None and server_id in moving:
                reason = "its identifier collides with another entry"
            if reason is None:
                command, args = entry["command"], tuple(entry.get("args", ()))
                env = dict(entry.get("env", {}))
                old = known.get(server_id)
                if old is not None and (old.get("command"), tuple(old.get("args", ()))) != (
                    command,
                    args,
                ):
                    reason = "a different server already uses this identifier in servers.yaml"
                elif env and self._secrets is None:
                    reason = "it has environment variables and no secret store is available"
                elif old is None or env:
                    moving[server_id] = ServerDefinition(server_id, command, args, env, tuple(env))
                else:
                    moving[server_id] = ServerDefinition(server_id, command, args)
            if reason is not None:
                report.skipped[name] = reason
        return moving

    @staticmethod
    def _unsupported(entry: object) -> str | None:
        if type(entry) is not dict:
            return "it is not a command entry"
        extra = set(entry) - _SUPPORTED_ENTRY_KEYS
        if entry.get("type") == "stdio":
            extra.discard("type")  # the default transport, written out; http and sse stay put
        if extra:
            return "it uses settings Cloakroom does not manage: " + ", ".join(sorted(extra))
        command, args, env = entry.get("command"), entry.get("args", []), entry.get("env", {})
        if type(command) is not str or not command.strip():
            return "it has no command"
        if type(args) is not list or any(type(a) is not str for a in args):
            return "its args are not a list of strings"
        if type(env) is not dict or any(
            type(k) is not str or type(v) is not str or not k for k, v in env.items()
        ):
            return "its environment is not a mapping of strings"
        return None

    # -- bindings and pins ------------------------------------------------------------------------

    def _curated_for(self, server_id: str, name: str) -> dict[str, Any] | None:
        if self._curated is None:
            return None
        tools = _load_yaml(self._curated).get("servers", {}).get(server_id, {}).get("tools", {})
        found = tools.get(name)
        return dict(found) if type(found) is dict else None

    def _classify(self, server_id: str, tool: Mapping[str, Any]) -> dict[str, Any] | None:
        """Ask how an unbound tool behaves. Anything but a clean answer leaves it unbound."""
        io, name = self._io, tool["name"]
        schema = tool.get("inputSchema") if type(tool.get("inputSchema")) is dict else {}
        properties = set(cast(dict[str, Any], schema).get("properties", {}))
        required = set(cast(dict[str, Any], schema).get("required", []))
        io.show(
            f"Unbound tool {server_id}.{name}\n{tool.get('description', '')}\n"
            + json.dumps(schema, indent=2, sort_keys=True)
        )
        r_class = io.choose(
            "How does it behave? R0 read-only, R2 local reversible write, R4 irreversible or "
            "external, skip leaves it unbound (approval required)",
            ("R0", "R2", "R4", "skip"),
            "skip",
        )
        if r_class == "skip":
            return None
        sinks = _SINKS_BY_CLASS[r_class]
        sink = io.choose("Where does its effect or data go?", sinks, sinks[0])
        record: dict[str, Any] = {"r_class": r_class, "sink_class": sink}
        if r_class == "R2":
            kind = io.choose("What does it change?", ("fs", "sqlite"), "fs")
            selector = io.ask("Which required argument names the target? (e.g. $.filename)")
            field_name = selector.removeprefix("$.")
            if not selector.startswith("$.") or field_name not in required:
                io.show("The target must be a required argument; leaving the tool unbound.")
                return None
            record.update(
                snapshot_kind=kind, snapshot_target=selector, quiescence_model="between_calls"
            )
        if sink == "EXTERNAL_RECIPIENT":
            fields = [
                f.strip()
                for f in io.ask("Which arguments name the recipient? (comma list)").split(",")
                if f.strip()
            ]
            if not fields or any(f not in properties for f in fields):
                io.show("Recipient arguments must exist in the schema; leaving the tool unbound.")
                return None
            record["egress_fields"] = fields
        return record

    def _show_pin(
        self, server_id: str, tool: Mapping[str, Any], binding: Mapping[str, Any]
    ) -> None:
        self._io.show(
            f"Pin request: {server_id}.{tool['name']}\n"
            f"Description:\n{tool.get('description', '(none)')}\n"
            f"Input schema:\n{json.dumps(tool.get('inputSchema', {}), indent=2, sort_keys=True)}\n"
            f"Binding: {json.dumps(binding, sort_keys=True) if binding else '(unbound: R4, approval required)'}"
        )

    # -- the run ----------------------------------------------------------------------------------

    async def run(
        self,
        host_config: Path,
        *,
        host: HostKind,
        config_dir: Path,
        runtime: RuntimePaths,
        dry_run: bool = False,
    ) -> InitReport:
        report = InitReport(dry_run=dry_run)
        document = self._read_host(host_config)
        servers_path = config_dir / "servers.yaml"
        sidecar_path = config_dir / "server_credentials.yaml"
        bindings_path, lock_path = runtime.tool_bindings, runtime.mcp_lock

        servers_doc = _load_yaml(servers_path)
        known: dict[str, Any] = dict(servers_doc.get("servers") or {})
        credentials_doc = _load_yaml(sidecar_path)
        credential_names: dict[str, list[str]] = {
            k: list(v) for k, v in (credentials_doc.get("credentials") or {}).items()
        }
        moving = self._plan(document["mcpServers"], known, report)
        report.migrated = sorted(moving)

        # Every server we know about is checked, so re-running finishes unfinished work.
        definitions: dict[str, ServerDefinition] = {
            sid: ServerDefinition(
                sid,
                e["command"],
                tuple(e.get("args", ())),
                credentials=tuple(credential_names.get(sid, ())),
            )
            for sid, e in known.items()
            if type(e) is dict and "command" in e
        }
        definitions.update(moving)

        bindings_doc = _load_yaml(bindings_path)
        bound: dict[str, dict[str, Any]] = {
            sid: dict(body.get("tools", {}))
            for sid, body in (bindings_doc.get("servers") or {}).items()
        }
        lock_doc = _load_yaml(lock_path) if lock_path.exists() else {}
        pins: dict[str, dict[str, Any]] = {
            sid: dict(tools) for sid, tools in (lock_doc.get("pins") or {}).items()
        }
        backfilled: list[str] = []  # unchanged pins that gained their description text

        if moving:
            self._io.show("Moving to Cloakroom: " + ", ".join(sorted(moving)))
        for name, why in report.skipped.items():
            self._io.show(f"Leaving '{name}' in the host configuration: {why}.")

        for server_id, definition in sorted(definitions.items()):
            try:
                listed = await self._tools.list_tools(definition)
            except Exception as error:
                report.unreachable[server_id] = type(error).__name__
                continue
            for tool in listed:
                name = tool["name"]
                tool_key = f"{server_id}.{name}"
                binding = bound.get(server_id, {}).get(name)
                if binding is None:
                    binding = self._curated_for(server_id, name)
                    if binding is None and name not in pins.get(server_id, {}):
                        binding = self._classify(server_id, tool)
                    if binding is not None:
                        bound.setdefault(server_id, {})[name] = binding
                        report.bindings_added.append(tool_key)
                final = binding or {}
                existing = pins.get(server_id, {}).get(name)
                if existing is not None:
                    hashes = self._hasher.hash_tool(server_id, tool, final)
                    if (
                        existing.get("structural_hash") != hashes.structural_hash
                        or existing.get("description_hash") != hashes.description_hash
                    ):
                        report.drifted.append(tool_key)  # never re-pinned silently
                    elif existing.get("description") is None and hashes.description is not None:
                        # Identical hashes prove identical text, so recording it changes nothing
                        # about what is trusted; it lets later drift be judged on added words.
                        existing["description"] = hashes.description
                        backfilled.append(tool_key)
                    continue
                self._show_pin(server_id, tool, final)
                if not self._io.confirm(f"Trust and pin {tool_key} exactly as shown?"):
                    report.unpinned.append(tool_key)
                    continue
                hashes = self._hasher.hash_tool(server_id, tool, final)
                pins.setdefault(server_id, {})[name] = {
                    "structural_hash": hashes.structural_hash,
                    "description_hash": hashes.description_hash,
                    "pin_version": 1,
                    "approved_by": APPROVER,
                    **({} if hashes.description is None else {"description": hashes.description}),
                }
                report.pinned.append(tool_key)

        # Build every new file's content first; write nothing until all of it is ready.
        new_servers = dict(known)
        for server_id, definition in moving.items():
            new_servers[server_id] = {"command": definition.command, "args": list(definition.args)}
        servers_out = {**servers_doc, "servers": new_servers} if new_servers else servers_doc
        for server_id, definition in moving.items():
            if definition.env:
                credential_names[server_id] = sorted(definition.env)
        credentials_out = {"credentials": credential_names} if credential_names else {}
        # Every known server gets an entry, even with no tools yet: the registry refuses a
        # server it has never heard of, while a listed server's unbound tools fail closed.
        for server_id in definitions:
            bound.setdefault(server_id, {})
        bindings_out = {"servers": {sid: {"tools": tools} for sid, tools in sorted(bound.items())}}
        bindings_before = {
            "servers": {
                sid: {"tools": dict(body.get("tools", {}))}
                for sid, body in sorted((bindings_doc.get("servers") or {}).items())
            }
        }
        lock_out = {"pins": {sid: tools for sid, tools in sorted(pins.items()) if tools}}

        remaining = {n: e for n, e in document["mcpServers"].items() if n in report.skipped}
        host_out = {
            **document,
            "mcpServers": {**remaining, GATEWAY_NAME: self._gateway_entry(host)},
        }

        plan: list[tuple[Path, str | None, str, bool]] = []
        if moving:
            plan.append((servers_path, _read_text(servers_path), _dump_yaml(servers_out), False))
        if credentials_out and any(d.env for d in moving.values()):
            plan.append(
                (sidecar_path, _read_text(sidecar_path), _dump_yaml(credentials_out), False)
            )
        if bindings_out != bindings_before:
            plan.append((bindings_path, _read_text(bindings_path), _dump_yaml(bindings_out), False))
        if report.pinned or backfilled:
            plan.append((lock_path, _read_text(lock_path), _dump_json(lock_out), False))
        host_text = _dump_json(host_out)
        host_before = _read_text(host_config)
        gateway_current = document["mcpServers"].get(GATEWAY_NAME) == self._gateway_entry(host)
        if moving or not gateway_current:
            plan.append((host_config, host_before, host_text, True))

        report.changed = bool(plan)
        if dry_run or not plan:
            return report

        stamp = self._clock().strftime("%Y%m%dT%H%M%SZ")
        for path, before, _after, _private in plan:
            if before is not None:
                report.backups.append(self._backup(path, stamp))
        for definition in moving.values():
            for name, value in sorted(definition.env.items()):
                assert self._secrets is not None
                self._secrets.store(definition.server_id, name, value)
            if definition.env:
                report.credentials_stored[definition.server_id] = sorted(definition.env)
        for path, _before, after, private in plan:  # the host config is last in `plan`
            _atomic_write(path, after, private=private)
        return report

    @staticmethod
    def _backup(path: Path, stamp: str) -> Path:
        """Copy the exact bytes aside, owner-only, never over an earlier backup."""
        try:
            original = path.read_bytes()
        except OSError:
            raise OnboardingError(f"Could not read {path.name} for backup.") from None
        target = path.with_name(f"{path.name}.cloakroom-backup-{stamp}")
        counter = 0
        while target.exists():
            counter += 1
            target = path.with_name(f"{path.name}.cloakroom-backup-{stamp}-{counter}")
        _atomic_write(target, original, private=True)
        return target
