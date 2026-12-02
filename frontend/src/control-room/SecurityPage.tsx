import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useOutletContext } from 'react-router';
import { ControlRoomError } from './api';
import { useControlRoom } from './connection';
import { SecurityProvenance } from './SecurityProvenance';
import { SecurityTrust } from './SecurityTrust';
import { SecurityTools } from './SecurityTools';
import {
  GRANT_SCOPES,
  StaleSecurityReview,
  submitSecurityAction,
  type SecurityAction,
} from './securityActions';
import { useSecurityData } from './useSecurityData';
import { WorkspaceTabs } from './WorkspaceTabs';
import { SECURITY_VIEWS, useWorkspaceView } from './workspaceViews';
import './security-workspace.css';

const CONFIRM = {
  dismiss: 'Dismiss source',
  reset: 'Reset taint context',
  grant: 'Record grant',
  pin: 'Record pin review',
};

function actionDetails(action: SecurityAction) {
  switch (action.kind) {
    case 'dismiss':
      return (
        <>
          <code>{action.source.id}</code> from <code>{action.source.tool}</code> will be removed
          from the active taint context for <code>{action.session}</code>. Other sources and ledger
          records are retained.
        </>
      );
    case 'reset':
      return (
        <>
          Clear all {action.session.sources.length} tracked sources for{' '}
          <code>{action.session.id}</code>. The agent may still retain previously received content.
          Existing grants and past executions are unaffected.
        </>
      );
    case 'grant':
      return (
        <>
          Record a {GRANT_SCOPES[action.grant.scope].toLowerCase()} grant for{' '}
          <code>{action.grant.target}</code> in <code>{action.session}</code> with a lifetime of{' '}
          {action.grant.seconds} seconds. This build records the grant without applying it to policy
          decisions.
        </>
      );
    case 'pin':
      return (
        <>
          Record review of the current low-severity drift for{' '}
          <code>
            {action.drift.server} / {action.drift.tool}
          </code>
          . Kernel increments the in-memory pin version. The saved pin and drift remain until
          re-pinned from the CLI.
        </>
      );
  }
}

export default function SecurityPage() {
  const { auth } = useControlRoom();
  return <SecurityWorkspace key={auth === 'ready' ? 'ready' : 'signed-out'} />;
}

function SecurityWorkspace() {
  const access = useOutletContext<ReactNode>();
  const { auth, stream, client } = useControlRoom();
  const data = useSecurityData();
  const { view, selectView, location } = useWorkspaceView(SECURITY_VIEWS);
  const [sessionId, setSessionId] = useState('');
  const [action, setAction] = useState<SecurityAction | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ text: string; failed?: boolean } | null>(null);
  const [reviewLocation, setReviewLocation] = useState(location.key);
  const request = useRef<AbortController>(null);
  const opener = useRef<HTMLElement | null>(null);
  const restoreFocus = useRef(false);
  const confirmHeading = useRef<HTMLHeadingElement>(null);
  const outcome = useRef<HTMLParagraphElement>(null);
  const ready = auth === 'ready';
  const sessions = data.taint.value?.sessions ?? [];
  const session = sessions.find(({ id }) => id === sessionId) ?? sessions[0];
  const toolsView = view === 'servers-tools';
  const resource = toolsView ? data.pins : data.taint;
  const available = ready && stream === 'live' && !!resource.value?.connected && !resource.stale;
  const latestAvailability = useRef(false);
  const navigation = useRef<object | null>(null);

  // A review belongs to the history entry where it was opened.
  if (reviewLocation !== location.key) {
    setReviewLocation(location.key);
    setAction(null);
    setFeedback(null);
  }

  useLayoutEffect(() => {
    latestAvailability.current = available;
  }, [available]);
  useLayoutEffect(() => {
    navigation.current = {};
  }, [location.key]);
  useEffect(() => () => request.current?.abort(), []);
  useLayoutEffect(() => {
    if (action) confirmHeading.current?.focus();
  }, [action]);
  useLayoutEffect(() => {
    if (!action && restoreFocus.current) {
      restoreFocus.current = false;
      if (opener.current?.isConnected && available) opener.current.focus();
      else document.getElementById(`cr-security-tab-${view}`)?.focus();
    }
  }, [action, available, view]);
  useEffect(() => {
    if (feedback) outcome.current?.focus();
  }, [feedback]);

  function review(next: SecurityAction) {
    if (!latestAvailability.current || request.current) return;
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setFeedback(null);
    setAction(next);
  }

  function cancel() {
    restoreFocus.current = true;
    setAction(null);
  }

  async function confirm() {
    if (!action || !available || request.current) return;
    const active = new AbortController();
    const confirmedNavigation = navigation.current;
    request.current = active;
    setBusy(true);
    let submitted = false;
    try {
      const result = await submitSecurityAction(
        action,
        client,
        AbortSignal.any([active.signal, AbortSignal.timeout(8000)]),
        () => {
          if (
            navigation.current !== confirmedNavigation ||
            !latestAvailability.current ||
            active.signal.aborted ||
            document.hidden
          ) {
            throw new StaleSecurityReview();
          }
          submitted = true;
        },
      );
      if (!active.signal.aborted && navigation.current === confirmedNavigation) {
        setFeedback({ text: result });
      }
    } catch (error) {
      if (active.signal.aborted || navigation.current !== confirmedNavigation) return;
      const conflict =
        error instanceof StaleSecurityReview ||
        (error instanceof ControlRoomError && error.status === 409);
      setFeedback({
        failed: true,
        text: conflict
          ? 'The reviewed state is no longer current. Check the refreshed details before trying again.'
          : submitted
            ? 'The outcome could not be confirmed. Check the refreshed backend state before submitting again.'
            : 'Could not verify the current backend state. No change was submitted.',
      });
    } finally {
      request.current = null;
      if (!active.signal.aborted) {
        setAction(null);
        setBusy(false);
        data.refresh(true);
      }
    }
  }

  const unavailable = !ready
    ? 'Unlock the Control Room to inspect live security data.'
    : resource.stale
      ? resource.value
        ? 'Showing the last successful read. Changes are paused while the API refreshes.'
        : 'Security data could not be loaded. Changes are paused while the API reconnects.'
      : resource.value?.connected === false
        ? `${toolsView ? 'Tool integrity monitoring' : 'Session taint tracking'} is disconnected from the Control Room.`
        : !resource.value
          ? 'Reading security data from Kernel…'
          : stream !== 'live'
            ? 'The event stream is reconnecting. Security changes are paused.'
            : '';

  const actionSession =
    action?.kind === 'reset'
      ? action.session.id
      : action?.kind === 'pin'
        ? undefined
        : action?.session;
  const confirmable = available && (!actionSession || actionSession === session?.id);

  return (
    <div className="cr-security">
      <section className="cr-intro" aria-labelledby="security-heading">
        <div>
          <h1 id="security-heading">Security</h1>
          <p>Inspect session provenance, manage trust and review changes to tool definitions.</p>
        </div>
      </section>
      {access}
      <WorkspaceTabs
        id="cr-security"
        label="Security views"
        views={SECURITY_VIEWS}
        view={view}
        onChange={selectView}
        disabled={busy}
      >
        <div className="cr-security-context">
          {!toolsView && session ? (
            <div className="cr-security-session">
              <label htmlFor="cr-security-session">Session</label>
              <select
                id="cr-security-session"
                value={session.id}
                disabled={busy}
                onChange={(event) => {
                  setSessionId(event.target.value);
                  setAction(null);
                  setFeedback(null);
                }}
              >
                {sessions.map(({ id }) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          {ready && (resource.stale || resource.value?.connected === false) ? (
            <button
              className="cr-button"
              type="button"
              disabled={busy}
              onClick={() => data.refresh()}
            >
              Refresh data
            </button>
          ) : null}
        </div>
        {unavailable ? (
          <p className="cr-small" role="status">
            {unavailable}
          </p>
        ) : null}
        {action ? (
          <section className="cr-security-confirm" aria-labelledby="cr-security-confirm-title">
            <h2 id="cr-security-confirm-title" ref={confirmHeading} tabIndex={-1}>
              {CONFIRM[action.kind]}?
            </h2>
            <p className="cr-small">{actionDetails(action)}</p>
            <div className="cr-security-controls">
              <button type="button" className="cr-button" onClick={cancel} disabled={busy}>
                Cancel
              </button>
              <button
                type="button"
                className="cr-button cr-primary"
                disabled={!confirmable || busy}
                onClick={() => void confirm()}
              >
                {busy ? 'Submitting…' : CONFIRM[action.kind]}
              </button>
            </div>
          </section>
        ) : null}
        {feedback ? (
          <p
            ref={outcome}
            tabIndex={-1}
            role={feedback.failed ? 'alert' : 'status'}
            className={`cr-small cr-security-feedback${feedback.failed ? 'cr-error' : ''}`}
          >
            {feedback.text}
          </p>
        ) : null}
        {view === 'sessions-provenance' ? (
          <SecurityProvenance key={session?.id} session={session} data={data} />
        ) : view === 'trust-permissions' ? (
          <SecurityTrust
            key={session?.id}
            session={session}
            enabled={available && !busy && !action}
            review={review}
          />
        ) : (
          <SecurityTools data={data} enabled={available && !busy && !action} review={review} />
        )}
      </WorkspaceTabs>
    </div>
  );
}
