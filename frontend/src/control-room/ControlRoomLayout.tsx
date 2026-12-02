import { Navbar } from '@/components/layout/Navbar';
import { CONTROL_ROOM_LINKS } from '@/config/links';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Outlet, useLocation } from 'react-router';
import { ControlRoomError } from './api';
import { ControlRoomContext, type AuthState } from './connection';
import { useConnection } from './useConnection';
import { ACTIVITY_VIEWS, SECURITY_VIEWS, viewSearch } from './workspaceViews';
import './control-room.css';

type Connection = ReturnType<typeof useConnection>;
type Page = (typeof CONTROL_ROOM_LINKS)[number]['label'];

function Access({
  connection,
  page,
  previewPath,
}: {
  connection: Connection;
  page: Page;
  previewPath: string;
}) {
  const { auth } = connection;
  const input = useRef<HTMLInputElement>(null);
  const request = useRef<AbortController>(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);

  useEffect(() => () => request.current?.abort(), []);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!input.current || request.current) return;
    const secret = input.current.value.trim();
    input.current.value = '';
    if (!secret) {
      setError('Enter the one-time secret.');
      return;
    }
    const attempt = new AbortController();
    request.current = attempt;
    setPending(true);
    setError('');
    try {
      await connection.unlock(secret, attempt.signal);
    } catch (error) {
      if (attempt.signal.aborted) return;
      setError(
        error instanceof ControlRoomError && error.status === 401
          ? 'The daemon rejected this secret. Use a current, unused secret.'
          : 'Could not reach the local login endpoint.',
      );
      input.current?.focus();
    } finally {
      request.current = null;
      if (!attempt.signal.aborted) setPending(false);
    }
  };

  let description = 'Enter the one-time secret from the file path printed by the local daemon.';
  if (auth === 'checking') description = 'Checking for an authenticated session on this origin.';
  if (auth === 'expired')
    description = 'The operator session expired. Enter a fresh one-time secret.';
  if (auth === 'unavailable') {
    description = 'The Control Room API and event stream require the same-origin loopback preview.';
  }

  return (
    <section className="cr-access" aria-label="Control Room connection">
      <p role="status">{description}</p>
      {auth === 'locked' || auth === 'expired' ? (
        <form onSubmit={submit} method="post">
          <label htmlFor="cr-secret">One-time secret</label>
          <div className="cr-access-form">
            <input
              id="cr-secret"
              ref={input}
              type="password"
              maxLength={256}
              required
              autoComplete="off"
              spellCheck={false}
              aria-describedby={error ? 'cr-access-error' : undefined}
            />
            <button type="submit" className="cr-button cr-primary" disabled={pending}>
              {pending ? 'Unlocking…' : `Unlock ${page}`}
            </button>
          </div>
          {error ? (
            <p id="cr-access-error" className="cr-error" role="alert">
              {error}
            </p>
          ) : null}
        </form>
      ) : auth === 'unavailable' ? (
        <>
          <div className="cr-access-actions">
            <button className="cr-button" type="button" onClick={connection.retry}>
              Retry connection
            </button>
            {window.location.origin !== 'http://localhost:8765' ? (
              <a className="cr-button" href={`http://localhost:8765${previewPath}`}>
                Open local preview
              </a>
            ) : null}
          </div>
        </>
      ) : null}
    </section>
  );
}

function connectionLabel(auth: AuthState, stream: Connection['stream']) {
  if (auth === 'checking') return 'Checking connection';
  if (auth === 'unavailable') return 'Control Room unreachable';
  if (auth === 'locked' || auth === 'expired') return 'Operator signed out';
  if (stream === 'live') return 'Event stream live';
  if (stream === 'reconnecting') return 'Reconnecting event stream';
  return 'Opening event stream';
}

export function ControlRoomLayout() {
  const connection = useConnection();
  const { pathname, search } = useLocation();
  const route =
    CONTROL_ROOM_LINKS.find((item) => item.to === pathname.replace(/\/$/, '').toLowerCase()) ??
    CONTROL_ROOM_LINKS[0];
  const page = route.label;
  const requestedView = new URLSearchParams(search).get('view');
  const views = page === 'Activity' ? ACTIVITY_VIEWS : page === 'Security' ? SECURITY_VIEWS : [];
  const view = views.find(({ id }) => id === requestedView);
  const previewPath = route.to + (view ? viewSearch('', view.id) : '');
  const request = useRef<AbortController>(null);
  const [signingOut, setSigningOut] = useState(false);
  const [error, setError] = useState(false);

  useEffect(() => () => request.current?.abort(), []);

  useEffect(() => {
    const previous = document.title;
    document.title = `${page} | Reduct`;
    return () => {
      document.title = previous;
    };
  }, [page]);

  const signOut = async () => {
    if (request.current) return;
    const attempt = new AbortController();
    request.current = attempt;
    setSigningOut(true);
    setError(false);
    try {
      await connection.signOut(attempt.signal);
    } catch {
      if (!attempt.signal.aborted) setError(true);
    } finally {
      request.current = null;
      if (!attempt.signal.aborted) setSigningOut(false);
    }
  };

  return (
    <div className="control-room">
      <a href="#cr-main" className="cr-skip">
        Skip to {page}
      </a>
      <Navbar
        controlRoom={{
          statusLabel: connectionLabel(connection.auth, connection.stream),
          isLive: connection.auth === 'ready' && connection.stream === 'live',
          canSignOut: connection.auth === 'ready',
          signingOut,
          onSignOut: () => void signOut(),
        }}
      />
      <main className="cr-wrap cr-main" id="cr-main" tabIndex={-1}>
        {error && connection.auth === 'ready' ? (
          <p role="alert" className="cr-error">
            Sign-out could not reach the daemon. Try again.
          </p>
        ) : null}
        <ControlRoomContext.Provider value={connection}>
          <Outlet
            context={
              connection.auth === 'ready' ? null : (
                <Access
                  key={connection.auth}
                  connection={connection}
                  page={page}
                  previewPath={previewPath}
                />
              )
            }
          />
        </ControlRoomContext.Provider>
      </main>
    </div>
  );
}
