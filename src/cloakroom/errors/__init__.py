"""Application exceptions with messages designed for operator diagnostics."""

from enum import StrEnum


class CloakroomError(Exception):
    """Base class for an application failure with a public, static diagnostic."""

    message = "Cloakroom operation failed."

    def __init__(self) -> None:
        super().__init__(self.message)


class ConfigFile(StrEnum):
    """Fixed filenames used in configuration diagnostics."""

    SERVERS = "servers.yaml"
    PRIVACY_POLICY = "privacy_policy.yaml"
    GAZETTEER = "gazetteer.yaml"
    TIMEOUTS = "timeouts.yaml"


class ConfigProblem(StrEnum):
    """Public descriptions of configuration failure categories."""

    SETTINGS = "Set CLOAKROOM_CONFIG_DIR to a path and CLOAKROOM_LOG_LEVEL to a valid level."
    DIRECTORY = "The configuration directory could not be resolved."
    RUNTIME_PATH = "The local runtime directory could not be determined."
    MISSING = "Required configuration file is missing."
    UNREADABLE = "Configuration file could not be read as UTF-8."
    YAML = "Use valid YAML with unique keys and standard tags."
    SCHEMA = "Configuration fields or values are invalid. Compare with the matching example."


class ConfigurationError(CloakroomError):
    """Configuration could not be read or validated."""

    def __init__(self, problem: ConfigProblem, file: ConfigFile | None = None) -> None:
        self.problem = problem
        self.file = file
        self.message = f"{file}: {problem}" if file is not None else str(problem)
        super().__init__()


class GatewayError(CloakroomError):
    """The gateway cannot complete its operation."""

    message = "Gateway operation failed."


class PrivacyPipelineError(CloakroomError):
    """A payload could not pass the privacy pipeline."""

    message = "Privacy pipeline failed."


class VaultError(CloakroomError):
    """A local vault operation failed."""

    message = "Vault operation failed."


class PolicyError(CloakroomError):
    """A policy rule could not be evaluated or applied."""

    message = "Policy operation failed."


class RegistryError(CloakroomError):
    """Registry or pinning operation failed."""

    message = "Registry operation failed."


class LedgerError(CloakroomError):
    """Ledger operation or chain verification failed."""

    message = "Ledger operation failed."


class SnapshotError(CloakroomError):
    """Snapshot capture or restoration failed."""

    message = "Snapshot operation failed."


class DispatcherError(CloakroomError):
    """Downstream server communication failed."""

    message = "Dispatcher operation failed."


# Static error codes for host-facing structured errors
class ErrorCode(StrEnum):
    """Static error codes that never leak secrets or OS paths."""

    QUARANTINED_SCHEMA_DRIFT = "QUARANTINED_SCHEMA_DRIFT"
    DUPLICATE_OF_RECEIPT = "DUPLICATE_OF_RECEIPT"
    UNKNOWN_HANDLE = "UNKNOWN_HANDLE"
    POLICY_BLOCKED = "POLICY_BLOCKED"
    ACTION_DENIED_BY_USER = "ACTION_DENIED_BY_USER"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    UNCERTAIN_OUTCOME = "UNCERTAIN_OUTCOME"
    CONFLICT_STALE_STATE = "CONFLICT_STALE_STATE"
    PROTOCOL_CAPABILITY_BLOCKED = "PROTOCOL_CAPABILITY_BLOCKED"
    CLOAKED_ERROR = "CLOAKED_ERROR"
    NO_RECORDED_RESPONSE = "NO_RECORDED_RESPONSE"


class UnknownHandleError(VaultError):
    """A handle was not issued to this session or cannot be used."""

    code = ErrorCode.UNKNOWN_HANDLE
    message = "Unknown handle."
