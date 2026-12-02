import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useOutletContext } from 'react-router';
import { ApprovalInspector } from './ApprovalInspector';
import { sinkLabel } from './activityLabels';
import { ControlRoomError, type ApprovalBinding, type PendingApproval } from './api';
import { useControlRoom } from './connection';
import { queueLabel, useApprovalQueue } from './useApprovalQueue';
import './approvals.css';

const BATCH_LIMIT = 50;

function eligible(approval: PendingApproval) {
  return approval.batchable && approval.effect === 'R2';
}

function matchesBinding(
  binding: ApprovalBinding,
  approval: PendingApproval | undefined,
  now: number,
) {
  return (
    !!approval &&
    approval.id === binding.id &&
    approval.hash === binding.hash &&
    Date.parse(approval.expiresAt) > now
  );
}

export function ApprovalsPage() {
  const { auth } = useControlRoom();
  return <ApprovalsWorkspace key={auth === 'ready' ? 'ready' : 'signed-out'} />;
}

function ApprovalsWorkspace() {
  const { auth, client, stream } = useControlRoom();
  const access = useOutletContext<ReactNode>();
  const queue = useApprovalQueue();
  const [tool, setTool] = useState('');
  const [session, setSession] = useState('');
  const [state, setState] = useState('');
  const [selectedId, setSelectedId] = useState<string>();
  const [batch, setBatch] = useState<PendingApproval[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessage] = useState('');
  const [failed, setFailed] = useState(false);
  const request = useRef<AbortController>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => () => request.current?.abort(), []);

  const ready = auth === 'ready';
  const synchronized = ready && stream === 'live' && queue.checked && !queue.stale;
  const pending = queue.records.filter((row) => row.pending).map((row) => row.approval);
  const pendingById = new Map(pending.map((approval) => [approval.id, approval]));
  const batchReady =
    synchronized &&
    batch.length > 0 &&
    batch.every((approval) => matchesBinding(approval, pendingById.get(approval.id), queue.at));
  const sessions = new Set(queue.records.map((row) => row.approval.session));
  if (session) sessions.add(session);
  const selected = queue.records.find((row) => row.approval.id === selectedId);
  const query = tool.trim().toLowerCase();
  const visible = queue.records.filter(
    (row) =>
      (!query || row.approval.tool.toLowerCase().includes(query)) &&
      (!session || row.approval.session === session) &&
      (!state || queueLabel(row, queue.at) === state),
  );
  const activeCount = pending.filter(
    (approval) => Date.parse(approval.expiresAt) > queue.at,
  ).length;

  function select(id: string) {
    setSelectedId(id);
    if (window.matchMedia('(max-width: 959px)').matches) heading.current?.focus();
  }

  function toggleBatch(approval: PendingApproval) {
    setBatch((previous) => {
      if (previous.some((item) => item.id === approval.id))
        return previous.filter((item) => item.id !== approval.id);
      if (
        !synchronized ||
        !eligible(approval) ||
        previous.length >= BATCH_LIMIT ||
        !matchesBinding(approval, pendingById.get(approval.id), Date.now())
      )
        return previous;
      return [...previous, approval];
    });
  }

  async function decide(bindings: readonly ApprovalBinding[], approved: boolean, asBatch: boolean) {
    if (!synchronized || request.current || !bindings.length || (asBatch && !batchReady)) return;
    const operation = new AbortController();
    request.current = operation;
    setSubmitting(true);
    setMessage(asBatch ? 'Rechecking the reviewed batch…' : 'Rechecking the reviewed request…');
    setFailed(false);
    try {
      const latest = await client.pendingApprovals(
        AbortSignal.any([operation.signal, AbortSignal.timeout(6000)]),
      );
      const fresh = new Map(latest.map((approval) => [approval.id, approval]));
      const now = Date.now();
      const valid = bindings.every((binding) => {
        const approval = fresh.get(binding.id);
        return (
          matchesBinding(binding, approval, now) && (!asBatch || (!!approval && eligible(approval)))
        );
      });
      if (!valid) throw new ControlRoomError(409);
      setMessage(approved ? 'Submitting authorization…' : 'Submitting denial…');
      const signal = AbortSignal.any([operation.signal, AbortSignal.timeout(6000)]);
      if (asBatch) await client.decideApprovalBatch(bindings, approved, signal);
      else {
        const binding = bindings[0];
        if (!binding) return;
        await client.decideApproval(binding, approved, signal);
      }
      signal.throwIfAborted();
      queue.recordDecision(bindings, approved);
      const ids = new Set(bindings.map((binding) => binding.id));
      setBatch((previous) => previous.filter((approval) => !ids.has(approval.id)));
      setMessage(
        approved
          ? 'Authorization submitted. Check the ledger for the execution outcome.'
          : 'Denial submitted. Check the ledger to confirm the request state.',
      );
      heading.current?.focus({ preventScroll: true });
    } catch (error) {
      if (!operation.signal.aborted) {
        setFailed(true);
        setMessage(
          error instanceof ControlRoomError && error.status === 409
            ? 'The request changed, expired, or was resolved elsewhere. The queue is being refreshed.'
            : 'Could not confirm this decision. Check the refreshed queue or ledger before retrying.',
        );
      }
    } finally {
      request.current = null;
      if (!operation.signal.aborted) {
        setSubmitting(false);
        queue.refresh();
      }
    }
  }

  return (
    <>
      <section className="cr-intro" aria-labelledby="approvals-heading">
        <div>
          <h1 id="approvals-heading">Approvals</h1>
          <p>Review the exact arguments before authorizing a tool request.</p>
        </div>
        <dl className="cr-runtime cr-approval-runtime">
          <div>
            <dt>Awaiting authorization</dt>
            <dd>{synchronized ? activeCount : 'Unavailable'}</dd>
          </div>
          <div>
            <dt>Queue</dt>
            <dd>{synchronized ? 'In sync' : ready ? 'Waiting for sync' : 'Signed out'}</dd>
          </div>
        </dl>
      </section>
      {access}
      <div className="cr-workspace">
        <section className="cr-feed" aria-labelledby="approval-queue-heading">
          <div className="cr-section-heading">
            <div>
              <h2 id="approval-queue-heading">Approval queue</h2>
              <p className="cr-small">Pending requests and changes observed during this visit.</p>
            </div>
            <button className="cr-button" type="button" disabled={!ready} onClick={queue.refresh}>
              Refresh
            </button>
          </div>
          <div className="cr-filters cr-approval-filters" aria-label="Approval filters">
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
              <span id="cr-approval-session">Session</span>
              <select
                aria-labelledby="cr-approval-session"
                value={session}
                onChange={(event) => setSession(event.currentTarget.value)}
              >
                <option value="">All sessions</option>
                {[...sessions].map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span id="cr-approval-state">Authorization state</span>
              <select
                aria-labelledby="cr-approval-state"
                value={state}
                onChange={(event) => setState(event.currentTarget.value)}
              >
                <option value="">All states</option>
                {[
                  'Awaiting authorization',
                  'Window ended',
                  'Approval submitted',
                  'Denial submitted',
                  'No longer pending',
                ].map((label) => (
                  <option key={label}>{label}</option>
                ))}
              </select>
            </label>
          </div>
          {ready && !synchronized ? (
            <p className="cr-notice" role="status">
              {queue.stale || stream === 'reconnecting'
                ? 'Queue sync is interrupted. Decisions are paused.'
                : 'Synchronizing with the local approval queue…'}
            </p>
          ) : null}
          {visible.length ? (
            <ul className="cr-feed-list" aria-label="Approval requests">
              {visible.map((row) => {
                const { approval } = row;
                const status = queueLabel(row, queue.at);
                return (
                  <li key={approval.id} data-fresh={queue.fresh.has(approval.id)}>
                    <button
                      type="button"
                      className="cr-feed-row cr-approval-row"
                      aria-pressed={selectedId === approval.id}
                      aria-controls="cr-approval-inspector"
                      onClick={() => select(approval.id)}
                    >
                      <span className="cr-feed-tool">
                        <span>{approval.tool}</span>
                        <small>
                          {approval.effect} / {sinkLabel(approval.sink)}
                        </small>
                        <small>Session {approval.session}</small>
                        {approval.destinations.length ? (
                          <small>{approval.destinations.join(', ')}</small>
                        ) : null}
                      </span>
                      <span key={status} className="cr-approval-row-state cr-status-change">
                        <span
                          className="cr-state"
                          data-status={row.pending ? 'AWAITING_APPROVAL' : undefined}
                        >
                          {status}
                        </span>
                        {row.pending ? (
                          <small>
                            Expires{' '}
                            <time dateTime={approval.expiresAt}>
                              {new Date(approval.expiresAt).toLocaleTimeString()}
                            </time>
                          </small>
                        ) : null}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="cr-empty">
              {!ready
                ? 'Sign in to read the local approval queue.'
                : !queue.checked
                  ? 'Waiting for the approval queue.'
                  : queue.records.length
                    ? 'No requests match these filters.'
                    : 'No pending approvals.'}
            </p>
          )}

          {batch.length ? (
            <section className="cr-approval-batch" aria-labelledby="cr-batch-heading">
              <h2 id="cr-batch-heading">Reviewed batch</h2>
              <p className="cr-small">Each listed R2 request is included in the same decision.</p>
              <ul>
                {batch.map((approval) => {
                  const valid = matchesBinding(approval, pendingById.get(approval.id), queue.at);
                  return (
                    <li key={approval.id}>
                      <div>
                        <strong>{approval.tool}</strong>
                        <small>Session {approval.session}</small>
                        <small>Approval {approval.id}</small>
                        {!valid ? (
                          <small className="cr-approval-warning">No longer eligible</small>
                        ) : null}
                      </div>
                      <button
                        className="cr-button"
                        type="button"
                        disabled={submitting}
                        aria-label={`Remove ${approval.tool} approval ${approval.id} from batch`}
                        onClick={() => toggleBatch(approval)}
                      >
                        Remove
                      </button>
                    </li>
                  );
                })}
              </ul>
              {!batchReady ? (
                <p className="cr-small">
                  The entire batch must be current. Remove any ineligible requests before
                  proceeding.
                </p>
              ) : null}
              <div className="cr-inspector-actions">
                <button
                  className="cr-button"
                  type="button"
                  disabled={!batchReady || submitting}
                  onClick={() => void decide(batch, false, true)}
                >
                  Deny batch ({batch.length})
                </button>
                <button
                  className="cr-button cr-primary"
                  type="button"
                  disabled={!batchReady || submitting}
                  onClick={() => void decide(batch, true, true)}
                >
                  Approve batch ({batch.length})
                </button>
              </div>
            </section>
          ) : null}
        </section>

        <section
          id="cr-approval-inspector"
          className="cr-inspector"
          aria-label="Approval inspector"
        >
          {selected ? <p className="cr-eyebrow">Approval inspector</p> : null}
          <h2 ref={heading} tabIndex={-1} className={selected ? 'cr-tool-title' : undefined}>
            {selected?.approval.tool ?? 'Approval inspector'}
          </h2>
          <div role="status" className={failed ? 'cr-error' : 'cr-small'}>
            {message}
          </div>
          {selected ? (
            <ApprovalInspector
              key={[
                selected.approval.id,
                selected.approval.hash,
                synchronized,
                selected.pending,
                Date.parse(selected.approval.expiresAt) > queue.at,
              ].join(':')}
              record={selected}
              now={queue.at}
              synchronized={synchronized}
              busy={submitting}
              inBatch={batch.some((item) => item.id === selectedId)}
              batchFull={batch.length >= BATCH_LIMIT}
              onRefresh={queue.refresh}
              onBatch={toggleBatch}
              onDecision={(binding, approved) => void decide([binding], approved, false)}
            />
          ) : (
            <p className="cr-empty">
              Select a request to inspect its policy context and authorization binding.
            </p>
          )}
        </section>
      </div>
    </>
  );
}
