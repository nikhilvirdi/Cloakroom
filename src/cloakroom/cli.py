"""Cloakroom's configuration and package command-line entry point."""

import argparse
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from typing import NoReturn

from cloakroom.configuration import load_configuration, load_log_level
from cloakroom.errors import CloakroomError, ConfigurationError
from cloakroom.observability import (
    Event,
    LogLevel,
    configure_logging,
    log_event,
    report_configuration_error,
    report_invalid_arguments,
)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Arguments can contain private filesystem paths.
        report_invalid_arguments(self.format_usage())
        self.exit(2)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return an appropriate process exit status."""
    parser = _Parser(prog="cloakroom", description="Cloakroom local privacy gateway")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('cloakroom')}")
    commands = parser.add_subparsers(dest="command")
    check = commands.add_parser("check-config", help="validate local configuration")
    check.add_argument(
        "--config-dir",
        metavar="PATH",
        help="directory containing server, privacy, gazetteer, and optional timeout YAML files",
    )
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    logger = configure_logging()
    try:
        if args.config_dir is not None and not args.config_dir.strip():
            check.error("empty configuration directory")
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


def daemon_main(argv: Sequence[str] | None = None) -> int:
    """Entry point for cloakd daemon (stub until B-04)."""
    print("cloakd: daemon gateway not yet implemented (B-04)", file=__import__("sys").stderr)
    return 2
