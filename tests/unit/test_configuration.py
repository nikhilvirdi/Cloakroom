"""Verify explicit settings and validated YAML with synthetic values."""

from pathlib import Path
from shutil import copyfile
from typing import cast

import pytest

from cloakroom.configuration import RuntimePaths, TimeoutProfile, load_configuration, paths
from cloakroom.contracts import EffectClass
from cloakroom.errors import ConfigFile, ConfigProblem, ConfigurationError
from cloakroom.observability import LogLevel

_EXAMPLES = Path(__file__).resolve().parents[2] / "config"


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    for file in ConfigFile:
        path = Path(file)
        copyfile(_EXAMPLES / f"{path.stem}.example.yaml", tmp_path / file)
    return tmp_path


def test_documented_examples_load(config_dir: Path) -> None:
    config = load_configuration(config_dir=config_dir)
    assert config.servers.servers["filesystem"].command == "npx"
    assert config.servers.relations["mail_drafts.create_draft"] == ["contacts.lookup_email"]
    assert config.privacy_policy.detectors.custom[0].entity == "MED_ID"
    assert config.gazetteer.personal_values.names == ["Demo Person", "D. Person"]
    assert config.gazetteer.contacts is not None
    assert config.gazetteer.contacts.source == "contacts.vcf"
    assert config.timeout_profile == TimeoutProfile()
    assert config.timeout_for_host("claude-desktop") == TimeoutProfile(host_wait_seconds=20)


def test_legacy_configuration_uses_default_timeouts(config_dir: Path) -> None:
    (config_dir / ConfigFile.TIMEOUTS).unlink()
    config = load_configuration(config_dir=config_dir)
    assert config.timeout_profile == TimeoutProfile()
    assert config.timeout_for_host("unconfigured") is config.timeout_profile
    assert config.host_timeout_profiles == {}


def test_host_overrides_inherit_configured_defaults(config_dir: Path) -> None:
    (config_dir / ConfigFile.TIMEOUTS).write_text(
        """\
default:
  host_wait_seconds: 45
  approval_ttl_seconds: 240
  downstream_timeout_seconds: 120
hosts:
  slow:
    downstream_timeout_seconds: 240
  fast:
    host_wait_seconds: 90
    downstream_timeout_seconds: 10
""",
        encoding="utf-8",
    )
    config = load_configuration(config_dir=config_dir)
    assert config.timeout_for_host() == TimeoutProfile(
        host_wait_seconds=45, approval_ttl_seconds=240, downstream_timeout_seconds=120
    )
    assert config.timeout_for_host("slow") == TimeoutProfile(
        host_wait_seconds=45, approval_ttl_seconds=240, downstream_timeout_seconds=240
    )
    assert config.timeout_for_host("fast") == TimeoutProfile(
        host_wait_seconds=90, approval_ttl_seconds=240, downstream_timeout_seconds=10
    )
    assert config.timeout_for_host("unconfigured") is config.timeout_profile
    with pytest.raises(TypeError):
        cast(dict[str, TimeoutProfile], config.host_timeout_profiles)["slow"] = TimeoutProfile()


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("default: {host_wait_seconds: true}", ConfigProblem.SCHEMA),
        ("default: {approval_ttl_seconds: false}", ConfigProblem.SCHEMA),
        ("default: {downstream_timeout_seconds: true}", ConfigProblem.SCHEMA),
        ("default: {host_wait_seconds: '30'}", ConfigProblem.SCHEMA),
        ("default: {approval_ttl_seconds: 300.0}", ConfigProblem.SCHEMA),
        ("default: {downstream_timeout_seconds: '60'}", ConfigProblem.SCHEMA),
        ("default: {host_wait_seconds: 0}", ConfigProblem.SCHEMA),
        ("default: {approval_ttl_seconds: 3601}", ConfigProblem.SCHEMA),
        ("default: {downstream_timeout_seconds: 601}", ConfigProblem.SCHEMA),
        ("default: {host_wait_seconds: 300, approval_ttl_seconds: 300}", ConfigProblem.SCHEMA),
        ("default: {host_wait_seconds: 61, approval_ttl_seconds: 60}", ConfigProblem.SCHEMA),
        ("default: {approval_ttl_seconds: 59}", ConfigProblem.SCHEMA),
        ("hosts: {cursor: {approval_ttl_seconds: 59}}", ConfigProblem.SCHEMA),
        ("hosts: {cursor: {host_wait_seconds: 300}}", ConfigProblem.SCHEMA),
        ("hosts: {' ': {host_wait_seconds: 20}}", ConfigProblem.SCHEMA),
        ("hosts: {cursor: {synthetic-private-field: 20}}", ConfigProblem.SCHEMA),
        ("hosts: {cursor: {host_wait_seconds: 15, host_wait_seconds: 20}}", ConfigProblem.YAML),
        ("hosts: [", ConfigProblem.YAML),
    ],
)
def test_invalid_timeout_profiles_are_rejected(
    config_dir: Path, text: str, problem: ConfigProblem
) -> None:
    (config_dir / ConfigFile.TIMEOUTS).write_text(text, encoding="utf-8")
    with pytest.raises(ConfigurationError) as failure:
        load_configuration(config_dir=config_dir)
    assert failure.value.file is ConfigFile.TIMEOUTS
    assert failure.value.problem is problem
    assert failure.value.__context__ is None
    assert "synthetic-private-field" not in str(failure.value)


def test_optional_timeout_path_must_be_a_regular_file(config_dir: Path) -> None:
    timeout_path = config_dir / ConfigFile.TIMEOUTS
    timeout_path.unlink()
    timeout_path.mkdir()
    with pytest.raises(ConfigurationError) as failure:
        load_configuration(config_dir=config_dir)
    assert failure.value.file is ConfigFile.TIMEOUTS
    assert failure.value.problem is ConfigProblem.UNREADABLE


def test_runtime_paths_share_the_private_home_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "synthetic-private-home"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(tmp_path)
    config = load_configuration()
    runtime = config.runtime_paths
    root = home / ".cloak"
    assert runtime.root == root
    assert runtime.vault_db == root / "vault.db"
    assert runtime.ledger_db == root / "ledger.db"
    assert runtime.snapshots_dir == root / "snapshots"
    assert runtime.mcp_lock == root / "mcp.lock.json"
    assert runtime.tool_bindings == root / "tool_bindings.yaml"
    assert runtime.daemon_lock == root / "run" / "cloakd.lock"
    assert not home.exists()
    for settings in (repr(config), config.model_dump_json(), repr(runtime)):
        assert "synthetic-private-home" not in settings

    monkeypatch.setattr(paths, "platform", "linux")
    assert runtime.ipc_address == str(root / "run" / "cloakd.sock")
    monkeypatch.setattr(paths, "platform", "win32")
    assert runtime.ipc_address.startswith(r"\\.\pipe\cloakd-")
    assert "synthetic-private-home" not in runtime.ipc_address
    assert runtime.ipc_address == RuntimePaths(root).ipc_address
    assert runtime.ipc_address != RuntimePaths(root / "another-profile").ipc_address


def test_unavailable_runtime_home_has_a_static_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable_home() -> Path:
        raise RuntimeError("synthetic-private-path")

    monkeypatch.setattr(Path, "home", unavailable_home)
    with pytest.raises(ConfigurationError) as failure:
        load_configuration()
    assert failure.value.problem is ConfigProblem.RUNTIME_PATH
    assert failure.value.__context__ is None
    assert "synthetic-private-path" not in str(failure.value)


def test_secure_defaults_do_not_scan_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("CLOAKROOM_LOG_LEVEL=DEBUG", encoding="utf-8")
    (tmp_path / "servers.yaml").write_text("broken: [", encoding="utf-8")
    (tmp_path / "timeouts.yaml").write_text("broken: [", encoding="utf-8")
    config = load_configuration()
    assert config.settings.config_dir is None
    assert config.settings.log_level is LogLevel.WARNING
    assert config.servers.servers == {}
    assert config.gazetteer.extra == []
    assert config.gazetteer.aliases == []
    assert config.privacy_policy.field_policy == {}
    assert config.privacy_policy.tiers.model_dump() == {
        "identifiers": "mask",
        "contextual": "mask",
        "analytical": "pass",
    }


def test_environment_and_explicit_precedence(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(config_dir.parent)
    monkeypatch.setenv("CLOAKROOM_CONFIG_DIR", config_dir.name)
    monkeypatch.setenv("CLOAKROOM_LOG_LEVEL", "DEBUG")
    assert load_configuration().settings.log_level is LogLevel.DEBUG
    monkeypatch.setenv("CLOAKROOM_CONFIG_DIR", "missing-directory")
    config = load_configuration(config_dir=config_dir, log_level=LogLevel.INFO)
    assert config.settings.config_dir == config_dir
    assert config.settings.log_level is LogLevel.INFO


@pytest.mark.parametrize(
    ("file", "text", "problem"),
    [
        (ConfigFile.SERVERS, "servers: [", ConfigProblem.YAML),
        (ConfigFile.SERVERS, "servers: {}\nservers: {}\n", ConfigProblem.YAML),
        (ConfigFile.SERVERS, "servers: {example: {command: false}}", ConfigProblem.SCHEMA),
        (
            ConfigFile.SERVERS,
            "servers: {example: {command: demo, effects: {read: delete}}}",
            ConfigProblem.SCHEMA,
        ),
        (ConfigFile.PRIVACY_POLICY, "tiers: {identifiers: allow}", ConfigProblem.SCHEMA),
        (ConfigFile.PRIVACY_POLICY, "tiers: {identifiers: pass}", ConfigProblem.SCHEMA),
        (
            ConfigFile.SERVERS,
            "servers: {example: {command: demo, args: [57]}}",
            ConfigProblem.SCHEMA,
        ),
        (
            ConfigFile.PRIVACY_POLICY,
            "field_policy: {missing_server: {secret_field: ACCT}}",
            ConfigProblem.SCHEMA,
        ),
        (
            ConfigFile.PRIVACY_POLICY,
            "field_policy: {documents: {private_field: UNKNOWN}}",
            ConfigProblem.SCHEMA,
        ),
        (
            ConfigFile.GAZETTEER,
            """
aliases:
  - {entity: PERSON, canonical: Alice, variants: ['\uff21\uff22\uff23']}
  - {entity: PERSON, canonical: Barbara, variants: ['abc']}
""",
            ConfigProblem.SCHEMA,
        ),
        (
            ConfigFile.GAZETTEER,
            "aliases: [{entity: PERSON, canonical: Alice, variants: []}]",
            ConfigProblem.SCHEMA,
        ),
        (
            ConfigFile.GAZETTEER,
            """
aliases:
  - {entity: PERSON, canonical: Alice, variants: [first]}
  - {entity: PERSON, canonical: ALICE, variants: [second]}
""",
            ConfigProblem.SCHEMA,
        ),
        (
            ConfigFile.PRIVACY_POLICY,
            "detectors: {custom: [{name: sample, entity: MED_ID, pattern: '['}]}",
            ConfigProblem.SCHEMA,
        ),
        (ConfigFile.GAZETTEER, "extra: [{value: demo, entity: ALIEN}]", ConfigProblem.SCHEMA),
        (ConfigFile.GAZETTEER, "null", ConfigProblem.SCHEMA),
    ],
)
def test_reject_invalid_configuration(
    config_dir: Path, file: ConfigFile, text: str, problem: ConfigProblem
) -> None:
    (config_dir / file).write_text(text, encoding="utf-8")
    with pytest.raises(ConfigurationError) as failure:
        load_configuration(config_dir=config_dir)
    assert failure.value.file is file
    assert failure.value.problem is problem


def test_missing_file_does_not_fall_back(config_dir: Path) -> None:
    (config_dir / ConfigFile.GAZETTEER).unlink()
    with pytest.raises(ConfigurationError, match=r"gazetteer\.yaml: Required configuration file"):
        load_configuration(config_dir=config_dir)


def test_invalid_utf8_is_safe(config_dir: Path) -> None:
    (config_dir / ConfigFile.GAZETTEER).write_bytes(b"\xff")
    with pytest.raises(ConfigurationError) as failure:
        load_configuration(config_dir=config_dir)
    assert failure.value.problem is ConfigProblem.UNREADABLE


@pytest.mark.parametrize(
    ("name", "value"),
    [("CLOAKROOM_LOG_LEVEL", "invalid"), ("CLOAKROOM_CONFIG_DIR", "")],
)
def test_invalid_environment_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError) as failure:
        load_configuration()
    assert failure.value.problem is ConfigProblem.SETTINGS


def test_policy_uses_shared_effects_and_private_fields_remain_local(config_dir: Path) -> None:
    (config_dir / ConfigFile.SERVERS).write_text(
        """
servers:
  synthetic-private-server:
    command: synthetic-private-command
    args: ["synthetic-private-argument"]
    effects:
      synthetic-private-tool: external
""",
        encoding="utf-8",
    )
    (config_dir / ConfigFile.PRIVACY_POLICY).write_text(
        """
tiers:
  contextual: pass
  analytical: mask
field_policy:
  synthetic-private-server:
    synthetic-private-field: ACCT
    balance: AMOUNT
""",
        encoding="utf-8",
    )
    (config_dir / ConfigFile.GAZETTEER).write_text(
        """
aliases:
  - entity: PERSON
    canonical: synthetic-private-person
    variants: [synthetic-private-alias]
  - entity: ORG
    canonical: synthetic-org
    variants: [synthetic-private-alias]
  - entity: SECRET
    canonical: Case-Sensitive
    variants: [synthetic-private-token]
  - entity: SECRET
    canonical: case-sensitive
    variants: [another-private-token]
""",
        encoding="utf-8",
    )
    config = load_configuration(config_dir=config_dir)
    server = config.servers.servers["synthetic-private-server"]
    assert server.effects["synthetic-private-tool"] is EffectClass.EXTERNAL
    assert config.privacy_policy.field_policy["synthetic-private-server"] == {
        "synthetic-private-field": "ACCT",
        "balance": "AMOUNT",
    }
    assert config.privacy_policy.tiers.identifiers == "mask"
    assert config.privacy_policy.tiers.contextual == "pass"
    assert config.privacy_policy.tiers.analytical == "mask"

    alias = config.gazetteer.aliases[0]
    assert alias.variants == ["synthetic-private-alias"]
    for model in (config, config.settings, server, config.gazetteer, alias, config.privacy_policy):
        assert "synthetic-private-" not in repr(model) + model.model_dump_json()
    assert str(config_dir) not in config.settings.model_dump_json()


@pytest.mark.parametrize("file", [ConfigFile.GAZETTEER, ConfigFile.TIMEOUTS])
def test_configuration_file_cannot_escape_the_selected_directory(
    config_dir: Path, file: ConfigFile
) -> None:
    target = config_dir.parent / f"{config_dir.name}-synthetic-private-target.yaml"
    target.write_text("extra: [{value: synthetic-private-file, entity: PERSON}]", encoding="utf-8")
    original = config_dir / file
    original.unlink()
    try:
        original.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Creating a symbolic link requires OS support and permissions")
    with pytest.raises(ConfigurationError) as failure:
        load_configuration(config_dir=config_dir)
    assert failure.value.file is file
    assert failure.value.problem is ConfigProblem.UNREADABLE
    assert failure.value.__context__ is None
    assert "synthetic-private" not in str(failure.value)
