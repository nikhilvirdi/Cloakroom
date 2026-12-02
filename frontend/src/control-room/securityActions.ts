import type {
  ControlRoomClient,
  GrantRequest,
  GrantScope,
  PinDrift,
  TaintSession,
  TaintSource,
} from './api';

export const GRANT_SCOPES: Record<GrantScope, string> = {
  single_action: 'Single action',
  destination: 'Destination',
  source: 'Source',
};

export type SecurityAction =
  | { kind: 'dismiss'; session: string; source: TaintSource }
  | { kind: 'reset'; session: TaintSession }
  | { kind: 'grant'; session: string; grant: GrantRequest }
  | { kind: 'pin'; drift: PinDrift };

export class StaleSecurityReview extends Error {}

function sameSource(left: TaintSource, right: TaintSource) {
  return (
    left.id === right.id &&
    left.tool === right.tool &&
    left.since === right.since &&
    left.dismissed === right.dismissed &&
    left.integrity === right.integrity
  );
}

export function reviewablePin(drift: PinDrift) {
  return drift.status === 'LOW_SEVERITY_DRIFT' && drift.canAccept && !!drift.diff.trim();
}

export async function submitSecurityAction(
  action: SecurityAction,
  client: ControlRoomClient,
  signal: AbortSignal,
  assertReady: () => void,
) {
  if (action.kind === 'pin') {
    const view = await client.pins(signal);
    const { drift } = action;
    const latest = view.drifts.find(
      (row) => row.server === drift.server && row.tool === drift.tool,
    );
    if (
      !view.connected ||
      !latest ||
      !reviewablePin(latest) ||
      latest.diff !== drift.diff ||
      latest.reasons.length !== drift.reasons.length ||
      latest.reasons.some((reason, index) => reason !== drift.reasons[index])
    ) {
      throw new StaleSecurityReview();
    }
    assertReady();
    const version = await client.acceptPin(latest, signal);
    return `Kernel returned pin version ${version}. The reported drift and saved pin are unchanged in this build.`;
  }

  const view = await client.taint(signal);
  const sessionId = action.kind === 'reset' ? action.session.id : action.session;
  const latest = view.sessions.find(({ id }) => id === sessionId);
  if (!view.connected || !latest) throw new StaleSecurityReview();
  if (action.kind === 'dismiss') {
    const source = latest.sources.find((row) => row.id === action.source.id);
    if (!source || source.dismissed || !sameSource(source, action.source))
      throw new StaleSecurityReview();
    assertReady();
    await client.dismissTaint(sessionId, source.id, signal);
    return 'Source dismissed from the active taint context.';
  }
  if (action.kind === 'reset') {
    const sources = new Map(latest.sources.map((source) => [source.id, source]));
    if (
      sources.size !== action.session.sources.length ||
      action.session.sources.some((source) => {
        const current = sources.get(source.id);
        return !current || !sameSource(source, current);
      })
    ) {
      throw new StaleSecurityReview();
    }
    assertReady();
    await client.resetTaint(sessionId, signal);
    return 'Tracked taint context reset.';
  }
  assertReady();
  const grantId = await client.recordGrant(sessionId, action.grant, signal);
  return `Grant recorded. Grant ID ${grantId}.`;
}
