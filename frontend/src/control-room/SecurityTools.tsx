import { useState } from 'react';
import type { PinDrift } from './api';
import { reviewablePin, type SecurityAction } from './securityActions';
import { pinKey, useSecurityData } from './useSecurityData';

const PIN_LABEL = {
  OK: 'No drift reported',
  LOW_SEVERITY_DRIFT: 'Low-severity drift',
  QUARANTINED_SCHEMA_DRIFT: 'Quarantined',
};

function DriftComparison({ drift }: { drift: PinDrift }) {
  const summary =
    /^(Structural|Description) hash changed: ([\da-f]{8})\.\.\. -> ([\da-f]{8})\.\.\.$/.exec(
      drift.diff,
    );
  const hashType = summary?.[1]?.toLowerCase();
  return (
    <section className="cr-security-comparison" aria-label="Reported comparison">
      {summary && hashType ? (
        <dl className="cr-security-hashes">
          <div>
            <dt>Pinned {hashType} hash prefix</dt>
            <dd>
              <code>{summary[2]}</code>
            </dd>
          </div>
          <div>
            <dt>Observed {hashType} hash prefix</dt>
            <dd>
              <code>{summary[3]}</code>
            </dd>
          </div>
        </dl>
      ) : null}
      <details className="cr-security-details">
        <summary>Detector output</summary>
        {drift.diff.trim() ? (
          <pre
            className="cr-code cr-security-diff"
            tabIndex={0}
            aria-label="Exact DriftWatch detector output"
          >
            <code>{drift.diff}</code>
          </pre>
        ) : (
          <p className="cr-small">No comparison was reported for this observation.</p>
        )}
      </details>
    </section>
  );
}

export function SecurityTools({
  data,
  enabled,
  review,
}: {
  data: ReturnType<typeof useSecurityData>;
  enabled: boolean;
  review: (action: SecurityAction) => void;
}) {
  const [filter, setFilter] = useState('');
  const [selected, setSelected] = useState('');
  const pins = data.pins.value;
  const query = filter.trim().toLowerCase();
  const filtered = (pins?.drifts ?? []).filter((row) =>
    `${row.server} ${row.tool} ${PIN_LABEL[row.status]}`.toLowerCase().includes(query),
  );
  const drift = filtered.find((row) => pinKey(row) === selected) ?? filtered[0];

  return (
    <div className="cr-workspace cr-security-workspace">
      <section aria-labelledby="cr-pin-heading">
        <h2 id="cr-pin-heading">Tool integrity</h2>
        <p className="cr-small">Inspect changes reported by DriftWatch.</p>
        <div className="cr-filters cr-security-search">
          <label>
            Find reported drift
            <input
              type="search"
              placeholder="Server, tool or state"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              disabled={!pins}
            />
          </label>
        </div>
        {filtered.length ? (
          <ul className="cr-feed-list">
            {filtered.map((row) => {
              const key = pinKey(row);
              const version = data.changes.get(`pin:${key}`);
              return (
                <li key={key}>
                  <button
                    type="button"
                    className="cr-feed-row cr-security-node cr-security-pin"
                    aria-pressed={row === drift}
                    onClick={() => setSelected(key)}
                  >
                    <span className="cr-feed-tool">
                      {row.tool}
                      <small>{row.server}</small>
                    </span>
                    <span
                      key={version}
                      className="cr-security-tone"
                      data-change={!!version}
                      data-warning={row.status === 'LOW_SEVERITY_DRIFT'}
                      data-quarantine={row.status === 'QUARANTINED_SCHEMA_DRIFT'}
                    >
                      {PIN_LABEL[row.status]}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        ) : pins?.connected ? (
          <p className="cr-empty">
            {pins.drifts.length
              ? 'No matching drift observations.'
              : 'No drift observations reported.'}
          </p>
        ) : null}
        <details className="cr-security-details">
          <summary>Server and tool inventory</summary>
          <p className="cr-small">
            The Control Room API reports observed drift. Server configuration, connection status,
            tool bindings, full hashes, and pinned and current definitions are unavailable here.
            Onboarding and maintenance use the CLI.
          </p>
        </details>
      </section>
      {drift ? (
        <section className="cr-inspector cr-security-inspector" aria-labelledby="cr-pin-inspector">
          <h2 id="cr-pin-inspector">{drift.tool}</h2>
          <dl className="cr-ledger">
            <div>
              <dt>Server</dt>
              <dd>
                <code>{drift.server}</code>
              </dd>
            </div>
            <div>
              <dt>Pin state</dt>
              <dd
                className="cr-security-tone"
                data-warning={drift.status === 'LOW_SEVERITY_DRIFT'}
                data-quarantine={drift.status === 'QUARANTINED_SCHEMA_DRIFT'}
              >
                {PIN_LABEL[drift.status]}
              </dd>
            </div>
            {drift.reasons.length ? (
              <div>
                <dt>Reported reasons</dt>
                <dd>
                  <ul>
                    {drift.reasons.map((reason, index) => (
                      <li key={index}>{reason}</li>
                    ))}
                  </ul>
                </dd>
              </div>
            ) : null}
          </dl>
          <DriftComparison key={pinKey(drift)} drift={drift} />
          {drift.status === 'QUARANTINED_SCHEMA_DRIFT' ? (
            <p className="cr-small">
              Kernel blocks this tool. Review the changes and re-pin from the CLI.
            </p>
          ) : reviewablePin(drift) ? (
            <button
              type="button"
              className="cr-button cr-security-pin-review"
              disabled={!enabled}
              onClick={() => review({ kind: 'pin', drift })}
            >
              Review low-severity drift
            </button>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
