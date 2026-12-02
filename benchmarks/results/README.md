# Benchmark results (C-04, Windows)

Raw outputs of the two benchmark scripts, committed as emitted. Nothing here was edited by hand.

| File | Produced by |
| --- | --- |
| `security_privacy.json`, `security_privacy.md` | `uv run python benchmarks/eval_security_privacy.py --format json` and `--format markdown`, re-run on `feature/post-stage5` (privacy, the injection suite, and DriftWatch pinning with the stored-description fix) |
| `transactions_latency.json` | `uv run python benchmarks/eval_transactions_latency.py --format json --sync-contrast --ledger-profile` (one run, default sizes: 100 samples per class, 5 crash trials, 20 clobber trials), re-run on `feature/post-stage5` with the ledger connection reuse (B-08) in the code. Earlier versions are in git history |
| `transactions_latency.csv` | Rendered from `transactions_latency.json` by the script's own `render_csv`, so the two files describe the same run |

The scripts refuse to write under `benchmarks/results/`, so they were run to a scratch path and the outputs copied here.

## How to read them

- One Windows 10 machine, one run, a very small synthetic corpus. The Wilson intervals are wide for that reason and describe this corpus only.
- `synchronous=FULL` is the ledger's real setting. The `synchronous=OFF` block is a labelled non-production contrast; the two blocks are not clearly different and should not be read as a finding.
- Latencies are nearest-rank percentiles over 100 samples, so p99 is effectively the slowest sample. Each call includes the whole pipeline and a fresh session. R4 includes a loopback SMTP send and an instant approval.
- This run is the latest of three versions. After connection reuse (B-08) `synchronous=FULL` p50 is about 142 / 164 / 188 ms for R0 / R2 / R4, down from 186 / 232 / 270 ms; `ledger_profile` shows the ledger's own cost per call falling from about 54 to 83 ms to about 10 to 13 ms. An intermediate run during this stage was slower and was discarded as machine-load noise; this one was taken last. Treat differences of a few tens of milliseconds as noise.
- An earlier version of the latency results, produced before the cached integrity checks, showed much higher figures (for example R4 p50 about 3963 ms) because every call re-verified the whole ledger and vault. It is in git history and is superseded; the cause was found and measured, not guessed.
- Latency can still creep up slowly with history: the vault recomputes its issued-handle root on writes, which is proportional to the number of issued handles. This run is 100 samples per class and does not isolate that term.

## Not established

R2 reflink latency (no reflink on Windows), `fullfsync` on and off (a macOS-only setting), any POSIX or macOS figure, crash recovery on non-Windows, discovery accuracy, and behaviour in a real host.
