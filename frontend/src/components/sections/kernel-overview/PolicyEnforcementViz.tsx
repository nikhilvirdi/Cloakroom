import { useRef, useState } from 'react';
import { useViewportMotion } from '@/hooks/useViewportMotion';
import './policy-enforcement.css';

type Approval = 'approaching' | 'waiting' | 'approved' | 'denied';

const REQUESTS = [
  { tool: 'docs.read', context: 'R0, trusted local', outcome: 'allow' },
  { tool: 'mail.send', context: 'R4, trusted recipient', outcome: 'approval' },
  { tool: 'web.fetch', context: 'Confidential, open world', outcome: 'hard-deny' },
] as const;

const OUTCOMES = {
  allow: { label: 'Allow', tone: 'text-[#38bdf8]' },
  approval: { label: 'Require approval', tone: 'text-amber-300' },
  'hard-deny': { label: 'Hard deny', tone: 'text-rose-400' },
  approved: { label: 'Approved', tone: 'text-[#38bdf8]' },
  denied: { label: 'Denied', tone: 'text-rose-400' },
} as const;

const ROW = 'grid grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)_minmax(0,1fr)] items-center gap-x-2';
const ACTION =
  'h-6 cursor-pointer rounded-none bg-white/[0.06] px-2 text-[10.5px] text-[#d4d4d8] transition-colors hover:bg-white/[0.12] hover:text-white';

export function PolicyEnforcementViz() {
  const containerRef = useRef<HTMLElement>(null);
  const approvalOutcomeRef = useRef<HTMLSpanElement>(null);
  const { isAnimating, prefersReducedMotion } = useViewportMotion(containerRef);
  const [approval, setApproval] = useState<Approval>('approaching');
  const [sequence, setSequence] = useState(0);

  const awaitingDecision =
    approval === 'waiting' || (approval === 'approaching' && prefersReducedMotion);
  const hasDecision = approval === 'approved' || approval === 'denied';

  const decide = (decision: 'approved' | 'denied') => {
    approvalOutcomeRef.current?.focus({ preventScroll: true });
    setApproval(decision);
  };

  const replay = () => {
    approvalOutcomeRef.current?.focus({ preventScroll: true });
    setApproval('approaching');
    setSequence((previous) => previous + 1);
  };

  return (
    <figure
      ref={containerRef}
      aria-label="Selective Barrier simulation"
      data-motion-running={isAnimating}
      className="policy-barrier relative flex min-h-[176px] flex-col rounded-none bg-[#0a0a0a]"
    >
      <div className={`${ROW} min-h-7 shrink-0 text-[10.5px] text-[#a1a1aa]`}>
        <span>Tool request</span>
        <span className="text-center">Policy barrier</span>
        <span className="text-right">Outcome</span>
      </div>

      <div className="relative grid flex-1 grid-rows-3">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-white/45"
        />
        {REQUESTS.map((request) => {
          const needsApproval = request.outcome === 'approval';
          const packet = needsApproval
            ? awaitingDecision
              ? 'waiting'
              : approval
            : request.outcome;
          const outcome = OUTCOMES[needsApproval && hasDecision ? approval : request.outcome];

          return (
            <div key={request.tool} className={`${ROW} min-h-10`}>
              <div className="leading-[1.25]">
                <div className="text-[10.5px] text-[#d4d4d8]">{request.tool}</div>
                <div className="text-[10px] text-[#a1a1aa]">{request.context}</div>
              </div>

              <div key={sequence} className="relative" aria-hidden="true">
                <span
                  className={`policy-packet policy-packet--${packet}`}
                  onAnimationEnd={
                    packet === 'approaching'
                      ? () =>
                          setApproval((previous) =>
                            previous === 'approaching' ? 'waiting' : previous,
                          )
                      : undefined
                  }
                />
                {packet === 'hard-deny' || packet === 'denied' ? (
                  <svg
                    className={`policy-fragments policy-fragments--${packet}`}
                    width="20"
                    height="22"
                    viewBox="0 0 20 22"
                    fill="currentColor"
                  >
                    <rect x="16" y="3" width="2" height="2" />
                    <rect x="9" y="9" width="2" height="2" />
                    <rect x="4" y="14" width="2" height="2" />
                    <rect x="13" y="18" width="2" height="2" />
                  </svg>
                ) : null}
              </div>

              <span
                ref={needsApproval ? approvalOutcomeRef : undefined}
                tabIndex={needsApproval ? -1 : undefined}
                className={`justify-self-end text-right text-[10.5px] leading-tight font-medium ${outcome.tone}`}
              >
                {outcome.label}
              </span>
            </div>
          );
        })}
      </div>

      <div className="flex min-h-7 shrink-0 items-end justify-end gap-2">
        {awaitingDecision ? (
          <>
            <button
              type="button"
              className={ACTION}
              aria-label="Deny simulated mail request"
              onClick={() => decide('denied')}
            >
              Deny
            </button>
            <button
              type="button"
              className={ACTION}
              aria-label="Approve simulated mail request"
              onClick={() => decide('approved')}
            >
              Approve
            </button>
          </>
        ) : hasDecision ? (
          <button
            type="button"
            className={ACTION}
            aria-label="Replay policy simulation"
            onClick={replay}
          >
            Replay
          </button>
        ) : null}
      </div>
      <span role="status" className="sr-only">
        {approval === 'approved'
          ? 'You approved the mail request. It can proceed to execution.'
          : approval === 'denied'
            ? 'You denied the mail request. It stopped before execution.'
            : ''}
      </span>
    </figure>
  );
}
