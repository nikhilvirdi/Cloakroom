import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { CONTROL_ROOM_PATH } from '@/config/links';
import { formatCode, sinkLabel, statusLabel } from './activityLabels';
import type { ApprovalBinding, ApprovalReview, PendingApproval, TimelineEntry } from './api';
import { useControlRoom } from './connection';
import { queueLabel, type QueueRecord } from './useApprovalQueue';

const REASONS: Record<string, string> = {
  UNTRUSTED_TO_REVERSIBLE_WRITE:
    'This write follows untrusted session input and needs operator authorization.',
  R4_REQUIRES_APPROVAL: 'This tool can cause an irreversible external effect.',
  R3_REQUIRES_APPROVAL:
    'This tool changes state. Recovery depends on its declared inverse operation.',
  DEFAULT_REQUIRE_APPROVAL: 'The current policy requires an operator decision for this call.',
};

const WARNINGS: Record<string, string> = {
  UNKNOWN_DOMAIN: 'The destination is outside the configured trusted contacts.',
  HOMOGLYPH_WARNING: 'The destination contains characters that can resemble another address.',
};

function PayloadText({ text, label }: { text: string; label: string }) {
  // Keep the backend's escaping and exact text, including numeric precision.
  const pieces = text.split(/("(?:\\[\s\S]|[^"\\])*")/g);
  return (
    <pre className="cr-code cr-approval-code" tabIndex={0} aria-label={label}>
      {pieces.map((piece, index) =>
        index % 2 && /^\s*:/.test(pieces[index + 1] ?? '') ? (
          <span className="cr-payload-key" key={index}>
            {piece}
          </span>
        ) : (
          piece
        ),
      )}
    </pre>
  );
}

function DetailList({ values }: { values: readonly string[] }) {
  return (
    <ul className="cr-approval-values">
      {values.map((value, index) => (
        <li key={index}>{value}</li>
      ))}
    </ul>
  );
}

type LedgerView = { entry: TimelineEntry; cloakedArguments: string | null };

export function ApprovalInspector({
  record,
  now,
  synchronized,
  busy,
  inBatch,
  batchFull,
  onRefresh,
  onBatch,
  onDecision,
}: {
  record: QueueRecord;
  now: number;
  synchronized: boolean;
  busy: boolean;
  inBatch: boolean;
  batchFull: boolean;
  onRefresh: () => void;
  onBatch: (approval: PendingApproval) => void;
  onDecision: (binding: ApprovalBinding, approved: boolean) => void;
}) {
  const { client } = useControlRoom();
  const [review, setReview] = useState<ApprovalReview | null>(null);
  const [ledger, setLedger] = useState<LedgerView | null>(null);
  const [loading, setLoading] = useState<'review' | 'ledger'>();
  const [error, setError] = useState('');
  const request = useRef<AbortController>(null);
  const { approval } = record;
  const active =
    record.pending &&
    Date.parse(approval.expiresAt) > now &&
    (!ledger || ledger.entry.status === 'AWAITING_APPROVAL');
  const eligible = approval.batchable && approval.effect === 'R2';
  const stage =
    ledger?.entry.status === 'APPROVED'
      ? 1
      : ledger && ledger.entry.status !== 'AWAITING_APPROVAL' && ledger.entry.status !== 'RESERVED'
        ? 2
        : record.submitted !== undefined
          ? 1
          : active
            ? 0
            : -1;

  useEffect(() => () => request.current?.abort(), []);

  async function load(kind: 'review' | 'ledger') {
    if (!synchronized || request.current) return;
    if (kind === 'review' && (!active || Date.parse(approval.expiresAt) <= Date.now())) {
      onRefresh();
      return;
    }
    const operation = new AbortController();
    const signal = AbortSignal.any([operation.signal, AbortSignal.timeout(6000)]);
    request.current = operation;
    setLoading(kind);
    setError('');
    try {
      if (kind === 'review') {
        const result = await client.reviewApproval(approval.id, signal);
        signal.throwIfAborted();
        if (
          result?.approval.hash === approval.hash &&
          Date.parse(result.approval.expiresAt) > Date.now()
        ) {
          setReview(result);
        } else {
          setReview(null);
          setError('This approval changed or left the queue. Review the latest request.');
          onRefresh();
        }
      } else {
        const result = await client.approvalLedger(approval.id, active, signal);
        signal.throwIfAborted();
        if (
          result.entry.tool !== approval.tool ||
          result.entry.session !== approval.session ||
          result.entry.transaction !== approval.transaction
        ) {
          setError('The ledger response does not match this approval.');
        } else {
          setLedger(result);
          if (result.entry.status !== 'AWAITING_APPROVAL') {
            setReview(null);
            if (record.pending) onRefresh();
          }
        }
      }
    } catch {
      if (!operation.signal.aborted) setError('Could not load the requested details.');
    } finally {
      request.current = null;
      if (!operation.signal.aborted) setLoading(undefined);
    }
  }

  const reviewed = active && synchronized ? review : null;
  const status = queueLabel(record, now);

  return (
    <div className="cr-inspector-content cr-expand">
      <section className="cr-inspector-section">
        <div className="cr-section-heading">
          <h3>Authorization state</h3>
          <span
            key={status}
            className="cr-state cr-status-change"
            data-status={active ? 'AWAITING_APPROVAL' : undefined}
          >
            {status}
          </span>
        </div>
        <ol className="cr-checkpoints cr-approval-stages" aria-label="Observed approval lifecycle">
          {['Awaiting authorization', 'Decision', 'Ledger outcome'].map((label, index) => (
            <li key={label} aria-current={stage === index ? 'step' : undefined}>
              <span
                key={stage === index ? ledger?.entry.seq : undefined}
                className="cr-checkpoint-marker"
                aria-hidden="true"
              />
              <span>{label}</span>
            </li>
          ))}
        </ol>
        {record.submitted !== undefined ? (
          <p className="cr-small">
            The authorization endpoint accepted your decision. Check the ledger for the resulting
            execution state.
          </p>
        ) : null}
        {ledger ? (
          <p className="cr-small">
            Ledger checkpoint #{ledger.entry.seq}.{' '}
            <strong className="cr-state" data-status={ledger.entry.status}>
              {statusLabel(ledger.entry.status)}.
            </strong>{' '}
            <Link
              className="cr-approval-link"
              to={CONTROL_ROOM_PATH}
              state={{ entryId: ledger.entry.id }}
            >
              Open in Activity
            </Link>
          </p>
        ) : !active ? (
          <Link className="cr-approval-link" to={CONTROL_ROOM_PATH}>
            Open Activity
          </Link>
        ) : null}
      </section>

      <section className="cr-inspector-section">
        <h3>Request context</h3>
        <dl className="cr-ledger">
          <div>
            <dt>Reversibility</dt>
            <dd>{approval.effect}</dd>
          </div>
          <div>
            <dt>Sink</dt>
            <dd>{sinkLabel(approval.sink)}</dd>
          </div>
          <div>
            <dt>Destination</dt>
            <dd>
              {approval.destinations.length ? (
                <DetailList values={approval.destinations} />
              ) : (
                'None reported'
              )}
            </dd>
          </div>
          <div>
            <dt>Session ID</dt>
            <dd>
              <code>{approval.session}</code>
            </dd>
          </div>
          <div>
            <dt>Transaction ID</dt>
            <dd>
              <code>{approval.transaction}</code>
            </dd>
          </div>
          <div>
            <dt>Approval ID</dt>
            <dd>
              <code>{approval.id}</code>
            </dd>
          </div>
          <div>
            <dt>Expires</dt>
            <dd>
              <time dateTime={approval.expiresAt}>
                {new Date(approval.expiresAt).toLocaleString()}
              </time>
            </dd>
          </div>
        </dl>
      </section>

      <section className="cr-inspector-section">
        <h3>Policy review</h3>
        <p className="cr-small">Human authorization required.</p>
        {approval.reason ? (
          <p className="cr-small">
            {Object.hasOwn(REASONS, approval.reason)
              ? REASONS[approval.reason]
              : formatCode(approval.reason)}
          </p>
        ) : null}
        {approval.reason ? (
          <p className="cr-small">
            Reason code <code>{approval.reason}</code>
          </p>
        ) : null}
        {approval.flags.length ? (
          <ul className="cr-approval-warnings">
            {approval.flags.map((warning) => (
              <li key={warning}>
                {Object.hasOwn(WARNINGS, warning) ? WARNINGS[warning] : formatCode(warning)}
              </li>
            ))}
          </ul>
        ) : null}
        {approval.lineage.length ? (
          <details className="cr-details">
            <summary>Taint lineage ({approval.lineage.length})</summary>
            <DetailList values={approval.lineage} />
          </details>
        ) : null}
      </section>

      <section className="cr-inspector-section">
        <h3>{active ? 'Review exact payload' : 'Execution record'}</h3>
        <div className="cr-inspector-actions">
          {active && !reviewed ? (
            <button
              className="cr-button"
              type="button"
              disabled={!synchronized || !!loading || busy}
              onClick={() => void load('review')}
            >
              {loading === 'review' ? 'Loading review…' : 'Open hydrated preview'}
            </button>
          ) : null}
          {active && reviewed ? (
            <button
              className="cr-button"
              type="button"
              onClick={() => {
                setReview(null);
                setLedger(null);
              }}
            >
              Hide preview
            </button>
          ) : null}
          {!active || reviewed ? (
            <button
              className="cr-button"
              type="button"
              disabled={!synchronized || !!loading || busy}
              onClick={() => void load('ledger')}
            >
              {loading === 'ledger'
                ? 'Reading ledger…'
                : active
                  ? 'Load cloaked arguments'
                  : 'Check ledger outcome'}
            </button>
          ) : null}
        </div>
        {error ? (
          <p role="alert" className="cr-error">
            {error}
          </p>
        ) : null}
        {reviewed ? (
          <div className="cr-approval-preview cr-expand">
            <details open className="cr-details">
              <summary>Hydrated arguments for local review</summary>
              <PayloadText text={reviewed.preview} label="Hydrated arguments" />
            </details>
            {ledger?.cloakedArguments !== null && ledger?.cloakedArguments !== undefined ? (
              <details open className="cr-details">
                <summary>Cloaked arguments from the ledger</summary>
                <PayloadText text={ledger.cloakedArguments} label="Cloaked arguments" />
              </details>
            ) : null}
            <details className="cr-details">
              <summary>Authorization binding</summary>
              <dl className="cr-ledger">
                <div>
                  <dt>Approval ID</dt>
                  <dd>
                    <code>{reviewed.approval.id}</code>
                  </dd>
                </div>
                <div>
                  <dt>Payload hash</dt>
                  <dd>
                    <code>{reviewed.approval.hash}</code>
                  </dd>
                </div>
              </dl>
            </details>
          </div>
        ) : active ? (
          <p className="cr-small">
            Open the exact hydrated preview before authorizing or denying the request.
          </p>
        ) : null}
      </section>

      {active ? (
        <div className="cr-approval-decisions">
          <button
            className="cr-button"
            type="button"
            disabled={!reviewed || busy || !!loading}
            onClick={() => reviewed && onDecision(reviewed.approval, false)}
          >
            Deny
          </button>
          <button
            className="cr-button cr-primary"
            type="button"
            disabled={!reviewed || busy || !!loading}
            onClick={() => reviewed && onDecision(reviewed.approval, true)}
          >
            Approve
          </button>
          {eligible ? (
            <button
              className="cr-button"
              type="button"
              disabled={busy || (!inBatch && (!reviewed || batchFull || !!loading))}
              onClick={() => onBatch(reviewed ? reviewed.approval : approval)}
            >
              {inBatch ? 'Remove from batch' : 'Add reviewed request to batch'}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
