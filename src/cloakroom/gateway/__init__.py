"""Host-facing MCP gateway: single-daemon transport, protocol router, and client pool."""

from cloakroom.gateway.client_pool import (
    ClientPool,
    DownstreamError,
    ServerSpec,
    UncertainOutcomeError,
)
from cloakroom.gateway.daemon import CloakDaemon, UnavailableHandler, run_daemon
from cloakroom.gateway.daemon_lock import DaemonLock
from cloakroom.gateway.protocol import (
    PipelineHandler,
    ProtocolError,
    ProtocolRouter,
    RequestContext,
    Session,
)
from cloakroom.gateway.shim import run_shim

__all__ = [
    "ClientPool",
    "CloakDaemon",
    "DaemonLock",
    "DownstreamError",
    "PipelineHandler",
    "ProtocolError",
    "ProtocolRouter",
    "RequestContext",
    "ServerSpec",
    "Session",
    "UnavailableHandler",
    "UncertainOutcomeError",
    "run_daemon",
    "run_shim",
]
