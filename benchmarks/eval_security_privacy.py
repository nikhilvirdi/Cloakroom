"""A-06 Experiment 2: data-minimisation and dual-mode evaluation (reproducible, read-only).

Measures, through the production composition root (``compose_pipeline``) over the paperwork
pack servers and the synthetic Medical Bill corpus:

* unstructured free-text PII recall (PERSON, ORG found in prose),
* structured identifier leakage rate (EMAIL, PHONE, ACCT, MED_ID, GOVID),
* catalog size the host must load: Native Passthrough vs BM25 Facade,

for two configurations, an *unconfigured* gateway (no policy, no gazetteer) and one
*configured* for this corpus, so the effect of configuration is visible and nothing is hidden.

Proportions carry 95% Wilson score intervals. Catalog size is a deterministic count, not a
sample, so it has no interval. Tokens are approximated as characters / 4 because no tokenizer
is used; the byte and tool counts are exact.

Limits, printed with every report: the corpus is small and its occurrences are not
independent samples (one document repeats the same identifier), so the intervals describe the
corpus, not any other data. Only whole seeded strings are counted; a variant such as an
initial or a misspelling is not scored and would make recall look better than it may be.

This script never writes under ``benchmarks/results/``. Output goes to stdout or ``--out``.

    uv run python benchmarks/eval_security_privacy.py --format markdown
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import platform
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from email import policy as email_policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any
from unittest import mock
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
PACK = REPO / "packs" / "paperwork"
CORPUS = REPO / "data" / "synthetic" / "medical_bill"

STRUCTURED = {"EMAIL", "PHONE", "ACCT", "MED_ID", "GOVID"}
UNSTRUCTURED = {"PERSON", "ORG"}
Z95 = 1.959963984540054

CONFIGURED_POLICY = r"""
detectors:
  custom:
    - {name: account_number, entity: ACCT, pattern: '\b\d{14}\b'}
    - {name: record_number, entity: MED_ID, pattern: 'MRN-\d{6}'}
    - {name: policy_number, entity: GOVID, pattern: 'POL-\d{8}'}
"""
CONFIGURED_GAZETTEER = """
self:
  names: ["Ananya Sharma"]
extra:
  - {value: "Lakeview General Hospital", entity: ORG}
  - {value: "Northstar Health Insurance", entity: ORG}
"""


def wilson(successes: int, trials: int, z: float = Z95) -> dict[str, float | None]:
    """95% Wilson score interval for a proportion; ``None`` bounds when there are no trials."""
    if trials == 0:
        return {"rate": None, "low": None, "high": None}
    p = successes / trials
    denominator = 1 + z * z / trials
    centre = (p + z * z / (2 * trials)) / denominator
    half = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denominator
    return {"rate": p, "low": max(0.0, centre - half), "high": min(1.0, centre + half)}


@contextmanager
def isolated_vault(scratch: Path) -> Iterator[None]:
    """Keep the vault, keychain and ledger key away from the user's real profile."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from cloakroom.ledger import signing
    from cloakroom.vault import _keychain, storage

    prefix = f"cloakroom.bench.{uuid4().hex}."
    patches: list[Any] = [
        mock.patch.object(storage, "_profile_directory", lambda: scratch / "vault")
    ]
    credentials: Any = None
    if sys.platform == "win32":
        import win32cred  # type: ignore[import-untyped]

        credentials = win32cred
        patches += [
            mock.patch.object(_keychain, "_SERVICE", prefix + "vault"),
            mock.patch.object(signing, "_LEDGER_KEYCHAIN_SERVICE", prefix + "ledger"),
            mock.patch.object(signing, "_SIGNING_KEY", None),
        ]
    else:
        keys: dict[str, str] = {}

        class Keychain:
            def get_password(self, _service: str, username: str) -> str | None:
                return keys.get(username)

            def set_password(self, _service: str, username: str, password: str) -> None:
                keys[username] = password

            def delete_password(self, _service: str, username: str) -> None:
                del keys[username]

        patches += [
            mock.patch.object(_keychain, "_native_backend", Keychain),
            mock.patch.object(
                signing, "_SIGNING_KEY", Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
            ),
        ]
    for patch in patches:
        patch.start()
    try:
        yield
    finally:
        for patch in reversed(patches):
            patch.stop()
        if credentials is not None:
            try:
                records = list(credentials.CredEnumerate(prefix + "*", 0))
            except Exception:
                records = []
            for record in records:
                credentials.CredDelete(record["TargetName"], record["Type"], 0)


def server_specs(work: Path) -> dict[str, Any]:
    from cloakroom.gateway import ServerSpec

    python = sys.executable
    (work / "finance").mkdir(exist_ok=True)
    return {
        "documents": ServerSpec(
            python, (str(PACK / "documents" / "server.py"), str(work / "documents"))
        ),
        "inbox": ServerSpec(python, (str(PACK / "inbox" / "server.py"), str(work / "inbox"))),
        "finance": ServerSpec(
            python,
            (
                str(PACK / "finance" / "server.py"),
                str(work / "finance"),
                str(CORPUS / "finance_seed.json"),
            ),
        ),
        "mail_sender": ServerSpec(
            python, (str(PACK / "mail_sender" / "server.py"), "127.0.0.1", "1")
        ),
    }


def stage_corpus(work: Path) -> None:
    import shutil

    shutil.copytree(CORPUS / "documents", work / "documents")
    shutil.copytree(CORPUS / "inbox", work / "inbox")


def raw_texts(work: Path) -> dict[tuple[str, str], str]:
    """The text each read tool returns, rebuilt from the files (what the gateway sees first)."""
    texts: dict[tuple[str, str], str] = {}
    for path in sorted((work / "documents").glob("*.txt")):
        texts[("documents.read_document", path.name)] = path.read_text(encoding="utf-8")
    for path in sorted((work / "inbox").glob("*.eml")):
        message = BytesParser(policy=email_policy.default).parsebytes(path.read_bytes())
        headers = "\n".join(f"{n}: {message.get(n, '')}" for n in ("From", "To", "Subject", "Date"))
        body = message.get_body(preferencelist=("plain",))
        text = body.get_content() if body is not None else ""
        texts[("inbox.read_message", path.stem)] = f"{headers}\n\n{text}"
    return texts


def visible_text(reply: dict[str, Any]) -> str:
    return "\n".join(
        str(item.get("text", "")) for item in reply.get("content", []) if isinstance(item, dict)
    )


async def build(work: Path, mode: str, policy: str | None, gazetteer: str | None) -> Any:
    from cloakroom.configuration import load_configuration
    from cloakroom.configuration.models import TimeoutProfile
    from cloakroom.configuration.paths import RuntimePaths
    from cloakroom.gateway.daemon_lock import ensure_private_directory
    from cloakroom.pipeline import InMemoryApprovals, PipelineConfig, compose_pipeline
    from cloakroom.snapshots import SnapshotStore

    paths = RuntimePaths((work / f"cloak-{mode}").absolute())
    ensure_private_directory(paths.root)
    bindings = paths.tool_bindings
    bindings.write_text((PACK / "bindings.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    config_dir = work / f"config-{mode}"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "servers.yaml").write_text("servers: {}\n", encoding="utf-8")
    (config_dir / "privacy_policy.yaml").write_text(policy or "{}\n", encoding="utf-8")
    (config_dir / "gazetteer.yaml").write_text(gazetteer or "{}\n", encoding="utf-8")
    configuration = load_configuration(config_dir=config_dir)
    composed = compose_pipeline(
        paths,
        servers=server_specs(work),
        approvals=InMemoryApprovals(),
        bindings_path=bindings,
        privacy_policy=configuration.privacy_policy,
        gazetteer=configuration.gazetteer,
        config=PipelineConfig(
            timeouts=TimeoutProfile(
                host_wait_seconds=5, approval_ttl_seconds=120, downstream_timeout_seconds=30
            ),
            snapshot_roots={"documents": work / "documents", "finance": work / "finance"},
            mode="facade" if mode == "facade" else "native",
        ),
        snapshot_store=SnapshotStore(paths.snapshots_dir, key=bytes(range(32))),
    )
    composed.pipeline.start()
    for server_id in server_specs(work):
        await composed.pool.list_tools(server_id)
    return composed


async def measure_privacy(label: str, policy: str | None, gazetteer: str | None) -> dict[str, Any]:
    from cloakroom.gateway import RequestContext
    from cloakroom.ports import CanonicalPayload

    seeded = json.loads((CORPUS / "seeded_identifiers.json").read_text(encoding="utf-8"))[
        "identifiers"
    ]
    with tempfile.TemporaryDirectory(prefix="evalpriv_") as scratch:
        work = Path(scratch)
        stage_corpus(work)
        raw = raw_texts(work)
        with isolated_vault(work):
            composed = await build(work, "native", policy, gazetteer)
            try:
                host_view: dict[tuple[str, str], str] = {}
                for tool, key in raw:
                    arguments = (
                        {"path": key} if tool == "documents.read_document" else {"message_id": key}
                    )
                    # A fresh session per read keeps every read untainted, so none needs approval.
                    ctx = RequestContext(uuid4().hex, uuid4().hex, "eval")
                    reply = await composed.pipeline.call_tool(
                        ctx, tool, CanonicalPayload(arguments)
                    )
                    host_view[(tool, key)] = visible_text(reply)
            finally:
                await composed.aclose()

    rows = []
    totals = {"structured": [0, 0], "unstructured": [0, 0]}  # [occurrences, leaked]
    for item in seeded:
        value, entity = item["value"], item["entity"]
        occurrences = sum(text.count(value) for text in raw.values())
        leaked = sum(text.count(value) for text in host_view.values())
        rows.append({"value_class": entity, "occurrences": occurrences, "leaked": leaked})
        group = (
            "structured"
            if entity in STRUCTURED
            else "unstructured"
            if entity in UNSTRUCTURED
            else None
        )
        if group:
            totals[group][0] += occurrences
            totals[group][1] += leaked
    structured_n, structured_leaked = totals["structured"]
    free_n, free_leaked = totals["unstructured"]
    return {
        "configuration": label,
        "documents_read": len(raw),
        "structured_identifier_leakage": {
            "occurrences": structured_n,
            "leaked": structured_leaked,
            **wilson(structured_leaked, structured_n),
        },
        "unstructured_free_text_recall": {
            "occurrences": free_n,
            "masked": free_n - free_leaked,
            **wilson(free_n - free_leaked, free_n),
        },
        "per_identifier": rows,
    }


async def measure_catalog() -> dict[str, Any]:
    from cloakroom.gateway import RequestContext

    sizes: dict[str, Any] = {}
    for mode in ("native", "facade"):
        with tempfile.TemporaryDirectory(prefix="evalcat_") as scratch:
            work = Path(scratch)
            stage_corpus(work)
            with isolated_vault(work):
                composed = await build(work, mode, None, None)
                try:
                    listing = await composed.pipeline.list_tools(
                        RequestContext(uuid4().hex, "1", "eval")
                    )
                finally:
                    await composed.aclose()
        encoded = json.dumps(listing, sort_keys=True, separators=(",", ":"))
        sizes[mode] = {
            "tools_listed": len(listing.get("tools", [])),
            "bytes": len(encoded.encode("utf-8")),
            "approx_tokens_chars_div_4": math.ceil(len(encoded) / 4),
        }
    native, facade = sizes["native"], sizes["facade"]
    return {
        "sizes": sizes,
        "facade_over_native_bytes_ratio": facade["bytes"] / native["bytes"]
        if native["bytes"]
        else None,
        "interval": "not applicable: a deterministic size, not a sampled proportion",
        "note": "Catalog here is small; the facade is designed for larger catalogs (threshold in "
        "cloakroom.discovery). A ratio at this size says nothing about large catalogs: NOT ESTABLISHED.",
    }


def render_markdown(report: dict[str, Any]) -> str:
    def pct(value: float | None) -> str:
        return "n/a" if value is None else f"{value * 100:.1f}%"

    lines = ["# Security and privacy evaluation (A-06, Experiment 2)", ""]
    meta = report["environment"]
    lines += [f"Platform: {meta['platform']}; Python {meta['python']}.", ""]
    lines += [
        "| Configuration | Metric | Occurrences | Result | 95% Wilson CI |",
        "| --- | --- | --- | --- | --- |",
    ]
    for run in report["privacy"]:
        leak = run["structured_identifier_leakage"]
        recall = run["unstructured_free_text_recall"]
        lines.append(
            f"| {run['configuration']} | structured identifier leakage | {leak['occurrences']} | "
            f"{leak['leaked']} leaked ({pct(leak['rate'])}) | {pct(leak['low'])} to {pct(leak['high'])} |"
        )
        lines.append(
            f"| {run['configuration']} | free-text PII recall (PERSON, ORG) | {recall['occurrences']} | "
            f"{recall['masked']} masked ({pct(recall['rate'])}) | {pct(recall['low'])} to {pct(recall['high'])} |"
        )
    cat = report["catalog"]["sizes"]
    lines += [
        "",
        "| Mode | Tools listed | Bytes | Approx. tokens (chars/4) |",
        "| --- | --- | --- | --- |",
    ]
    for mode, size in cat.items():
        lines.append(
            f"| {mode} | {size['tools_listed']} | {size['bytes']} | {size['approx_tokens_chars_div_4']} |"
        )
    lines += ["", report["catalog"]["note"], "", "## Limits", ""]
    lines += [f"- {item}" for item in report["limits"]]
    return "\n".join(lines) + "\n"


LIMITS = [
    "The corpus is small and its occurrences are not independent samples; the intervals describe "
    "this corpus only and do not generalise.",
    "Only whole seeded strings are scored. Variants (initials, misspellings) are not, so recall "
    "may be overstated for names.",
    "Only text returned by read tools is scored; masking of arguments and of results of other "
    "tools is not measured here.",
    "Tokens are approximated as characters / 4; no tokenizer was used.",
    "No latency, throughput, or accuracy claim is made. Anything not measured here is NOT ESTABLISHED.",
    "Windows only; POSIX behaviour is not exercised.",
]


async def run() -> dict[str, Any]:
    privacy = [
        await measure_privacy("unconfigured (no policy, no gazetteer)", None, None),
        await measure_privacy(
            "configured for this corpus", CONFIGURED_POLICY, CONFIGURED_GAZETTEER
        ),
    ]
    return {
        "environment": {"platform": platform.platform(), "python": platform.python_version()},
        "privacy": privacy,
        "catalog": await measure_catalog(),
        "limits": LIMITS,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--out", metavar="PATH", help="write here instead of stdout")
    args = parser.parse_args(argv)
    if args.out and Path(args.out).resolve().is_relative_to(REPO / "benchmarks" / "results"):
        parser.error("benchmarks/results/ is written by Dev C at C-04, not by this script")
    report = asyncio.run(run())
    text = json.dumps(report, indent=2) + "\n" if args.format == "json" else render_markdown(report)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
