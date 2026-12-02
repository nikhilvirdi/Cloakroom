# Running the Reduct frontend with the daemon

The web UI in `frontend/` talks to the daemon's Control Room API (`/api/*`) and nothing else. The
daemon still serves its own built-in page at `http://127.0.0.1:8765/`; the new UI is served beside it
by Vite's preview server, which proxies `/api` to the daemon.

## Run it

Needs Node 22 or newer. Four steps, from the repository root.

```powershell
uv run python -m cloakroom daemon --root .demo/cloak --config-dir .demo/config
```

Leave the daemon running (run `uv run python demo/prepare.py` first if you want the demo profile). It
prints where the one-time login secret is.

```powershell
cd frontend
npm ci
npm run build
npx vite preview --mode control-room
```

Open **`http://localhost:8765/`** (not `127.0.0.1`). The preview listens on `::1:8765` and the daemon
on `127.0.0.1:8765`, so `localhost` reaches the new UI and `127.0.0.1` still reaches the built-in
page. The daemon only accepts the `localhost:8765` and `127.0.0.1:8765` hosts, which is why the UI
must be opened on that port. Sign in by pasting the secret from the file the daemon printed.

`npm run dev` (port 5173) is not usable against the daemon: its Host header is rejected by design.

## Checked at the merge

The frontend's decoders were checked against the real server with a scripted run: sign-in and
session, the activity timeline, the pending-approval queue (open preview, approve, hash-bound
decision), live event stream, taint sessions and the pin-drift view. All matched the backend with no
change on either side. The Stage 5 changes did not alter any Control Room response shape.

Then re-checked against the real daemon on the demo profile (`demo/scenario.py` playing the
assistant, approvals decided in the Control Room): the activity list shows all 13 pack tools, the
approval cards carry real reason codes, taint lineage and the email's destination, and
`GET /api/metrics` reports the real requests, including the undo, through the UI's own origin.

- **Local view:** the daemon did not wire a reveal provider, so "Reveal local values" had nothing to
  show. It now does (`PipelineDecloaker`, see `docs/DECISIONS.md`): 14 handles on the hospital bill
  were revealed and 0 withheld.
- **Undo:** added to the Activity inspector (see below). Undo after `archive_document` restores the
  original but leaves the archived copy in `archive/`.
- **Metrics:** added as the Observability page (see below). The backend's own stand-in page is still at
  `http://127.0.0.1:8765/observability`.

## Undo and Observability in the UI

Both were added to the frontend only (no backend change), reusing the Control Room's existing classes.

- **Undo.** Select a ledger entry that is labelled snapshot-backed; the inspector shows an Undo section
  with *Undo transaction*, then *Confirm undo* / *Cancel*. It calls `POST /api/undo` for the entry's
  transaction, which restores every committed R2 change in it, verified, newest first. The result is
  shown in place: restored count, nothing left to undo, a conflict with the diff (nothing is restored
  when a file changed after the request), or a failure. Checked against the real daemon: with a note
  edited by hand after the request the undo stopped with the conflict diff and changed nothing; after
  the edit was reverted, undo restored 4 records and the claim, payments, note and discharge summary
  were back.
- **Observability.** A fourth Control Room tab at `/observability` polls `GET /api/metrics` every 2
  seconds and shows requests per minute, failed requests and error rate, average and P95 latency,
  active devices, a 10-minute per-minute chart and the latest requests. Checked against the real
  daemon on desktop and a 375 px viewport.

Not checked: Claude Desktop or Cursor, and macOS or Linux (out of scope for now).
