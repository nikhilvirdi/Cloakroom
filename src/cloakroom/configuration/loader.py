"""Load explicitly selected configuration files with safe diagnostics."""

from pathlib import Path
from typing import TypedDict, TypeVar

import yaml
from pydantic import BaseModel, ValidationError
from pydantic_settings import SettingsError
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode

from cloakroom.configuration.models import (
    Configuration,
    Gazetteer,
    LoggingSettings,
    PrivacyPolicy,
    Servers,
    Settings,
    TimeoutProfiles,
)
from cloakroom.errors import ConfigFile, ConfigProblem, ConfigurationError
from cloakroom.observability import LogLevel

_Model = TypeVar("_Model", bound=BaseModel)


class _Overrides(TypedDict, total=False):
    config_dir: Path
    log_level: LogLevel


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[object, object]:
        self.flatten_mapping(node)
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise ConstructorError(None, None, "duplicate mapping key", node.start_mark)
        return mapping


def _load_file(
    directory: Path, file: ConfigFile, model: type[_Model], *, optional: bool = False
) -> _Model:
    path = directory / file
    try:
        if optional:
            try:
                path.lstat()
            except FileNotFoundError:
                return model()
        path = path.resolve(strict=True)
        if path.parent != directory or not path.is_file():
            raise OSError("Expected a regular file inside the selected directory.")
        contents = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        problem = ConfigProblem.MISSING
    except (OSError, RuntimeError, ValueError):
        problem = ConfigProblem.UNREADABLE
    else:
        return _validate_document(contents, file, model)
    raise ConfigurationError(problem, file) from None


def _validate_document(contents: str, file: ConfigFile, model: type[_Model]) -> _Model:
    try:
        raw: object = yaml.load(contents, Loader=_UniqueKeyLoader)
        return model.model_validate(raw)
    except ValidationError:
        problem = ConfigProblem.SCHEMA
    except (yaml.YAMLError, TypeError, ValueError, RecursionError, OverflowError):
        problem = ConfigProblem.YAML
    # Parser and validator exceptions retain the private document.
    raise ConfigurationError(problem, file) from None


def load_log_level() -> LogLevel:
    """Validate the diagnostic threshold before opening or validating YAML files."""
    try:
        return LoggingSettings().log_level
    except (SettingsError, ValidationError):
        pass
    raise ConfigurationError(ConfigProblem.SETTINGS) from None


def load_configuration(
    *,
    config_dir: Path | None = None,
    log_level: LogLevel | None = None,
) -> Configuration:
    """Load explicit overrides, then environment settings, then secure defaults.

    A specified directory must contain the server, privacy, and gazetteer files.
    It can also contain timeouts.yaml. With no directory, configuration files
    are skipped.
    """
    overrides: _Overrides = {}
    if config_dir is not None:
        overrides["config_dir"] = config_dir
    if log_level is not None:
        overrides["log_level"] = log_level
    try:
        settings = Settings(**overrides)
    except (SettingsError, ValidationError):
        pass
    else:
        return _load_selected_configuration(settings)
    raise ConfigurationError(ConfigProblem.SETTINGS) from None


def _load_selected_configuration(settings: Settings) -> Configuration:

    if settings.config_dir is None:
        return Configuration(settings=settings)

    try:
        directory = settings.config_dir.expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        pass
    else:
        servers = _load_file(directory, ConfigFile.SERVERS, Servers)
        privacy = _load_file(directory, ConfigFile.PRIVACY_POLICY, PrivacyPolicy)
        if privacy.field_policy.keys() - servers.servers.keys():
            raise ConfigurationError(ConfigProblem.SCHEMA, ConfigFile.PRIVACY_POLICY)
        gazetteer = _load_file(directory, ConfigFile.GAZETTEER, Gazetteer)
        timeouts = _load_file(directory, ConfigFile.TIMEOUTS, TimeoutProfiles, optional=True)
        return Configuration(
            settings=settings,
            servers=servers,
            privacy_policy=privacy,
            gazetteer=gazetteer,
            timeout_profile=timeouts.default,
            host_timeout_profiles=timeouts.hosts,
        )
    raise ConfigurationError(ConfigProblem.DIRECTORY) from None
