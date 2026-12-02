import { useState, type ReactNode } from 'react';
import { Link } from 'react-router';
import { APPROVALS_PATH, CONTROL_ROOM_PATH } from '@/config/links';
import { formatCode, sinkLabel, statusLabel } from './activityLabels';
import type { TaintSession } from './api';
import { SECURITY_LEDGER_LIMIT, sourceKey, useSecurityData } from './useSecurityData';

function Fields({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="cr-ledger">
      {items.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function SecurityProvenance({
  session,
  data,
}: {
  session?: TaintSession;
  data: ReturnType<typeof useSecurityData>;
}) {
  const [sourceId, setSourceId] = useState('');
  const [selection, setSelection] = useState<
    'session' | 'source' | { kind: 'ledger' | 'approval'; id: string }
  >('source');
  const source = session?.sources.find(({ id }) => id === sourceId) ?? session?.sources[0];
  if (!session) {
    return data.taint.value?.connected ? (
      <p className="cr-empty">No tracked sessions reported.</p>
    ) : null;
  }
  const activeSources = session.sources.filter(({ dismissed }) => !dismissed);
  const untrusted = activeSources.some(({ integrity }) => integrity === 'UNTRUSTED');
  const integrity = untrusted ? 'Active untrusted taint' : 'No active untrusted source';
  const references = source
    ? new Set([source.id, `${source.tool}:${source.id}`])
    : new Set<string>();
  const recorded =
    data.ledger.value?.filter(
      (entry) =>
        entry.session === session.id &&
        (entry.id === source?.id ||
          [...entry.taintIn, ...entry.taintOut].some((item) => references.has(item))),
    ) ?? [];
  const entry =
    typeof selection === 'object' && selection.kind === 'ledger'
      ? recorded.find(({ id }) => id === selection.id)
      : undefined;
  const pending =
    data.approvals.value?.filter(
      (row) => row.session === session.id && row.lineage.some((item) => references.has(item)),
    ) ?? [];
  const approval =
    typeof selection === 'object' && selection.kind === 'approval'
      ? pending.find(({ id }) => id === selection.id)
      : undefined;
  const inspectSource = selection !== 'session' && !!source && !entry && !approval;
  const sessionVersion = data.changes.get(`session:${session.id}`);

  return (
    <div className="cr-workspace cr-security-workspace">
      <section className="cr-security-lineage" aria-labelledby="cr-lineage-title">
        <h2 id="cr-lineage-title">Taint lineage</h2>
        <p className="cr-small">
          Select a source, session or linked record to inspect its provenance.
        </p>
        <div className="cr-security-graph">
          <div className="cr-security-origin">
            <h3>Provenance sources</h3>
            {session.sources.length ? (
              <ul className="cr-feed-list cr-security-source-list">
                {session.sources.map((row) => {
                  const selected = source?.id === row.id;
                  const version = data.changes.get(`source:${sourceKey(session.id, row.id)}`);
                  return (
                    <li key={row.id}>
                      <button
                        className="cr-security-node cr-feed-row"
                        data-linked={selected}
                        aria-pressed={selected && inspectSource}
                        type="button"
                        onClick={() => {
                          setSourceId(row.id);
                          setSelection('source');
                        }}
                      >
                        <span className="cr-feed-tool">
                          {row.tool}
                          <small>{row.id}</small>
                        </span>
                        <span
                          key={version}
                          className="cr-security-tone"
                          data-change={!!version}
                          data-warning={!row.dismissed && row.integrity === 'UNTRUSTED'}
                        >
                          {row.dismissed ? 'Dismissed' : formatCode(row.integrity)}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="cr-small">No taint sources in this context.</p>
            )}
          </div>
          <div className="cr-security-context-nodes" data-connected={!!source}>
            <h3>Tracked session</h3>
            <button
              className="cr-security-node cr-feed-row"
              type="button"
              aria-pressed={!inspectSource && !entry && !approval}
              onClick={() => setSelection('session')}
            >
              <span className="cr-feed-tool">{session.id}</span>
              <span
                key={sessionVersion}
                className="cr-security-tone"
                data-change={!!sessionVersion}
                data-warning={untrusted}
              >
                {integrity}
              </span>
            </button>
            <div
              className="cr-security-executions"
              data-connected={recorded.length > 0 || pending.length > 0}
            >
              <h3>Linked execution records</h3>
              {data.ledger.stale ? (
                <p className="cr-small">The ledger view could not be refreshed.</p>
              ) : null}
              {data.approvals.stale ? (
                <p className="cr-small">Pending authorization lineage could not be refreshed.</p>
              ) : null}
              {recorded.length || pending.length ? (
                <ul className="cr-feed-list cr-security-source-list">
                  {recorded.map((row) => (
                    <li key={row.id}>
                      <button
                        className="cr-security-node cr-feed-row"
                        aria-pressed={entry?.id === row.id}
                        type="button"
                        onClick={() => setSelection({ kind: 'ledger', id: row.id })}
                      >
                        <span className="cr-feed-tool">
                          {row.tool}
                          <small>Ledger entry {row.seq}</small>
                        </span>
                        <span className="cr-state" data-status={row.status}>
                          {statusLabel(row.status)}
                        </span>
                      </button>
                    </li>
                  ))}
                  {pending.map((row) => (
                    <li key={`approval:${row.id}`}>
                      <button
                        className="cr-security-node cr-feed-row"
                        aria-pressed={approval?.id === row.id}
                        type="button"
                        onClick={() => setSelection({ kind: 'approval', id: row.id })}
                      >
                        <span className="cr-feed-tool">
                          {row.tool}
                          <small>Pending authorization</small>
                        </span>
                        <span className="cr-security-tone" data-warning="true">
                          Approval lineage
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="cr-small">
                  {!source
                    ? 'Select a source with recorded lineage.'
                    : data.ledger.value
                      ? `No explicit link in the latest ${SECURITY_LEDGER_LIMIT} ledger operations or available approval records.`
                      : 'Waiting for ledger data.'}
                </p>
              )}
            </div>
          </div>
        </div>
      </section>
      <section
        className="cr-inspector cr-security-inspector"
        aria-labelledby="cr-provenance-inspector"
      >
        <h2 id="cr-provenance-inspector">
          {entry
            ? 'Execution provenance'
            : approval
              ? 'Authorization provenance'
              : inspectSource
                ? 'Source provenance'
                : 'Session context'}
        </h2>
        {entry ? (
          <>
            <Fields
              items={[
                ['Tool', <code>{entry.tool}</code>],
                ['Entry', <code>{entry.id}</code>],
                ['State', statusLabel(entry.status)],
                ['Reversibility', entry.effect],
                ['Sink', sinkLabel(entry.sink)],
                [
                  'Recorded taint in',
                  entry.taintIn.length ? <code>{entry.taintIn.join(', ')}</code> : 'None reported',
                ],
                [
                  'Recorded taint out',
                  entry.taintOut.length ? (
                    <code>{entry.taintOut.join(', ')}</code>
                  ) : (
                    'None reported'
                  ),
                ],
              ]}
            />
            <Link className="cr-security-link" to={CONTROL_ROOM_PATH} state={{ entryId: entry.id }}>
              Inspect in Activity
            </Link>
          </>
        ) : approval ? (
          <>
            <Fields
              items={[
                ['Request', <code>{approval.id}</code>],
                ['Tool', <code>{approval.tool}</code>],
                ['Transaction', <code>{approval.transaction}</code>],
                ['Reversibility', approval.effect],
                ['Sink', sinkLabel(approval.sink)],
                ['Recorded lineage', <code>{approval.lineage.join(', ')}</code>],
              ]}
            />
            <Link className="cr-security-link" to={APPROVALS_PATH}>
              Open Approvals
            </Link>
          </>
        ) : inspectSource && source ? (
          <>
            <Fields
              items={[
                ['Source ID', <code>{source.id}</code>],
                ['Origin tool', <code>{source.tool}</code>],
                ['Integrity', formatCode(source.integrity)],
                ['Reported since', <time dateTime={source.since}>{source.since}</time>],
                ['Context state', source.dismissed ? 'Dismissed' : 'Active'],
              ]}
            />
            <details className="cr-security-details">
              <summary>Handle metadata</summary>
              <p className="cr-small">
                The Control Room API does not expose vault handles, entity types, confidentiality or
                allowed sinks. The source ID identifies a taint origin.
              </p>
            </details>
          </>
        ) : (
          <Fields
            items={[
              ['Session', <code>{session.id}</code>],
              ['Integrity context', integrity],
              ['Active sources', activeSources.length],
            ]}
          />
        )}
      </section>
    </div>
  );
}
