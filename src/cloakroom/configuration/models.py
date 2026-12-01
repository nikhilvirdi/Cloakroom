"""Validated schemas for settings and the documented YAML files."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Final, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from cloakroom._privacy.identity import normalize_entity
from cloakroom.configuration.paths import RuntimePaths
from cloakroom.contracts import EffectClass
from cloakroom.errors import PrivacyPipelineError, VaultError
from cloakroom.observability import LogLevel
from cloakroom.ports.types import Entity as Entity


def _require_non_blank(value: object) -> object:
    if isinstance(value, str) and not value.strip():
        raise ValueError("must not be blank")
    return value


NonBlank = Annotated[str, StringConstraints(strict=True), BeforeValidator(_require_non_blank)]
Setting = Literal["mask", "pass"]


class _YamlModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)


class LoggingSettings(BaseSettings):
    """Read the diagnostic threshold independently of path validation."""

    model_config = SettingsConfigDict(
        env_prefix="CLOAKROOM_", env_file=None, hide_input_in_errors=True
    )

    log_level: LogLevel = LogLevel.WARNING


class TimeoutProfile(_YamlModel):
    """Host approval wait and downstream timeout profile."""

    host_wait_seconds: StrictInt = Field(default=30, ge=1, le=300)
    approval_ttl_seconds: StrictInt = Field(default=300, ge=30, le=3600)
    downstream_timeout_seconds: StrictInt = Field(default=60, ge=5, le=600)

    @model_validator(mode="after")
    def _check_deadlines(self) -> Self:
        if self.host_wait_seconds >= self.approval_ttl_seconds:
            raise ValueError("Host wait must leave time for pending approval.")
        if self.downstream_timeout_seconds > self.approval_ttl_seconds:
            raise ValueError("Downstream timeout must fit within the profile's approval TTL.")
        return self


class TimeoutProfiles(_YamlModel):
    """Local defaults and overrides keyed by configured host profile name."""

    default: TimeoutProfile = Field(default_factory=TimeoutProfile)
    hosts: dict[NonBlank, TimeoutProfile] = Field(default_factory=dict, repr=False, exclude=True)

    @field_validator("hosts", mode="before")
    @classmethod
    def _apply_defaults(cls, value: object, info: ValidationInfo) -> object:
        default = info.data.get("default")
        if type(default) is not TimeoutProfile or type(value) is not dict:
            return value
        defaults = default.model_dump()
        return {
            name: defaults | overrides if type(overrides) is dict else overrides
            for name, overrides in value.items()
        }


class Settings(LoggingSettings):
    """Process settings. Explicit values override the environment and defaults."""

    config_dir: Annotated[Path, BeforeValidator(_require_non_blank)] | None = Field(
        default=None, repr=False, exclude=True
    )


class ServerConfinement(_YamlModel):
    """Opt-in OS confinement for one downstream server (macOS sandbox-exec, Linux bubblewrap).

    ``mode: required`` means the server is started confined or not at all; there is no
    best-effort mode, and Windows cannot confine, so ``required`` refuses there.
    """

    mode: Literal["off", "required"] = "off"
    workspace: list[NonBlank] = Field(default_factory=list, repr=False, exclude=True)
    read_only: list[NonBlank] = Field(default_factory=list, repr=False, exclude=True)
    network: Literal["none", "host"] = "none"
    deny: list[NonBlank] = Field(default_factory=list, repr=False, exclude=True)


class Server(_YamlModel):
    command: NonBlank = Field(repr=False, exclude=True)
    args: list[StrictStr] = Field(default_factory=list, repr=False, exclude=True)
    effects: dict[NonBlank, EffectClass] = Field(default_factory=dict, repr=False, exclude=True)
    # Where this server's files live; R2 snapshot targets resolve under it. No root, no R2.
    snapshot_root: NonBlank | None = Field(default=None, repr=False, exclude=True)
    confinement: ServerConfinement | None = Field(default=None, repr=False, exclude=True)


class Servers(_YamlModel):
    servers: dict[NonBlank, Server] = Field(default_factory=dict, repr=False, exclude=True)
    relations: dict[NonBlank, list[NonBlank]] = Field(
        default_factory=dict, repr=False, exclude=True
    )


class Tiers(_YamlModel):
    identifiers: Literal["mask"] = "mask"
    contextual: Setting = "mask"
    analytical: Setting = "pass"


class Detector(_YamlModel):
    name: NonBlank = Field(repr=False, exclude=True)
    entity: Entity
    pattern: NonBlank = Field(repr=False, exclude=True)

    @field_validator("pattern")
    @classmethod
    def _validate_pattern(cls, value: str) -> str:
        from cloakroom._privacy.custom_regex import BoundedRegex

        try:
            BoundedRegex(value)
        except (PrivacyPipelineError, RecursionError):
            raise ValueError("unsupported or invalid regular expression") from None
        return value


MAX_CUSTOM_DETECTORS: Final[int] = 128


class Detectors(_YamlModel):
    custom: list[Detector] = Field(
        default_factory=list, max_length=MAX_CUSTOM_DETECTORS, repr=False, exclude=True
    )


class PrivacyPolicy(_YamlModel):
    tiers: Tiers = Field(default_factory=Tiers)
    detectors: Detectors = Field(default_factory=Detectors, repr=False, exclude=True)
    field_policy: dict[NonBlank, dict[NonBlank, Entity]] = Field(
        default_factory=dict, repr=False, exclude=True
    )


class PersonalValues(_YamlModel):
    names: list[NonBlank] = Field(default_factory=list, repr=False, exclude=True)
    addresses: list[NonBlank] = Field(default_factory=list, repr=False, exclude=True)
    employer: NonBlank | None = Field(default=None, repr=False, exclude=True)


class Contacts(_YamlModel):
    source: NonBlank = Field(repr=False, exclude=True)


class PrivateValue(_YamlModel):
    value: NonBlank = Field(repr=False, exclude=True)
    entity: Entity


class GazetteerAlias(_YamlModel):
    entity: Entity
    canonical: NonBlank = Field(repr=False, exclude=True)
    variants: list[NonBlank] = Field(min_length=1, repr=False, exclude=True)


def alias_bindings(aliases: Sequence[GazetteerAlias]) -> dict[tuple[Entity, str], str]:
    """Index typed aliases and reject identities with competing canonical owners."""
    owners: dict[tuple[Entity, str], str] = {}
    groups: set[tuple[Entity, str]] = set()
    try:
        for group in aliases:
            canonical = normalize_entity(group.entity, group.canonical)
            key = (group.entity, canonical)
            if key in groups:
                raise ValueError("duplicate canonical alias group")
            groups.add(key)
            for value in (group.canonical, *group.variants):
                spelling = group.entity, normalize_entity(group.entity, value)
                if owners.setdefault(spelling, canonical) != canonical:
                    raise ValueError("conflicting alias assignments")
        return owners
    except VaultError:
        pass
    raise ValueError("invalid typed alias") from None


class Gazetteer(_YamlModel):
    personal_values: PersonalValues = Field(
        default_factory=PersonalValues, alias="self", repr=False, exclude=True
    )
    contacts: Contacts | None = Field(default=None, repr=False, exclude=True)
    extra: list[PrivateValue] = Field(default_factory=list, repr=False, exclude=True)
    aliases: list[GazetteerAlias] = Field(default_factory=list, repr=False, exclude=True)

    @model_validator(mode="after")
    def _check_alias_conflicts(self) -> Self:
        alias_bindings(self.aliases)
        return self


class Configuration(BaseModel):
    """The complete validated configuration for one process."""

    settings: Settings
    servers: Servers = Field(default_factory=Servers, repr=False, exclude=True)
    privacy_policy: PrivacyPolicy = Field(default_factory=PrivacyPolicy)
    gazetteer: Gazetteer = Field(default_factory=Gazetteer, repr=False, exclude=True)
    timeout_profile: TimeoutProfile = Field(default_factory=TimeoutProfile)
    host_timeout_profiles: Mapping[str, TimeoutProfile] = Field(
        default_factory=dict, validate_default=True, repr=False, exclude=True
    )
    runtime_paths: RuntimePaths = Field(default_factory=RuntimePaths, repr=False, exclude=True)

    @field_validator("host_timeout_profiles")
    @classmethod
    def _freeze_host_profiles(
        cls, value: Mapping[str, TimeoutProfile]
    ) -> Mapping[str, TimeoutProfile]:
        return MappingProxyType(dict(value))

    def timeout_for_host(self, name: str | None = None) -> TimeoutProfile:
        """Select a configured host profile, falling back to the local default."""
        if name is None:
            return self.timeout_profile
        return self.host_timeout_profiles.get(name, self.timeout_profile)
