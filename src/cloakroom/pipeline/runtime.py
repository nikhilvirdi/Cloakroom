"""cloakd's runtime: recover, resume, serve, close, with the Control Room beside it.

The order is fixed by docs/DECISIONS.md. ``start`` recovers a crashed run (``DISPATCHED`` becomes
``UNCERTAIN``, nothing is resent), ``resume`` rebuilds open approvals from the ledger without
executing anything, and only then does the daemon accept hosts. ``stop`` closes in reverse.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

from cloakroom.configuration import Configuration, load_configuration
from cloakroom.configuration.paths import RuntimePaths
from cloakroom.controlroom import (
    DEFAULT_PORT,
    ControlRoomApprovals,
    ControlRoomDeps,
    ControlRoomServer,
    EventBus,
    build_control_room,
)
from cloakroom.errors import GatewayError
from cloakroom.gateway import CloakDaemon
from cloakroom.gateway.client_pool import ClientPool, ServerSpec
from cloakroom.gateway.confinement import ConfinementMode, ConfinementPolicy, NetworkAccess
from cloakroom.ledger.anchoring import FileAnchor, PeriodicAnchorer
from cloakroom.pipeline.compose import Composed, compose_pipeline
from cloakroom.pipeline.hooks import (
    LateCardContext,
    PipelineDecloaker,
    PipelinePinSource,
    PipelineRollbackNotifier,
    PipelineTaintControl,
)
from cloakroom.pipeline.orchestrator import Pipeline, PipelineConfig
from cloakroom.ports import DispatcherPort
from cloakroom.snapshots import SnapshotStore

CREDENTIALS_FILE = "server_credentials.yaml"
SECRET_FILE = "controlroom.secret"


@dataclass(frozen=True, slots=True)
class RuntimeOptions:
    config_dir: Path | None = None
    control_room_port: int | None = DEFAULT_PORT  # None leaves the Control Room off
    mode: Literal["native", "facade", "auto"] = "native"
    # Where signed ledger checkpoints are appended. Off unless a path is given.
    anchor_path: Path | None = None
    anchor_interval_seconds: float = 300.0


def load_credential_names(config_dir: Path | None) -> dict[str, tuple[str, ...]]:
    """Environment variable names (never values) each server needs from the keychain."""
    if config_dir is None:
        return {}
    path = config_dir / CREDENTIALS_FILE
    if not path.is_file():
        return {}
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    names = document.get("credentials", {}) if isinstance(document, dict) else {}
    return {str(k): tuple(str(n) for n in v) for k, v in names.items() if isinstance(v, list)}


def server_specs(
    configuration: Configuration, config_dir: Path | None
) -> tuple[dict[str, ServerSpec], dict[str, Path]]:
    """Launch specs and snapshot roots for every server in servers.yaml."""
    credentials = load_credential_names(config_dir)
    specs: dict[str, ServerSpec] = {}
    roots: dict[str, Path] = {}
    for server_id, server in configuration.servers.servers.items():
        confinement = None
        if server.confinement is not None:
            setting = server.confinement
            confinement = ConfinementPolicy(
                ConfinementMode(setting.mode),
                tuple(os.path.expanduser(p) for p in setting.workspace),
                tuple(os.path.expanduser(p) for p in setting.read_only),
                NetworkAccess(setting.network),
                tuple(os.path.expanduser(p) for p in setting.deny),
            )
        specs[server_id] = ServerSpec(
            server.command,
            tuple(server.args),
            credentials=credentials.get(server_id, ()),
            confinement=confinement,
        )
        if server.snapshot_root is not None:
            roots[server_id] = Path(server.snapshot_root).expanduser()
    return specs, roots


@dataclass
class CloakdRuntime:
    """Everything one cloakd process owns."""

    paths: RuntimePaths
    options: RuntimeOptions = field(default_factory=RuntimeOptions)
    wrap_dispatcher: Callable[[ClientPool], DispatcherPort] | None = None
    snapshot_store: SnapshotStore | None = None
    composed: Composed | None = None
    daemon: CloakDaemon | None = None
    control_room: ControlRoomServer | None = None
    approvals: ControlRoomApprovals | None = None
    anchorer: PeriodicAnchorer | None = None
    recovered: int = 0
    resumed: int = 0

    @property
    def pipeline(self) -> Pipeline:
        if self.composed is None:
            raise GatewayError() from None
        return self.composed.pipeline

    @property
    def secret_path(self) -> Path:
        return self.paths.run_dir / SECRET_FILE

    async def start(self) -> None:
        configuration = load_configuration(config_dir=self.options.config_dir)
        specs, roots = server_specs(configuration, self.options.config_dir)
        bus = EventBus()
        context = LateCardContext()
        self.approvals = ControlRoomApprovals(bus, context)
        config = PipelineConfig(
            timeouts=configuration.timeout_profile,
            host_timeouts=dict(configuration.host_timeout_profiles),
            snapshot_roots=roots,
            mode=self.options.mode,
            relations={k: tuple(v) for k, v in configuration.servers.relations.items()},
        )
        bindings = self.paths.tool_bindings
        composed = compose_pipeline(
            self.paths,
            servers=specs,
            approvals=self.approvals,
            bindings_path=bindings if bindings.is_file() else None,
            privacy_policy=configuration.privacy_policy,
            gazetteer=configuration.gazetteer,
            config=config,
            snapshot_store=self.snapshot_store,
            wrap_dispatcher=self.wrap_dispatcher,
        )
        self.composed = composed
        try:
            pipeline = composed.pipeline
            context.bind(pipeline)
            self.recovered = len(pipeline.start())  # DISPATCHED -> UNCERTAIN; nothing is resent
            self.resumed = await pipeline.resume()  # re-attach open approvals; executes nothing
            daemon = CloakDaemon(self.paths, pipeline)
            await daemon.start()  # takes the single-instance lock, then serves hosts
            self.daemon = daemon
            if self.options.control_room_port is not None:
                deps = ControlRoomDeps(
                    composed.ledger,
                    composed.snapshots,
                    composed.registry,
                    self.approvals,
                    bus,
                    taint=PipelineTaintControl(pipeline),
                    pins=PipelinePinSource(pipeline),
                    decloak=PipelineDecloaker(composed.vault),
                    notifier=PipelineRollbackNotifier(pipeline),
                )
                self.control_room = build_control_room(
                    deps, secret_path=self.secret_path, port=self.options.control_room_port
                )
                await self.control_room.start()
            if self.options.anchor_path is not None:
                self.anchorer = PeriodicAnchorer(
                    composed.ledger,
                    FileAnchor(self.options.anchor_path),
                    self.options.anchor_interval_seconds,
                )
                self.anchorer.start()  # one checkpoint now, then one every interval
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        control_room, self.control_room = self.control_room, None
        daemon, self.daemon = self.daemon, None
        composed, self.composed = self.composed, None
        anchorer, self.anchorer = self.anchorer, None
        if anchorer is not None:
            await anchorer.stop()  # a last checkpoint, while the ledger is still open
        if control_room is not None:
            await control_room.stop()
        if daemon is not None:
            await daemon.stop()
        if composed is not None:
            await composed.aclose()  # closes the pipeline's waiting tasks, the pool, the vault


async def run_cloakd(paths: RuntimePaths, options: RuntimeOptions) -> None:
    """Serve until cancelled, then close in order."""
    runtime = CloakdRuntime(paths, options)
    await runtime.start()
    try:
        print(
            f"cloakd ready; {runtime.recovered} interrupted call(s) marked uncertain, "
            f"{runtime.resumed} approval(s) resumed.",
            file=sys.stderr,
        )
        if runtime.control_room is not None:
            print(
                f"Control Room: http://127.0.0.1:{options.control_room_port}/ "
                f"(one-time secret in {runtime.secret_path})",
                file=sys.stderr,
            )
        await asyncio.Event().wait()
    finally:
        await runtime.stop()
