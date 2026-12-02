# Observability (wHACKiest Brownie Challenge 3)

The Control Room records every real HTTP request it serves and reports four things: request
traffic, errors, latency (average and P95), and active devices. Nothing is seeded or simulated; the
numbers start at zero and move only when someone uses the app.

## For the frontend

Poll `GET /api/metrics` every 1 to 2 seconds (a signed-in session is required, like every other
`/api` route) and render the fields. The shape is documented at the top of
`src/cloakroom/controlroom/observability.py`:

| Requirement | Fields |
| --- | --- |
| Requests per minute | `requests_per_minute`, `total_requests`, `series` (last 10 minutes) |
| Failed requests and error rate | `failed_requests`, `server_errors`, `error_rate_percent` |
| Average and P95 latency | `avg_latency_ms`, `p95_latency_ms` |
| Active users or devices | `active_devices` |
| Live activity log | `recent` (the last 15 requests with status and milliseconds) |

`/observability` is a plain stand-in page that does exactly this, so the dashboard can be shown before
the new frontend lands. Sign in on the Control Room first, then open it. The dashboard's own polling
and the event stream are not counted, so the figures describe the application and not the page.

## Definitions

- "Failed" is any response with status 400 or above, including refused hosts and unauthenticated
  requests, or a request that raised. `server_errors` is the 500+ subset.
- Rates, averages and P95 (nearest rank) use the last 5 minutes. `total_requests` counts since the
  server started. Everything is in memory and resets when the daemon restarts.
- A "device" is a distinct client address plus user agent seen in the last 5 minutes. Cloakroom's
  Control Room is loopback only, so this counts browsers and scripts on this machine.

## Showing it

Start the daemon, sign in, open `/observability`, then do five things in the Control Room (open
Approvals, Timeline, decide an approval, undo, reload). Each shows up in the latest-requests table
and moves the counters. A request to an unknown path such as `/api/nothing` shows as one failure.
