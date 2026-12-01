import { useEffect, useRef, useState } from 'react';
import { useViewportMotion } from '@/hooks/useViewportMotion';

type DecisionState = 'awaiting' | 'verifying' | 'approved' | 'denied';

interface SyntheticRequest {
  readonly tool: string;
  readonly destination: string;
  readonly payload: string;
  readonly digest: string;
  readonly riskLabel: string;
}

const REQUESTS: readonly SyntheticRequest[] = [
  {
    tool: 'mail_sender.send_email',
    destination: 'billing@lakeview.example',
    payload: '{"to":"[EMAIL_1]","amt":"48,500"}',
    digest: 'c7f4..9031',
    riskLabel: 'R4, High risk',
  },
  {
    tool: 'filesystem.delete_path',
    destination: '/exports/nov_recon.csv',
    payload: '{"path":".../nov_recon.csv"}',
    digest: '91e3..f611',
    riskLabel: 'R2, Tainted',
  },
] as const;

export function HumanAuthorizationViz() {
  const containerRef = useRef<HTMLDivElement>(null);
  const { isAnimating } = useViewportMotion(containerRef);
  const [reqIdx, setReqIdx] = useState(0);
  const [decision, setDecision] = useState<DecisionState>('awaiting');
  const [manualOverride, setManualOverride] = useState(false);

  useEffect(() => {
    if (!isAnimating || manualOverride) return undefined;

    const timer = window.setTimeout(
      () => {
        if (decision === 'awaiting') {
          setDecision('verifying');
        } else if (decision === 'verifying') {
          setDecision(reqIdx === 0 ? 'approved' : 'denied');
        } else {
          setDecision('awaiting');
          setReqIdx((prev) => (prev + 1) % REQUESTS.length);
        }
      },
      decision === 'awaiting' ? 2500 : decision === 'verifying' ? 900 : 2400,
    );

    return () => window.clearTimeout(timer);
  }, [decision, isAnimating, manualOverride, reqIdx]);

  useEffect(() => {
    if (!manualOverride) return undefined;
    const resume = window.setTimeout(() => {
      setManualOverride(false);
    }, 6000);
    return () => window.clearTimeout(resume);
  }, [manualOverride, decision]);

  const req = REQUESTS[reqIdx] ?? REQUESTS[0];
  if (!req) return null;

  const handleDecision = (target: 'approved' | 'denied') => {
    setManualOverride(true);
    setDecision(target);
  };

  const handleReset = () => {
    setManualOverride(true);
    setDecision('awaiting');
    setReqIdx((prev) => (prev + 1) % REQUESTS.length);
  };

  return (
    <div ref={containerRef} className="relative flex h-[230px] flex-col rounded-none bg-[#0a0a0a]">
      {/* Request header */}
      <div className="flex h-7 shrink-0 items-center justify-between gap-2">
        <span className="truncate text-[11px] font-medium text-white">{req.tool}</span>
        <span className="shrink-0 rounded-none text-[10px] text-[#a1a1aa]">{req.riskLabel}</span>
      </div>

      {/* Destination & payload preview */}
      <div className="flex min-h-0 flex-1 flex-col justify-between py-2">
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] text-[#71717a]">Destination</span>
            <span className="truncate text-[10.5px] text-[#d4d4d8]">{req.destination}</span>
          </div>

          <div className="rounded-none bg-white/[0.03] px-2.5 py-2 text-[10.5px] leading-snug text-[#d4d4d8]">
            <div className="truncate">{req.payload}</div>
            <div className="mt-1 text-[9.5px] text-[#71717a] tabular-nums">sha256:{req.digest}</div>
          </div>
        </div>

        {/* Semantic decision status text only */}
        <div className="text-[11.5px] text-[#71717a]">
          {decision === 'awaiting' ? (
            <>
              <span className="text-amber-300">Pending</span>: awaiting review
            </>
          ) : null}
          {decision === 'verifying' ? (
            <>
              <span className="text-[#a5d8ff]">Verifying</span>: binding digest
            </>
          ) : null}
          {decision === 'approved' ? (
            <>
              <span className="text-[#38bdf8]">Approved</span>: dispatched once
            </>
          ) : null}
          {decision === 'denied' ? (
            <>
              <span className="text-rose-400">Denied</span>: blocked before dispatch
            </>
          ) : null}
        </div>
      </div>

      {/* Monochrome action buttons */}
      <div className="flex h-8 shrink-0 items-center gap-2">
        {decision === 'awaiting' || decision === 'verifying' ? (
          <>
            <button
              type="button"
              onClick={() => handleDecision('denied')}
              className="h-6 flex-1 cursor-pointer rounded-none bg-white/[0.04] text-[11px] text-[#a1a1aa] transition-colors hover:bg-white/[0.1] hover:text-white"
            >
              Deny
            </button>
            <button
              type="button"
              onClick={() => handleDecision('approved')}
              className="h-6 flex-1 cursor-pointer rounded-none bg-white/[0.08] text-[11px] text-white transition-colors hover:bg-white/[0.14]"
            >
              Approve
            </button>
          </>
        ) : (
          <button
            type="button"
            onClick={handleReset}
            className="h-6 w-full cursor-pointer rounded-none bg-white/[0.06] text-[11px] text-[#d4d4d8] transition-colors hover:bg-white/[0.12] hover:text-white"
          >
            Next request
          </button>
        )}
      </div>
    </div>
  );
}
