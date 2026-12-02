import type { ReactNode } from 'react';
import { useOutletContext } from 'react-router';
import { useControlRoom } from './connection';
import { useMetrics } from './useMetrics';
import './observability.css';

function formatMs(value: number) {
  return `${value.toFixed(1)} ms`;
}

export function ObservabilityPage() {
  const { auth } = useControlRoom();
  return <ObservabilityWorkspace key={auth === 'ready' ? 'ready' : 'signed-out'} />;
}

function ObservabilityWorkspace() {
  const { auth } = useControlRoom();
  const ready = auth === 'ready';
  const access = useOutletContext<ReactNode>();
  const { metrics, stale, updated, refresh } = useMetrics();
  const windowMinutes = metrics ? Math.round(metrics.windowSeconds / 60) : 5;
  const peak = Math.max(1, ...(metrics?.series.map((bucket) => bucket.requests) ?? []));
  const unavailable = !ready ? 'Offline' : 'Checking';

  return (
    <>
      <section className="cr-intro" aria-labelledby="observability-heading">
        <div>
          <h1 id="observability-heading">Observability</h1>
          <p>Live traffic, errors and latency for the local Control Room API.</p>
        </div>
        <dl className="cr-runtime">
          <div>
            <dt>Requests per minute</dt>
            <dd>{metrics ? metrics.requestsPerMinute : unavailable}</dd>
          </div>
          <div>
            <dt>Failed requests ({windowMinutes} min)</dt>
            <dd>
              {metrics ? `${metrics.failedRequests} (${metrics.serverErrors} server)` : unavailable}
            </dd>
          </div>
          <div>
            <dt>Error rate</dt>
            <dd>{metrics ? `${metrics.errorRate}%` : unavailable}</dd>
          </div>
          <div>
            <dt>Average latency</dt>
            <dd>{metrics ? formatMs(metrics.averageLatency) : unavailable}</dd>
          </div>
          <div>
            <dt>P95 latency</dt>
            <dd>{metrics ? formatMs(metrics.p95Latency) : unavailable}</dd>
          </div>
          <div>
            <dt>Active devices</dt>
            <dd>{metrics ? metrics.activeDevices : unavailable}</dd>
          </div>
        </dl>
      </section>
      {access}
      <div className="cr-workspace">
        <section aria-labelledby="observability-traffic" className="cr-feed">
          <div className="cr-section-heading">
            <div>
              <h2 id="observability-traffic">Requests per minute</h2>
              <p className="cr-small">
                Requests the daemon served in each of the last 10 minutes (UTC).
                {metrics ? ` ${metrics.totalRequests} since it started.` : ''}
              </p>
            </div>
            <button className="cr-button" type="button" onClick={refresh} disabled={!ready}>
              Refresh
            </button>
          </div>
          {stale ? (
            <p className="cr-notice" role="status">
              {metrics
                ? 'Metrics refresh failed. Showing the last known figures.'
                : 'The metrics could not be read. Retrying while this page is visible.'}
            </p>
          ) : null}
          {metrics ? (
            <ul className="cr-obs-series" aria-label="Requests per minute">
              {metrics.series.map((bucket) => (
                <li key={bucket.minute}>
                  <time>{bucket.minute}</time>
                  <progress
                    max={peak}
                    value={bucket.requests}
                    aria-label={`${bucket.requests} requests at ${bucket.minute}`}
                  />
                  <span>
                    {bucket.requests}
                    {bucket.errors ? <small> · {bucket.errors} failed</small> : null}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="cr-empty">
              {!ready
                ? 'Connect to the local daemon to read live metrics.'
                : stale
                  ? 'Waiting for the metrics to recover.'
                  : 'Reading live metrics…'}
            </p>
          )}
          {updated ? (
            <p className="cr-small">
              Updated <time dateTime={updated.toISOString()}>{updated.toLocaleTimeString()}</time>
              {metrics ? `. Daemon up ${metrics.uptimeSeconds} s.` : ''}
            </p>
          ) : null}
        </section>
        <section className="cr-inspector" aria-labelledby="observability-recent">
          <h2 id="observability-recent">Latest requests</h2>
          <p className="cr-small">Newest first. The dashboard&apos;s own polling is not counted.</p>
          {metrics?.recent.length ? (
            <ul className="cr-feed-list" aria-label="Latest requests">
              {metrics.recent.map((request, index) => (
                <li key={index} className="cr-obs-request">
                  <span className="cr-seq">{request.time}</span>
                  <span className="cr-feed-tool">
                    <span>
                      {request.method} {request.path}
                    </span>
                    <small>{formatMs(request.ms)}</small>
                  </span>
                  <span
                    className="cr-state"
                    data-status={request.status >= 400 ? 'FAILED' : 'COMMITTED'}
                  >
                    {request.status}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="cr-empty">
              {metrics ? 'No requests recorded yet.' : 'Nothing to show until metrics load.'}
            </p>
          )}
        </section>
      </div>
    </>
  );
}
