import { useEffect, useRef, useState } from 'react';

type DecisionState = 'awaiting' | 'approved' | 'denied';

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
    payload: '{"to":"billing@lakeview.example","amt":"48,500"}',
    digest: 'c7f4..9031',
    riskLabel: 'R4, High risk',
  },
  {
    tool: 'filesystem.delete_path',
    destination: '/exports/nov_recon.csv',
    payload: '{"path":"/exports/nov_recon.csv"}',
    digest: '91e3..f611',
    riskLabel: 'R2, Tainted',
  },
] as const;

export function HumanAuthorizationViz() {
  const actionRef = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  const [reqIdx, setReqIdx] = useState(0);
  const [decision, setDecision] = useState<DecisionState>('awaiting');

  useEffect(() => {
    if (restoreFocus.current) {
      restoreFocus.current = false;
      actionRef.current?.focus();
    }
  }, [decision, reqIdx]);
  const req = REQUESTS[reqIdx] ?? REQUESTS[0];
  if (!req) return null;

  const handleDecision = (target: 'approved' | 'denied') => {
    restoreFocus.current = true;
    setDecision(target);
  };

  const handleReset = () => {
    restoreFocus.current = true;
    setDecision('awaiting');
    setReqIdx((prev) => (prev + 1) % REQUESTS.length);
  };

  return (
    <div className="relative flex min-h-[230px] flex-col rounded-none bg-[#0a0a0a]">
      {/* Request header */}
      <div className="flex h-7 shrink-0 items-center justify-between gap-2">
        <span className="text-[11px] font-medium [overflow-wrap:anywhere] text-white">
          {req.tool}
        </span>
        <span className="shrink-0 rounded-none text-[10px] text-[#a1a1aa]">{req.riskLabel}</span>
      </div>

      {/* Destination & payload preview */}
      <div className="flex min-h-0 flex-1 flex-col justify-between py-2">
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] text-[#71717a]">Destination</span>
            <span className="text-[10.5px] [overflow-wrap:anywhere] text-[#d4d4d8]">
              {req.destination}
            </span>
          </div>

          <div className="rounded-none bg-white/[0.03] px-2.5 py-2 text-[10.5px] leading-snug text-[#d4d4d8]">
            <div className="[overflow-wrap:anywhere]">{req.payload}</div>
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
          {decision === 'approved' ? (
            <>
              <span className="text-[#38bdf8]">Approved</span>: digest verified, dispatched once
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
        {decision === 'awaiting' ? (
          <>
            <button
              type="button"
              ref={actionRef}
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
            ref={actionRef}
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
