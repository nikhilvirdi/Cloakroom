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

Not checked: Claude Desktop or Cursor, the undo and local-view (`/api/decloak` with local values)
flows in the browser, and anything on macOS or Linux. The UI does not yet show the metrics from
`GET /api/metrics` (see `docs/OBSERVABILITY.md`).
