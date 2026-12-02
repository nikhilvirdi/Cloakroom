"""Cloakroom's command-line entry points: configuration, init, serve, daemon, and maintenance."""

import argparse
import asyncio
import getpass
import json
import subprocess
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from typing import NoReturn

from cloakroom.configuration import RuntimePaths, load_configuration, load_log_level
from cloakroom.errors import CloakroomError, ConfigurationError, GatewayError
from cloakroom.observability import (
    Event,
    LogLevel,
    configure_logging,
    log_event,
    report_configuration_error,
    report_invalid_arguments,
)

EXIT_BUSY = 3  # another cloakd holds the lock, or cloakd must be stopped first


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Arguments can contain private filesystem paths.
        report_invalid_arguments(self.format_usage())
        self.exit(2)


def _add_root(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root", metavar="PATH", help="runtime profile directory (default ~/.cloak)"
    )


def _build_parser() -> _Parser:
    parser = _Parser(prog="cloakroom", description="Cloakroom local privacy gateway")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('cloakroom')}")
    commands = parser.add_subparsers(dest="command")

    check = commands.add_parser("check-config", help="validate local configuration")
    check.add_argument(
        "--config-dir",
        metavar="PATH",
        help="directory containing server, privacy, gazetteer, and optional timeout YAML files",
    )

    init = commands.add_parser("init", help="move a host's MCP servers behind the gateway")
    init.add_argument(
        "--host", choices=("claude-desktop", "cursor", "claude-code"), default="claude-desktop"
    )
    init.add_argument("--host-config", metavar="PATH", help="the host's MCP configuration file")
    init.add_argument("--config-dir", metavar="PATH", help="Cloakroom configuration directory")
    init.add_argument("--curated-bindings", metavar="PATH", help="curated bindings to apply")
    init.add_argument("--dry-run", action="store_true", help="show the plan; change nothing")
    _add_root(init)

    serve = commands.add_parser("serve", help="bridge a host's stdio to the cloakd daemon")
    serve.add_argument("--stdio", action="store_true", required=True)
    serve.add_argument("--host", default="default", help="host profile name")
    serve.add_argument(
        "--config-dir", metavar="PATH", help="configuration for an auto-started cloakd"
    )
    _add_root(serve)

    daemon = commands.add_parser("daemon", help="run the cloakd daemon")
    _add_daemon_options(daemon)

    undo = commands.add_parser("undo", help="undo a transaction's committed local writes")
    undo.add_argument("tx_id")
    _add_root(undo)

    verify = commands.add_parser("verify", help="verify the execution ledger's signed chain")
    verify.add_argument(
        "--anchor-file", metavar="PATH", help="also check the ledger against this anchor file"
    )
    _add_root(verify)

    anchor = commands.add_parser("anchor", help="append one signed ledger checkpoint to a file")
    anchor.add_argument("--anchor-file", required=True, metavar="PATH")
    _add_root(anchor)

    key = commands.add_parser("key", help="vault key maintenance (cloakd must be stopped)")
    key_commands = key.add_subparsers(dest="key_command", required=True)
    rotate = key_commands.add_parser("rotate", help="rewrap data keys under a new master key")
    rotate.add_argument(
        "--retire-placeholders",
        action="store_true",
        help="also re-key retained values; every earlier placeholder stops resolving",
    )
    rotate.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    _add_root(rotate)
    export = key_commands.add_parser("export", help="write a passphrase-encrypted recovery image")
    export.add_argument("--output", required=True, metavar="PATH")
    _add_root(export)

    vault = commands.add_parser("vault", help="vault maintenance (cloakd must be stopped)")
    vault_commands = vault.add_subparsers(dest="vault_command", required=True)
    purge = vault_commands.add_parser("purge", help="erase mappings older than a duration")
    purge.add_argument("--older-than", required=True, metavar="DURATION", help="e.g. 30d, 12h")
    purge.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    _add_root(purge)

    replay = commands.add_parser(
        "replay", help="export a cloaked cassette and replay runs against it"
    )
    replay_commands = replay.add_subparsers(dest="replay_command", required=True)
    export = replay_commands.add_parser("export", help="write a cloaked cassette from a ledger")
    export.add_argument(
        "--ledger", metavar="PATH", help="ledger.db to read (default: the profile's)"
    )
    export.add_argument("--out", required=True, metavar="PATH", help="cassette file to create")
    export.add_argument("--name", default="cassette")
    export.add_argument(
        "--config-dir", metavar="PATH", help="its gazetteer lists values that must never appear"
    )
    _add_root(export)
    for mode, summary in (
        ("strict", "halt at the first call that differs from the recording"),
        ("diff", "answer seen calls, flag unseen ones, and report the regression"),
    ):
        run = replay_commands.add_parser(mode, help=summary)
        run.add_argument("cassette", help="the recording")
        run.add_argument(
            "--against",
            required=True,
            metavar="PATH",
            help="a second cassette whose calls are replayed",
        )
        run.add_argument("--json", action="store_true", help="print the report as JSON")
        run.add_argument("--config-dir", metavar="PATH", help="values to withhold from the report")
    return parser


def _add_daemon_options(parser: argparse.ArgumentParser) -> None:
    _add_root(parser)
    parser.add_argument("--config-dir", metavar="PATH", help="Cloakroom configuration directory")
    parser.add_argument("--control-room-port", type=int, default=8765, metavar="PORT")
    parser.add_argument("--no-control-room", action="store_true")
    parser.add_argument("--mode", choices=("native", "facade", "auto"), default="native")
    parser.add_argument(
        "--anchor-file",
        metavar="PATH",
        help="append signed ledger checkpoints here (use a location the ledger owner cannot rewrite)",
    )
    parser.add_argument("--anchor-interval", type=float, default=300.0, metavar="SECONDS")


def _paths(args: argparse.Namespace) -> RuntimePaths:
    return RuntimePaths(Path(args.root).absolute()) if args.root else RuntimePaths()


def _config_dir(args: argparse.Namespace, paths: RuntimePaths) -> Path | None:
    if getattr(args, "config_dir", None):
        return Path(args.config_dir).absolute()
    default = paths.root / "config"
    return default if default.is_dir() else None


def _confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print("Refusing without --yes: no terminal to confirm on.", file=sys.stderr)
        return False
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


# -- commands -----------------------------------------------------------------------------------------


def _command_check_config(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    logger = configure_logging()
    try:
        if args.config_dir is not None and not args.config_dir.strip():
            parser.error("empty configuration directory")
        directory = Path(args.config_dir) if args.config_dir is not None else None
        level = load_log_level()
        configure_logging(level)
        load_configuration(config_dir=directory, log_level=level)
    except ConfigurationError as error:
        log_event(logger, LogLevel.ERROR, Event.CONFIGURATION_FAILED, configuration_error=error)
        report_configuration_error(error)
        return 1
    except CloakroomError:
        log_event(logger, LogLevel.ERROR, Event.APPLICATION_FAILED)
        return 1
    log_event(logger, LogLevel.INFO, Event.CONFIGURATION_VALIDATED)
    return 0


def _default_curated_bindings() -> Path | None:
    candidate = Path(__file__).resolve().parents[2] / "packs" / "paperwork" / "bindings.yaml"
    return candidate if candidate.is_file() else None


def _command_init(args: argparse.Namespace) -> int:
    from cloakroom.onboarding import (
        ConsoleIO,
        HostKind,
        InitWizard,
        KeychainSecretStore,
        OnboardingError,
        default_host_config_path,
    )
    from cloakroom.pipeline.init_support import (
        ClientPoolToolLister,
        RegistryPinHasher,
        ensure_config_defaults,
    )

    paths = _paths(args)
    config_dir = Path(args.config_dir).absolute() if args.config_dir else paths.root / "config"
    kind = HostKind(args.host)
    host_config = Path(args.host_config) if args.host_config else default_host_config_path(kind)
    curated = Path(args.curated_bindings) if args.curated_bindings else _default_curated_bindings()
    wizard = InitWizard(
        ConsoleIO(),
        ClientPoolToolLister(),
        RegistryPinHasher(),
        KeychainSecretStore(),
        curated_bindings=curated,
    )
    try:
        report = asyncio.run(
            wizard.run(
                host_config, host=kind, config_dir=config_dir, runtime=paths, dry_run=args.dry_run
            )
        )
        if not args.dry_run:
            ensure_config_defaults(config_dir)
    except OnboardingError as error:
        print(f"init: {error.reason}", file=sys.stderr)
        return 1
    prefix = (
        "Would change" if args.dry_run else "Changed" if report.changed else "Already up to date"
    )
    print(f"{prefix}. Moved: {', '.join(report.migrated) or 'nothing'}.")
    for name, why in report.skipped.items():
        print(f"Left in the host configuration: {name} ({why}).")
    for path in report.backups:
        print(f"Backup: {path}")
    if report.unpinned:
        print("Not pinned yet: " + ", ".join(report.unpinned))
    if report.drifted:
        print("Changed since pinned (review in the Control Room): " + ", ".join(report.drifted))
    for server, reason in report.unreachable.items():
        print(f"Could not start {server}: {reason}")
    return 0


def _command_serve(args: argparse.Namespace) -> int:
    from cloakroom.gateway.shim import run_shim

    paths = _paths(args)
    config_dir = _config_dir(args, paths)

    def spawn(runtime: RuntimePaths) -> None:
        """Auto-start the REAL daemon, not the gateway's placeholder one."""
        command = [sys.executable, "-m", "cloakroom", "daemon", "--root", str(runtime.root)]
        if config_dir is not None:
            command += ["--config-dir", str(config_dir)]
        options: dict[str, object] = {}
        if sys.platform == "win32":
            options["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
        else:
            options["start_new_session"] = True
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **options,  # type: ignore[call-overload]
        )

    try:
        return asyncio.run(
            run_shim(
                paths,
                args.host,
                stdin=sys.stdin.buffer,
                stdout=sys.stdout.buffer,
                stderr=sys.stderr,
                spawn=spawn,
            )
        )
    except KeyboardInterrupt:
        return 130


def _command_daemon(args: argparse.Namespace) -> int:
    from cloakroom.pipeline.runtime import RuntimeOptions, run_cloakd

    paths = _paths(args)
    options = RuntimeOptions(
        config_dir=_config_dir(args, paths),
        control_room_port=None if args.no_control_room else args.control_room_port,
        mode=args.mode,
        anchor_path=Path(args.anchor_file).absolute() if args.anchor_file else None,
        anchor_interval_seconds=args.anchor_interval,
    )
    try:
        asyncio.run(run_cloakd(paths, options))
    except GatewayError:
        print("cloakd: another daemon is running or the runtime is unusable.", file=sys.stderr)
        return EXIT_BUSY
    except ConfigurationError as error:
        report_configuration_error(error)
        return 1
    except CloakroomError:
        print("cloakd: could not start.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


def _command_undo(args: argparse.Namespace) -> int:
    from cloakroom.pipeline.maintenance import MaintenanceError, operator_undo

    try:
        report, marked = operator_undo(_paths(args), args.tx_id)
    except (MaintenanceError, CloakroomError) as error:
        print(f"undo: {getattr(error, 'reason', 'failed')}", file=sys.stderr)
        return 1
    if report.status == "CONFLICT_STALE_STATE":
        print("A target changed after the action; nothing was restored.", file=sys.stderr)
        print(report.conflict_diff or "")
        return 1
    if report.status != "COMPENSATED":
        print("Undo could not be verified; nothing was lost.", file=sys.stderr)
        return 1
    print(f"Undid {marked} action(s)." if marked else "Nothing to undo in that transaction.")
    if report.synthetic_notice:
        print(report.synthetic_notice)
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    from cloakroom.pipeline.maintenance import verify_ledger

    try:
        anchor = Path(args.anchor_file).absolute() if args.anchor_file else None
        ok, message = verify_ledger(_paths(args), anchor)
    except CloakroomError:
        print("verify: the ledger could not be read.", file=sys.stderr)
        return 1
    print(message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


def _command_anchor(args: argparse.Namespace) -> int:
    from cloakroom.pipeline.maintenance import MaintenanceError, anchor_ledger_now

    try:
        print(anchor_ledger_now(_paths(args), Path(args.anchor_file).absolute()))
    except MaintenanceError as error:
        print(f"anchor: {error.reason}", file=sys.stderr)
        return 1
    except CloakroomError:
        print("anchor: the ledger could not be read.", file=sys.stderr)
        return 1
    return 0


def _command_replay(args: argparse.Namespace) -> int:
    from cloakroom.pipeline.replay_support import (
        ReplayCommandError,
        export_ledger,
        regressed,
        replay_against,
    )
    from cloakroom.replay import CassetteLeakError, ReplayMode

    config_dir = Path(args.config_dir).absolute() if args.config_dir else None
    try:
        if args.replay_command == "export":
            ledger = Path(args.ledger).absolute() if args.ledger else None
            written, count = export_ledger(
                _paths(args),
                Path(args.out).absolute(),
                ledger_db=ledger,
                config_dir=config_dir,
                name=args.name,
            )
            print(f"Wrote {count} cloaked entries to {written}")
            return 0
        mode = ReplayMode.STRICT if args.replay_command == "strict" else ReplayMode.DIFF
        report = replay_against(
            Path(args.cassette).absolute(),
            Path(args.against).absolute(),
            mode,
            config_dir=config_dir,
        )
    except CassetteLeakError as error:
        print(
            "replay: the export contained raw private data; nothing was written.", file=sys.stderr
        )
        for location, kind in error.findings:
            print(f"  {location}: {kind}", file=sys.stderr)
        return 1
    except (ReplayCommandError, ConfigurationError, CloakroomError) as error:
        print(f"replay: {getattr(error, 'reason', 'failed')}", file=sys.stderr)
        return 1
    print(json.dumps(report.to_dict(), indent=2) if args.json else report.to_markdown(), end="")
    return 1 if regressed(report) else 0


def _maintenance(args: argparse.Namespace) -> int:
    from cloakroom.pipeline.maintenance import (
        MaintenanceError,
        export_key_backup,
        parse_duration,
        purge_vault,
        rotate_key,
    )

    paths = _paths(args)
    try:
        if args.command == "vault":
            window = parse_duration(args.older_than)
            if not _confirm(
                f"Permanently erase vault mappings older than {args.older_than}?", args.yes
            ):
                return 1
            print(f"Retired {purge_vault(paths, window)} mapping(s).")
        elif args.key_command == "rotate":
            if args.retire_placeholders and not _confirm(
                "Retire EVERY existing placeholder? Open sessions will lose them.", args.yes
            ):
                return 1
            print(rotate_key(paths, retire_placeholders=args.retire_placeholders))
        else:
            passphrase = getpass.getpass("Backup passphrase: ")
            if passphrase != getpass.getpass("Repeat passphrase: "):
                print("The passphrases differ.", file=sys.stderr)
                return 1
            print(f"Wrote {export_key_backup(paths, Path(args.output), passphrase)}")
    except MaintenanceError as error:
        print(f"{args.command}: {error.reason}", file=sys.stderr)
        return EXIT_BUSY if "running" in error.reason else 1
    except CloakroomError:
        print(f"{args.command}: the vault could not be opened or changed.", file=sys.stderr)
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return an appropriate process exit status."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    match args.command:
        case None:
            parser.print_help()
            return 0
        case "check-config":
            return _command_check_config(args, parser)
        case "init":
            return _command_init(args)
        case "serve":
            return _command_serve(args)
        case "daemon":
            return _command_daemon(args)
        case "undo":
            return _command_undo(args)
        case "verify":
            return _command_verify(args)
        case "replay":
            return _command_replay(args)
        case "anchor":
            return _command_anchor(args)
        case _:
            return _maintenance(args)


def daemon_main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``cloakd`` script."""
    parser = _Parser(prog="cloakd", description="Cloakroom daemon")
    _add_daemon_options(parser)
    return _command_daemon(parser.parse_args(argv))
