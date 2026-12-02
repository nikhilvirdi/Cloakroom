import { useEffect, useRef, useState } from 'react';
import type { ApprovalContext, PayloadView, TaintSession, TimelineEntry, UndoResult } from './api';
import { useControlRoom } from './connection';

import { CHECKPOINTS, formatCode, sinkLabel, STATES } from './activityLabels';

function CopyField({ label, value }: { label: string; value: string }) {
  const [feedback, setFeedback] = useState<'copied' | 'failed'>();

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setFeedback('copied');
    } catch {
      setFeedback('failed');
    }
  }

  return (
    <div>
      <dt>{label}</dt>
      <dd className="cr-copy-field">
        <code>{value}</code>
        <button
          type="button"
          className="cr-copy"
          aria-label={`Copy ${label.toLowerCase()}`}
          onClick={() => void copy()}
        >
          {feedback === 'copied' ? 'Copied' : feedback === 'failed' ? 'Retry' : 'Copy'}
        </button>
        <span className="sr-only" role="status">
          {feedback === 'copied'
            ? `${label} copied.`
            : feedback === 'failed'
              ? `Could not copy ${label.toLowerCase()}. You can select the value to copy it.`
              : ''}
        </span>
      </dd>
    </div>
  );
}

function EntryPayload({
  entry,
  onCheckpoint,
}: {
  entry: TimelineEntry;
  onCheckpoint: (entry: TimelineEntry) => void;
}) {
  const { client } = useControlRoom();
  const request = useRef<AbortController>(null);
  const [view, setView] = useState<PayloadView | null>(null);
  const [approvals, setApprovals] = useState<ApprovalContext[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => () => request.current?.abort(), []);

  async function load(mode: 'cloaked' | 'local' | 'approval') {
    if (request.current) return;
    const operation = new AbortController();
    const signal = AbortSignal.any([operation.signal, AbortSignal.timeout(6000)]);
    request.current = operation;
    setBusy(true);
    setError('');
    setView(null);
    setApprovals([]);
    try {
      if (mode === 'approval') {
        const result = await client.approvals(entry, signal);
        signal.throwIfAborted();
        if (result.length) setApprovals(result);
        else setError('No approvals are pending for this session, transaction and tool.');
      } else {
        const result = await client.payload(entry, mode === 'local', signal);
        signal.throwIfAborted();
        setView(result);
        if (result.entry.seq > entry.seq) onCheckpoint(result.entry);
      }
    } catch {
      if (!operation.signal.aborted) setError('The selected details are unavailable. Try again.');
    } finally {
      request.current = null;
      if (!operation.signal.aborted) setBusy(false);
    }
  }

  return (
    <section className="cr-inspector-section">
      <h3>Payload</h3>
      <div className="cr-inspector-actions">
        <button
          className="cr-button"
          type="button"
          disabled={busy}
          onClick={() => void load('cloaked')}
        >
          Load cloaked payload
        </button>
        {entry.status === 'AWAITING_APPROVAL' ? (
          <button
            className="cr-button"
            type="button"
            disabled={busy}
            onClick={() => void load('approval')}
          >
            View pending approvals
          </button>
        ) : null}
        {view?.available && view.revealed === undefined ? (
          <button
            className="cr-button"
            type="button"
            disabled={busy}
            onClick={() => void load('local')}
          >
            Reveal local values
          </button>
        ) : null}
        {view || approvals.length ? (
          <button
            className="cr-button"
            type="button"
            onClick={() => {
              setView(null);
              setApprovals([]);
            }}
          >
            Hide payload
          </button>
        ) : null}
      </div>
      {busy ? (
        <p role="status" className="cr-small">
          Loading protected details…
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="cr-error">
          {error}
        </p>
      ) : null}
      {view ? (
        <div className="cr-expand">
          <p className="cr-small">
            {!view.available
              ? 'This daemon has no local reveal provider.'
              : view.revealed === undefined
                ? 'Showing cloaked values.'
                : `${view.revealed} revealed. ${view.withheld ?? 0} withheld by the daemon.`}
          </p>
          {view.entry.seq !== entry.seq ? (
            <p className="cr-small">Payload from latest checkpoint #{view.entry.seq}.</p>
          ) : null}
          <h4>Arguments</h4>
          <pre className="cr-code" tabIndex={0} aria-label="Tool arguments">
            {view.arguments || 'No arguments recorded.'}
          </pre>
          <h4>Result</h4>
          <pre className="cr-code" tabIndex={0} aria-label="Tool result">
            {view.result || 'No result recorded.'}
          </pre>
        </div>
      ) : null}
      {approvals.length ? (
        <div className="cr-expand">
          <p className="cr-small">Pending approvals for this session, transaction and tool.</p>
          {approvals.map((approval) => (
            <details
              key={approval.id}
              className="cr-details"
              open={approvals.length === 1 ? true : undefined}
            >
              <summary>
                Approval <code>{approval.id}</code>
              </summary>
              {approval.reason ? <p className="cr-small">{formatCode(approval.reason)}</p> : null}
              {approval.destinationFlags.length ? (
                <p className="cr-small">{approval.destinationFlags.map(formatCode).join(', ')}</p>
              ) : null}
              <p className="cr-small">
                Expires{' '}
                <time dateTime={approval.expiresAt}>
                  {new Date(approval.expiresAt).toLocaleString()}
                </time>
              </p>
              <h4>Operator preview</h4>
              <pre className="cr-code" tabIndex={0} aria-label="Operator preview">
                {approval.preview}
              </pre>
              {approval.taintLineage.length ? (
                <Lineage title="Approval taint lineage" ids={approval.taintLineage} />
              ) : null}
            </details>
          ))}
        </div>
      ) : null}
    </section>
  );
}

function EntryUndo({ entry, onUndone }: { entry: TimelineEntry; onUndone: () => void }) {
  const { client } = useControlRoom();
  const request = useRef<AbortController>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<UndoResult | null>(null);

  useEffect(() => () => request.current?.abort(), []);

  async function undo() {
    if (request.current) return;
    const operation = new AbortController();
    request.current = operation;
    setBusy(true);
    setError('');
    try {
      const outcome = await client.undo(
        entry.transaction,
        AbortSignal.any([operation.signal, AbortSignal.timeout(30000)]),
      );
      if (operation.signal.aborted) return;
      setResult(outcome);
      setConfirming(false);
      onUndone();
    } catch {
      if (!operation.signal.aborted) {
        setError(
          'The undo outcome could not be confirmed. Check the refreshed ledger before retrying.',
        );
        onUndone();
      }
    } finally {
      request.current = null;
      if (!operation.signal.aborted) setBusy(false);
    }
  }

  const done = result?.status === 'COMPENSATED' || result?.status === 'NOTHING_TO_UNDO';

  return (
    <section className="cr-inspector-section">
      <h3>Undo</h3>
      <p className="cr-small">
        Restores every committed, snapshot-backed change in this transaction from its saved
        snapshot, newest first. Kernel checks each snapshot first and never overwrites a later edit.
        A sent email cannot be unsent.
      </p>
      <div className="cr-inspector-actions">
        {confirming ? (
          <>
            <button
              className="cr-button cr-primary"
              type="button"
              disabled={busy}
              onClick={() => void undo()}
            >
              {busy ? 'Undoing…' : 'Confirm undo'}
            </button>
            <button
              className="cr-button"
              type="button"
              disabled={busy}
              onClick={() => setConfirming(false)}
            >
              Cancel
            </button>
          </>
        ) : (
          <button
            className="cr-button"
            type="button"
            disabled={busy || done}
            onClick={() => {
              setResult(null);
              setError('');
              setConfirming(true);
            }}
          >
            Undo transaction
          </button>
        )}
      </div>
      {error ? (
        <p role="alert" className="cr-error">
          {error}
        </p>
      ) : null}
      {result ? (
        <div className="cr-expand" role="status">
          {result.status === 'COMPENSATED' ? (
            <p className="cr-small">
              Undone. Restored {result.restored} record{result.restored === 1 ? '' : 's'} and
              verified each one.
            </p>
          ) : null}
          {result.status === 'NOTHING_TO_UNDO' ? (
            <p className="cr-small">Nothing left to undo in this transaction.</p>
          ) : null}
          {result.status === 'CONFLICT_STALE_STATE' ? (
            <>
              <p className="cr-notice">
                Undo stopped. The files changed after this request, so nothing was restored.
              </p>
              {result.diff ? (
                <pre className="cr-code" tabIndex={0} aria-label="Conflicting changes">
                  {result.diff}
                </pre>
              ) : null}
            </>
          ) : null}
          {result.status === 'COMPENSATION_FAILED' ? (
            <p className="cr-error" role="alert">
              Undo failed after restoring {result.restored} record{result.restored === 1 ? '' : 's'}
              . Check the ledger before retrying.
            </p>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

function Lineage({ title, ids }: { title: string; ids: string[] }) {
  return (
    <div className="cr-lineage">
      <span>{title}</span>
      {ids.length ? (
        <ul>
          {ids.map((id, index) => (
            <li key={index}>
              <code>{id}</code>
            </li>
          ))}
        </ul>
      ) : (
        <span>None recorded</span>
      )}
    </div>
  );
}

export function ActivityInspector({
  entry,
  onCheckpoint,
  onUndone,
  session,
  stale,
}: {
  entry: TimelineEntry | undefined;
  onCheckpoint: (entry: TimelineEntry) => void;
  onUndone: () => void;
  session: TaintSession | undefined;
  stale: boolean;
}) {
  if (!entry) {
    return (
      <>
        <p className="cr-empty">Select a ledger entry to inspect its recorded state and payload.</p>
      </>
    );
  }

  const state = STATES[entry.status];
  return (
    <div className="cr-inspector-content cr-expand">
      <section className="cr-inspector-section">
        <div className="cr-section-heading">
          <h3>Recorded checkpoint</h3>
          <span key={entry.status} className="cr-state cr-status-change" data-status={entry.status}>
            {state.label}
          </span>
        </div>
        <ol className="cr-checkpoints" aria-label="Pipeline checkpoints">
          {CHECKPOINTS.map((label, index) => (
            <li key={label} aria-current={index === state.checkpoint ? 'step' : undefined}>
              <span
                key={index === state.checkpoint ? entry.seq : undefined}
                className="cr-checkpoint-marker"
                aria-hidden="true"
              />
              <span>{label}</span>
            </li>
          ))}
        </ol>
        <p key={entry.seq} className="cr-small cr-expand">
          {state.detail}
        </p>
      </section>
      <section className="cr-inspector-section">
        <h3>Ledger record</h3>
        <dl className="cr-ledger">
          <div>
            <dt>Sequence</dt>
            <dd>#{entry.seq}</dd>
          </div>
          <div>
            <dt>Effect / sink</dt>
            <dd>
              {entry.effect} / {sinkLabel(entry.sink)}
            </dd>
          </div>
          <CopyField key={entry.id} label="Entry ID" value={entry.id} />
          <CopyField label="Session ID" value={entry.session} />
          <CopyField label="Transaction ID" value={entry.transaction} />
          {entry.payloadHash ? (
            <CopyField
              key={entry.payloadHash}
              label="Payload hash prefix"
              value={entry.payloadHash}
            />
          ) : null}
          {entry.undoable ? (
            <div>
              <dt>Recovery</dt>
              <dd>Snapshot-backed R2 entry</dd>
            </div>
          ) : null}
        </dl>
      </section>
      <section className="cr-inspector-section">
        <h3>Taint lineage</h3>
        <Lineage title="Incoming" ids={entry.taintIn} />
        <Lineage title="Outgoing" ids={entry.taintOut} />
        {session ? (
          <details className="cr-details">
            <summary>Tracked session sources ({session.sources.length})</summary>
            <ul className="cr-source-list">
              {session.sources.map((source) => (
                <li key={source.id}>
                  <div>
                    {source.tool}{' '}
                    <span>{source.dismissed ? 'Dismissed' : formatCode(source.integrity)}</span>
                  </div>
                  <code>{source.id}</code>
                </li>
              ))}
            </ul>
            {!session.sources.length ? (
              <p className="cr-small">No sources tracked for this session.</p>
            ) : null}
          </details>
        ) : null}
      </section>
      {entry.undoable && !stale ? (
        <EntryUndo key={entry.id} entry={entry} onUndone={onUndone} />
      ) : null}
      {stale ? (
        <p className="cr-small">Refresh the ledger before opening protected details.</p>
      ) : (
        <EntryPayload entry={entry} onCheckpoint={onCheckpoint} />
      )}
    </div>
  );
}
