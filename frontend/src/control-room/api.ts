export const WAL_STATUSES = [
  'RESERVED',
  'AWAITING_APPROVAL',
  'APPROVED',
  'DISPATCHED',
  'COMMITTED',
  'UNCERTAIN',
  'FAILED',
  'COMPENSATED',
  'COMPENSATION_CONFLICT',
  'COMPENSATION_FAILED',
  'DENIED',
] as const;

export const REVERSIBILITY_CLASSES = ['R0', 'R1', 'R2', 'R3', 'R4'] as const;
const SINKS = ['LOCAL_CLOSED', 'LOCAL_DEVICE', 'OPEN_WORLD', 'EXTERNAL_RECIPIENT'] as const;
const INTEGRITIES = ['UNTRUSTED', 'LOCAL_VERIFIED', 'TRUSTED_USER'] as const;
const PIN_STATES = ['OK', 'LOW_SEVERITY_DRIFT', 'QUARANTINED_SCHEMA_DRIFT'] as const;
const UNDO_STATUSES = [
  'COMPENSATED',
  'NOTHING_TO_UNDO',
  'CONFLICT_STALE_STATE',
  'COMPENSATION_FAILED',
] as const;

export type WalStatus = (typeof WAL_STATUSES)[number];

export class ControlRoomError extends Error {
  readonly status: number;
  constructor(status: number) {
    super('Control Room request failed');
    this.status = status;
  }
}

function invalid(): never {
  throw new ControlRoomError(0);
}

function object(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return invalid();
  return value as Record<string, unknown>;
}

function array<T>(value: unknown, decode: (item: unknown) => T): T[] {
  if (!Array.isArray(value)) return invalid();
  return value.map(decode);
}

function string(value: unknown) {
  return typeof value === 'string' ? value : invalid();
}

function count(value: unknown) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : invalid();
}

function amount(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : invalid();
}

function flag(value: unknown) {
  return typeof value === 'boolean' ? value : invalid();
}

function member<const T extends string>(value: unknown, values: readonly T[]): T {
  return values.find((candidate) => candidate === value) ?? invalid();
}

function decodeEntry(input: unknown) {
  const row = object(input);
  return {
    id: string(row.entry_id),
    seq: count(row.seq_no),
    tool: string(row.tool_id),
    session: string(row.session_id),
    transaction: string(row.tx_id),
    status: member(row.status, WAL_STATUSES),
    effect: member(row.r_class, REVERSIBILITY_CLASSES),
    sink: member(row.sink_class, SINKS),
    taintIn: array(row.taint_in, string),
    taintOut: array(row.taint_out, string),
    undoable: flag(row.undoable),
    payloadHash: string(row.payload_hash),
  };
}

function decodeTimeline(input: unknown) {
  return array(object(input).entries, decodeEntry);
}

function decodeTaint(input: unknown) {
  const view = object(input);
  return {
    connected: flag(view.connected),
    sessions: array(view.sessions, (input) => {
      const session = object(input);
      return {
        id: string(session.session_id),
        sources: array(session.sources, (input) => {
          const source = object(input);
          return {
            id: string(source.source_id),
            tool: string(source.tool_id),
            integrity: member(source.integrity, INTEGRITIES),
            since: string(source.since),
            dismissed: flag(source.dismissed),
          };
        }),
      };
    }),
  };
}

function decodePins(input: unknown) {
  const view = object(input);
  return {
    connected: flag(view.connected),
    drifts: array(view.drifts, (input) => {
      const drift = object(input);
      return {
        server: string(drift.server_id),
        tool: string(drift.tool_name),
        status: member(drift.status, PIN_STATES),
        reasons: array(drift.reasons, string),
        diff: string(drift.diff),
        canAccept: flag(drift.can_accept),
      };
    }),
  };
}

function decodePayload(input: unknown) {
  const data = object(input);
  const parts = (value: unknown) => {
    const part = object(value);
    return { cloaked: string(part.cloaked), local: string(part.local) };
  };
  return {
    entry: decodeEntry(data.entry),
    available: flag(data.available),
    arguments: parts(data.arguments),
    result: parts(data.result),
    revealed: count(data.revealed),
    withheld: count(data.withheld),
  };
}

function decodeUndo(input: unknown) {
  const result = object(input);
  return {
    status: member(result.status, UNDO_STATUSES),
    restored: result.restored === undefined ? 0 : count(result.restored),
    diff: result.diff === undefined ? '' : string(result.diff),
  };
}

function decodeMetrics(input: unknown) {
  const data = object(input);
  return {
    requestsPerMinute: count(data.requests_per_minute),
    totalRequests: count(data.total_requests),
    failedRequests: count(data.failed_requests),
    serverErrors: count(data.server_errors),
    errorRate: amount(data.error_rate_percent),
    averageLatency: amount(data.avg_latency_ms),
    p95Latency: amount(data.p95_latency_ms),
    activeDevices: count(data.active_devices),
    windowSeconds: count(data.window_seconds),
    uptimeSeconds: count(data.uptime_seconds),
    series: array(data.series, (input) => {
      const bucket = object(input);
      return {
        minute: string(bucket.minute),
        requests: count(bucket.requests),
        errors: count(bucket.errors),
      };
    }),
    recent: array(data.recent, (input) => {
      const request = object(input);
      return {
        time: string(request.time),
        method: string(request.method),
        path: string(request.path),
        status: count(request.status),
        ms: amount(request.ms),
      };
    }),
  };
}

function decodeApprovals(input: unknown, entry: TimelineEntry) {
  // The timeline exposes a WAL row ID. Approval cards expose the original request ID.
  return array(object(input).cards, object)
    .filter(
      (card) =>
        string(card.session_id) === entry.session &&
        string(card.tx_id) === entry.transaction &&
        string(card.tool_id) === entry.tool,
    )
    .map((item) => ({
      id: string(item.id),
      reason: string(item.reason),
      preview: string(item.preview),
      destinationFlags: array(item.flags, string),
      taintLineage: array(item.taint_lineage, string),
      expiresAt: string(item.expires_at),
    }));
}

function decodeApprovalCard(input: unknown) {
  const row = object(input);
  const id = string(row.id);
  const hash = string(row.hash);
  const expiresAt = string(row.expires_at);
  if (
    !id ||
    id.length > 64 ||
    !/^[a-f0-9]{64}$/.test(hash) ||
    !Number.isFinite(Date.parse(expiresAt))
  ) {
    return invalid();
  }
  return {
    id,
    hash,
    expiresAt,
    tool: string(row.tool_id),
    session: string(row.session_id),
    transaction: string(row.tx_id),
    effect: member(row.r_class, REVERSIBILITY_CLASSES),
    sink: member(row.sink_class, SINKS),
    reason: string(row.reason),
    destinations: array(row.destinations, string),
    flags: array(row.flags, string),
    lineage: array(row.taint_lineage, string),
    batchable: flag(row.batchable),
  };
}

export type TimelineEntry = ReturnType<typeof decodeEntry>;
export type TaintView = ReturnType<typeof decodeTaint>;
export type TaintSession = TaintView['sessions'][number];
export type TaintSource = TaintSession['sources'][number];
export type PinsView = ReturnType<typeof decodePins>;
export type PinDrift = PinsView['drifts'][number];
export type GrantScope = 'single_action' | 'destination' | 'source';
export type GrantRequest = { scope: GrantScope; target: string; seconds: number };
export type UndoResult = ReturnType<typeof decodeUndo>;
export type MetricsView = ReturnType<typeof decodeMetrics>;
export type ApprovalContext = ReturnType<typeof decodeApprovals>[number];
export type PendingApproval = ReturnType<typeof decodeApprovalCard>;
export type ApprovalReview = { approval: PendingApproval; preview: string };
export type ApprovalBinding = Pick<PendingApproval, 'id' | 'hash'>;
export type PayloadView = Pick<ReturnType<typeof decodePayload>, 'entry' | 'available'> &
  Record<'arguments' | 'result', string> & { revealed?: number; withheld?: number };

export const EVENTS = ['timeline', 'approval', 'taint', 'pin'] as const;

export function isLocalControlRoomOrigin() {
  return (
    window.location.protocol === 'http:' &&
    (window.location.hostname === '127.0.0.1' || window.location.hostname === 'localhost')
  );
}

export class ControlRoomClient {
  #csrf: string | null = null;
  readonly #onExpired: () => void;

  constructor(onExpired: () => void) {
    this.#onExpired = onExpired;
  }

  clear() {
    this.#csrf = null;
  }

  async #request(
    path: string,
    signal: AbortSignal,
    body?: object,
    authRequest = false,
  ): Promise<unknown> {
    if (!isLocalControlRoomOrigin()) return invalid();
    if (body && !authRequest && !this.#csrf) throw new ControlRoomError(401);

    const headers = new Headers({ Accept: 'application/json' });
    if (body) headers.set('Content-Type', 'application/json');
    if (body && this.#csrf && !authRequest) headers.set('X-CSRF-Token', this.#csrf);

    const response = await fetch('/api/' + path, {
      method: body ? 'POST' : 'GET',
      body: body ? JSON.stringify(body) : undefined,
      headers,
      cache: 'no-store',
      credentials: 'same-origin',
      mode: 'same-origin',
      redirect: 'error',
      signal,
    });
    if (!response.headers.get('content-type')?.includes('application/json')) return invalid();
    const data: unknown = await response.json();
    if (!response.ok) {
      if (
        response.status === 401 &&
        !authRequest &&
        object(data).error === 'authentication required'
      ) {
        if (!signal.aborted) {
          this.clear();
          this.#onExpired();
        }
        throw new ControlRoomError(401);
      }
      if (authRequest && response.status === 401) {
        const expected = body ? 'invalid or expired secret' : 'authentication required';
        if (object(data).error !== expected) return invalid();
      }
      throw new ControlRoomError(response.status);
    }
    return data;
  }

  async authenticate(signal: AbortSignal, secret?: string) {
    const data = await this.#request(
      secret === undefined ? 'session' : 'login',
      signal,
      secret === undefined ? undefined : { secret },
      true,
    );
    const csrf = string(object(data).csrf);
    if (!csrf) return invalid();
    signal.throwIfAborted();
    this.#csrf = csrf;
  }

  async logout(signal: AbortSignal) {
    const data = await this.#request('logout', signal, {});
    if (object(data).ok !== true) return invalid();
    this.clear();
  }

  async timeline(limit: number, signal: AbortSignal) {
    return decodeTimeline(await this.#request('timeline?limit=' + limit, signal));
  }

  async taint(signal: AbortSignal) {
    return decodeTaint(await this.#request('taint', signal));
  }

  async dismissTaint(session: string, source: string, signal: AbortSignal) {
    const data = await this.#request('taint/dismiss', signal, {
      session_id: session,
      source_id: source,
    });
    if (object(data).ok !== true) return invalid();
  }

  async resetTaint(session: string, signal: AbortSignal) {
    const data = await this.#request('taint/reset', signal, { session_id: session });
    if (object(data).ok !== true) return invalid();
  }

  async recordGrant(session: string, grant: GrantRequest, signal: AbortSignal) {
    const data = await this.#request('taint/grant', signal, {
      session_id: session,
      scope: grant.scope,
      target_value: grant.target,
      ttl_seconds: grant.seconds,
    });
    return string(object(data).grant_id);
  }

  async undo(transaction: string, signal: AbortSignal) {
    return decodeUndo(await this.#request('undo', signal, { tx_id: transaction }));
  }

  async metrics(signal: AbortSignal) {
    return decodeMetrics(await this.#request('metrics', signal));
  }

  async pins(signal: AbortSignal) {
    return decodePins(await this.#request('pins', signal));
  }

  async acceptPin(drift: PinDrift, signal: AbortSignal) {
    const data = await this.#request('pins/accept', signal, {
      server_id: drift.server,
      tool_name: drift.tool,
    });
    return string(object(data).version);
  }

  async payload(entry: TimelineEntry, local: boolean, signal: AbortSignal): Promise<PayloadView> {
    const data = decodePayload(await this.#request('decloak', signal, { entry_id: entry.id }));
    // The server resolves any version's ID to the latest row of the same request.
    if (
      data.entry.seq < entry.seq ||
      data.entry.session !== entry.session ||
      data.entry.transaction !== entry.transaction ||
      data.entry.tool !== entry.tool
    )
      return invalid();
    const mode = local && data.available ? 'local' : 'cloaked';
    return {
      entry: data.entry,
      available: data.available,
      arguments: data.arguments[mode],
      result: data.result[mode],
      ...(mode === 'local' ? { revealed: data.revealed, withheld: data.withheld } : {}),
    };
  }

  async approvals(entry: TimelineEntry, signal: AbortSignal) {
    return decodeApprovals(await this.#request('approvals', signal), entry);
  }

  async pendingApprovals(signal: AbortSignal) {
    const data = object(await this.#request('approvals', signal));
    return array(data.cards, decodeApprovalCard);
  }

  async reviewApproval(id: string, signal: AbortSignal): Promise<ApprovalReview | null> {
    const data = object(await this.#request('approvals', signal));
    const row = array(data.cards, object).find((item) => string(item.id) === id);
    return row ? { approval: decodeApprovalCard(row), preview: string(row.preview) } : null;
  }

  async decideApproval(binding: ApprovalBinding, approved: boolean, signal: AbortSignal) {
    const data = await this.#request('approvals/decision', signal, {
      id: binding.id,
      approved,
      hash: binding.hash,
    });
    if (object(data).ok !== true) return invalid();
  }

  async decideApprovalBatch(
    bindings: readonly ApprovalBinding[],
    approved: boolean,
    signal: AbortSignal,
  ) {
    const ids = bindings.map((binding) => binding.id);
    const hashes = Object.fromEntries(bindings.map(({ id, hash }) => [id, hash]));
    const data = object(await this.#request('approvals/batch', signal, { ids, approved, hashes }));
    if (data.ok !== true || data.decided !== ids.length) return invalid();
  }

  async approvalLedger(id: string, includeArguments: boolean, signal: AbortSignal) {
    const data = object(await this.#request('decloak', signal, { entry_id: id }));
    return {
      entry: decodeEntry(data.entry),
      cloakedArguments: includeArguments ? string(object(data.arguments).cloaked) : null,
    };
  }
}
