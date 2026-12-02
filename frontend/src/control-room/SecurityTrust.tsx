import { useState, type FormEvent } from 'react';
import { formatCode } from './activityLabels';
import type { GrantScope, TaintSession } from './api';
import { GRANT_SCOPES, type SecurityAction } from './securityActions';

const TARGET_LABEL: Record<GrantScope, string> = {
  single_action: 'Action identifier',
  destination: 'Destination identifier',
  source: 'Source identifier',
};

export function SecurityTrust({
  session,
  enabled,
  review,
}: {
  session?: TaintSession;
  enabled: boolean;
  review: (action: SecurityAction) => void;
}) {
  const [scope, setScope] = useState<GrantScope>('source');
  const [target, setTarget] = useState('');
  const [seconds, setSeconds] = useState('300');
  const sources = session?.sources.filter(({ dismissed }) => !dismissed) ?? [];

  function requestGrant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const ttl = Number(seconds);
    if (!enabled || !session || !target.trim() || !Number.isInteger(ttl) || ttl < 1 || ttl > 3600)
      return;
    review({
      kind: 'grant',
      session: session.id,
      grant: { scope, target: target.trim(), seconds: ttl },
    });
  }

  return (
    <div className="cr-workspace cr-security-workspace">
      <section aria-labelledby="cr-trust-context">
        <h2 id="cr-trust-context">Active taint context</h2>
        <p className="cr-small">
          Dismiss individual sources or clear the tracked taint for this session.
        </p>
        {session && sources.length ? (
          <ul className="cr-security-trust-sources">
            {sources.map((source) => (
              <li key={source.id}>
                <div className="cr-feed-tool">
                  {source.tool}
                  <small>{source.id}</small>
                  <span
                    className="cr-security-tone"
                    data-warning={source.integrity === 'UNTRUSTED'}
                  >
                    {formatCode(source.integrity)}
                  </span>
                </div>
                <button
                  type="button"
                  className="cr-button"
                  aria-label={`Review dismissal of ${source.tool} source ${source.id}`}
                  disabled={!enabled}
                  onClick={() => review({ kind: 'dismiss', source, session: session.id })}
                >
                  Review dismissal
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="cr-empty">
            {session ? 'No active sources in this context.' : 'A tracked session is required.'}
          </p>
        )}
        <button
          type="button"
          className="cr-button"
          disabled={!enabled || !session?.sources.length}
          onClick={() => {
            if (session) review({ kind: 'reset', session });
          }}
        >
          Review context reset
        </button>
      </section>
      <section className="cr-inspector cr-security-inspector" aria-labelledby="cr-grants-title">
        <h2 id="cr-grants-title">Scoped declassification</h2>
        <p className="cr-small">
          This build can record grants. Its policy evaluator does not apply them.
        </p>
        <form className="cr-security-grant" method="post" onSubmit={requestGrant}>
          <fieldset disabled={!session} className="cr-filters cr-security-grant-fields">
            <label>
              Scope
              <select
                value={scope}
                onChange={(event) => {
                  setScope(event.target.value as GrantScope);
                  setTarget('');
                }}
              >
                {Object.entries(GRANT_SCOPES).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Lifetime in seconds
              <input
                type="number"
                required
                min={1}
                max={3600}
                value={seconds}
                onChange={(event) => setSeconds(event.target.value)}
              />
            </label>
            <label>
              {TARGET_LABEL[scope]}
              <input
                type="text"
                value={target}
                onChange={(event) => setTarget(event.target.value)}
                required
                maxLength={512}
                autoComplete="off"
                spellCheck={false}
              />
            </label>
          </fieldset>
          <button
            type="submit"
            className="cr-button"
            disabled={!enabled || !session || !target.trim()}
          >
            Review grant
          </button>
        </form>
        <details className="cr-security-details">
          <summary>Recorded grants and trusted contacts</summary>
          <p className="cr-small">
            The Control Room API does not list existing grants or provide trusted contact
            management.
          </p>
        </details>
      </section>
    </div>
  );
}
