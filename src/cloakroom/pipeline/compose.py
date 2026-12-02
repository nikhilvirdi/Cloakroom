"""Wire the concrete features into one Pipeline: the only place that imports them together."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from cloakroom.cloak import CloakEngine, Gazetteer
from cloakroom.configuration.models import Gazetteer as GazetteerConfig
from cloakroom.configuration.models import PrivacyPolicy
from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import VaultError
from cloakroom.gateway.client_pool import ClientPool, ServerSpec
from cloakroom.ledger import LedgerStore
from cloakroom.pipeline.orchestrator import ApprovalResolver, Pipeline, PipelineConfig
from cloakroom.policy import PolicyEngine
from cloakroom.ports import DispatcherPort
from cloakroom.registry import Registry
from cloakroom.snapshots import SnapshotEngine, SnapshotStore
from cloakroom.vault.engine import VaultEngine
from cloakroom.vault.hydrator import Hydrator
from cloakroom.vault.storage import VaultStorage


@dataclass
class Composed:
    """A wired pipeline plus the resources it owns."""

    pipeline: Pipeline
    pool: ClientPool
    ledger: LedgerStore
    snapshots: SnapshotEngine
    registry: Registry
    vault: VaultEngine
    _stack: ExitStack

    async def aclose(self) -> None:
        await self.pipeline.close()
        await self.pool.shutdown()
        self._stack.close()


def compose_pipeline(
    paths: RuntimePaths,
    *,
    servers: Mapping[str, ServerSpec],
    approvals: ApprovalResolver,
    bindings_path: Path | None = None,
    privacy_policy: PrivacyPolicy | None = None,
    gazetteer: GazetteerConfig | None = None,
    config: PipelineConfig | None = None,
    snapshot_store: SnapshotStore | None = None,
    wrap_dispatcher: Callable[[ClientPool], DispatcherPort] | None = None,
) -> Composed:
    """Build every feature from ``paths`` and inject it into the nine-stage pipeline."""
    stack = ExitStack()
    try:
        registry = Registry(bindings_path, paths.mcp_lock)
        snapshots = SnapshotEngine(registry, snapshot_store or SnapshotStore(paths.snapshots_dir))
        ledger = LedgerStore(
            paths.ledger_db, verify_snapshot_receipt=snapshots.verify_receipt, reuse_connection=True
        )
        stack.callback(ledger.close)
        try:
            vault_storage = stack.enter_context(VaultStorage.open())
        except VaultError:  # first run: nothing is enrolled yet
            vault_storage = stack.enter_context(VaultStorage.initialize())
        vault = VaultEngine(vault_storage)
        hydrator = Hydrator(vault, ledger)
        cloak = CloakEngine(
            privacy_policy=privacy_policy or PrivacyPolicy(),
            pseudonymiser=vault,
            gazetteer=None if gazetteer is None else Gazetteer.from_config(gazetteer),
        )
        holder: list[Pipeline] = []
        pool = ClientPool(
            servers,
            on_tools_changed=lambda server_id: (
                holder[0].invalidate_tools(server_id) if holder else None
            ),
        )
        pipeline = Pipeline(
            servers=tuple(servers),
            registry=registry,
            policy=PolicyEngine(),
            ledger=ledger,
            snapshots=snapshots,
            vault=vault,
            restricted=hydrator,
            hydrator=hydrator,
            dispatcher=wrap_dispatcher(pool) if wrap_dispatcher else pool,
            cloak=cloak,
            approvals=approvals,
            config=config,
        )
        holder.append(pipeline)
        return Composed(pipeline, pool, ledger, snapshots, registry, vault, stack)
    except BaseException:
        stack.close()
        raise
