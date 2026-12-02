import { useRef, useState, type ReactNode } from 'react';
import { useOutletContext } from 'react-router';
import { useControlRoom } from './connection';
import { REVERSIBILITY_CLASSES, WAL_STATUSES, type TimelineEntry } from './api';
import { ActivityInspector } from './ActivityInspector';
import { sinkLabel, statusLabel } from './activityLabels';
import { useActivityData } from './useActivityData';
import { WorkspaceTabs } from './WorkspaceTabs';
import { ACTIVITY_VIEWS, useWorkspaceView } from './workspaceViews';

const PAGE_SIZE = 50;
const MAX_ROWS = 500;

const VIEW_TEXT = {
  'live-execution': {
    title: 'Execution feed',
    detail: 'Latest recorded state per request, newest first.',
    empty: 'No tool requests are recorded yet.',
  },
  transactions: {
    title: 'Transactions',
    detail: 'Loaded requests grouped by transaction ID, with the most recent groups first.',
    empty: 'No transactions in the loaded ledger records.',
  },
  recovery: {
    title: 'Recovery',
    detail: 'Requests flagged as undoable by Kernel and recorded compensation outcomes.',
    empty: 'No undoable requests or recorded compensation outcomes in the loaded ledger.',
  },
};

function isRecoveryEntry(entry: TimelineEntry) {
  return (
    entry.undoable ||
    entry.status === 'COMPENSATED' ||
    entry.status === 'COMPENSATION_CONFLICT' ||
    entry.status === 'COMPENSATION_FAILED'
  );
}

export function ActivityPage() {
  const { auth } = useControlRoom();
  return <ActivityWorkspace key={auth === 'ready' ? 'ready' : 'signed-out'} />;
}

function ActivityWorkspace() {
  const { auth } = useControlRoom();
  const ready = auth === 'ready';
  const access = useOutletContext<ReactNode>();
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [tool, setTool] = useState('');
  const [status, setStatus] = useState('');
  const [effect, setEffect] = useState('');
  const [sessionId, setSessionId] = useState('');
  const [manualSelection, setSelection] = useState<{
    anchor: string;
    entry: TimelineEntry;
  } | null>();
  const { view, selectView, location } = useWorkspaceView(ACTIVITY_VIEWS);
  const navigation = location.state;
  const copy = VIEW_TEXT[view];
  const inspector = useRef<HTMLHeadingElement>(null);
  const data = useActivityData(limit);
  const entries = data.entries ?? [];
  const linkedId = typeof navigation?.entryId === 'string' ? navigation.entryId : undefined;
  const linkedEntry = linkedId ? entries.find((entry) => entry.id === linkedId) : undefined;
  const selection =
    manualSelection === undefined && linkedEntry
      ? { anchor: linkedEntry.id, entry: linkedEntry }
      : manualSelection;
  const selected = selection?.entry;
  const tracked = data.taint?.sessions ?? [];
  const trackedIds = new Set(tracked.map((session) => session.id));
  const sessions = [...new Set([...trackedIds, ...entries.map((entry) => entry.session)])];
  if (sessionId && !sessions.includes(sessionId)) sessions.push(sessionId);
  const query = tool.trim().toLowerCase();
  const viewEntries = view === 'recovery' ? entries.filter(isRecoveryEntry) : entries;
  const visible = viewEntries.filter(
    (entry) =>
      (!query || entry.tool.toLowerCase().includes(query)) &&
      (!status || entry.status === status) &&
      (!effect || entry.effect === effect) &&
      (!sessionId || entry.session === sessionId),
  );
  const transactions = new Map<string, TimelineEntry[]>();
  if (view === 'transactions') {
    for (const entry of visible) {
      const group = transactions.get(entry.transaction);
      if (group) group.push(entry);
      else transactions.set(entry.transaction, [entry]);
    }
  }
  const selectionOutsideFeed = selected && !visible.some((entry) => entry.id === selected.id);
  const selectedSession = tracked.find(
    (session) => session.id === (selected?.session ?? sessionId),
  );

  function select(entry: TimelineEntry) {
    setSelection({ anchor: entry.id, entry });
    if (window.matchMedia('(max-width: 959px)').matches) inspector.current?.focus();
  }

  function renderEntry(entry: TimelineEntry) {
    return (
      <li key={entry.id} data-fresh={data.fresh.has(entry.id)}>
        <button
          className="cr-feed-row"
          type="button"
          aria-pressed={selected?.id === entry.id}
          aria-controls="cr-execution-inspector"
          onClick={() => select(entry)}
        >
          <span className="cr-seq">#{entry.seq}</span>
          <span className="cr-feed-tool">
            <span>{entry.tool}</span>
            <small>
              {entry.effect} / {sinkLabel(entry.sink)}
            </small>
          </span>
          <span
            key={entry.seq}
            className="cr-state"
            data-status={entry.status}
            data-fresh={data.fresh.has(entry.id)}
          >
            {view === 'recovery' && entry.undoable ? 'Undo eligible' : statusLabel(entry.status)}
          </span>
        </button>
      </li>
    );
  }

  return (
    <>
      <section className="cr-intro" aria-labelledby="activity-heading">
        <div>
          <h1 id="activity-heading">Activity</h1>
          <p>Follow tool requests as Kernel records them in the local ledger.</p>
        </div>
        <dl className="cr-runtime">
          <div>
            <dt>Ledger</dt>
            <dd>
              {!ready
                ? 'Offline'
                : data.ledgerStale
                  ? 'Unreachable'
                  : data.entries
                    ? 'Responding'
                    : 'Checking'}
            </dd>
          </div>
          <div>
            <dt>Tracked sessions</dt>
            <dd>{data.taintStale || !data.taint?.connected ? 'Unavailable' : tracked.length}</dd>
          </div>
          <div>
            <dt>Last ledger sync</dt>
            <dd>
              {data.updated ? (
                <time dateTime={data.updated.toISOString()}>
                  {data.updated.toLocaleTimeString()}
                </time>
              ) : (
                'Pending'
              )}
            </dd>
          </div>
        </dl>
      </section>
      {access}
      <WorkspaceTabs
        id="cr-activity"
        label="Activity views"
        views={ACTIVITY_VIEWS}
        view={view}
        onChange={selectView}
      >
        <div className="cr-workspace">
          <section aria-labelledby="feed-heading" className="cr-feed">
            <div className="cr-section-heading">
              <div>
                <h2 id="feed-heading">{copy.title}</h2>
                <p className="cr-small">{copy.detail}</p>
              </div>
              <button className="cr-button" type="button" onClick={data.refresh} disabled={!ready}>
                Refresh
              </button>
            </div>
            <div className="cr-filters" aria-label="Execution filters">
              <label>
                Tool
                <input
                  type="search"
                  placeholder="Filter by tool"
                  value={tool}
                  onChange={(event) => setTool(event.currentTarget.value)}
                />
              </label>
              <label>
                <span id="cr-state-filter-label">State</span>
                <select
                  aria-labelledby="cr-state-filter-label"
                  value={status}
                  onChange={(event) => setStatus(event.currentTarget.value)}
                >
                  <option value="">All states</option>
                  {WAL_STATUSES.map((value) => (
                    <option key={value} value={value}>
                      {statusLabel(value)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span id="cr-effect-filter-label">Reversibility</span>
                <select
                  aria-labelledby="cr-effect-filter-label"
                  value={effect}
                  onChange={(event) => setEffect(event.currentTarget.value)}
                >
                  <option value="">All classes</option>
                  {REVERSIBILITY_CLASSES.map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span id="cr-session-filter-label">Session</span>
                <select
                  aria-labelledby="cr-session-filter-label"
                  value={sessionId}
                  onChange={(event) => {
                    setSessionId(event.currentTarget.value);
                    setSelection(null);
                  }}
                >
                  <option value="">All sessions</option>
                  {sessions.map((id) => (
                    <option key={id} value={id}>
                      {id} ({trackedIds.has(id) && !data.taintStale ? 'tracked' : 'ledger'})
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {data.ledgerStale ? (
              <p className="cr-notice" role="status">
                {data.entries
                  ? 'Ledger refresh failed. Showing the last known records.'
                  : 'The ledger could not be read. Retrying while this page is visible.'}
              </p>
            ) : null}
            {data.taintStale && data.taint ? (
              <p className="cr-notice" role="status">
                Tracked session details are stale.
              </p>
            ) : null}

            {visible.length ? (
              view === 'transactions' ? (
                <ul className="cr-feed-list" aria-label="Transactions">
                  {[...transactions].map(([transaction, records]) => (
                    <li className="cr-transaction-group" key={transaction}>
                      <h3>
                        Transaction <code>{transaction}</code>
                      </h3>
                      <ul aria-label={`Records for transaction ${transaction}`}>
                        {records.map(renderEntry)}
                      </ul>
                    </li>
                  ))}
                </ul>
              ) : (
                <ul
                  className="cr-feed-list"
                  aria-label={view === 'recovery' ? 'Recovery entries' : 'Ledger entries'}
                >
                  {visible.map(renderEntry)}
                </ul>
              )
            ) : (
              <p className="cr-empty">
                {!ready
                  ? 'Connect to the local daemon to read execution records.'
                  : data.entries === null
                    ? data.ledgerStale
                      ? 'Waiting for the ledger to recover.'
                      : 'Reading the local ledger…'
                    : viewEntries.length
                      ? 'No entries match these filters.'
                      : copy.empty}
              </p>
            )}
            {entries.length === limit && limit < MAX_ROWS ? (
              <button
                className="cr-button cr-older"
                type="button"
                disabled={data.ledgerStale}
                onClick={() => setLimit((value) => Math.min(value + PAGE_SIZE, MAX_ROWS))}
              >
                Load older entries
              </button>
            ) : null}
            {entries.length === MAX_ROWS ? (
              <p className="cr-small">Showing the latest {MAX_ROWS} requests.</p>
            ) : null}
          </section>
          <section
            id="cr-execution-inspector"
            className="cr-inspector"
            aria-label="Execution inspector"
          >
            {selectionOutsideFeed ? (
              <p className="cr-small cr-selection-note">
                Selected checkpoint #{selected.seq} is outside the current feed.
              </p>
            ) : null}
            {selected ? <p className="cr-eyebrow">Execution inspector</p> : null}
            <h2 ref={inspector} tabIndex={-1} className={selected ? 'cr-tool-title' : undefined}>
              {selected?.tool ?? 'Execution inspector'}
            </h2>
            <ActivityInspector
              key={selection?.anchor}
              onCheckpoint={(entry) =>
                setSelection((current) => {
                  const anchor = selection?.anchor;
                  if (!anchor || current === null || (current && current.anchor !== anchor))
                    return current;
                  return { anchor, entry };
                })
              }
              entry={selected}
              onUndone={data.refresh}
              session={data.taintStale ? undefined : selectedSession}
              stale={data.ledgerStale}
            />
          </section>
        </div>
      </WorkspaceTabs>
    </>
  );
}
