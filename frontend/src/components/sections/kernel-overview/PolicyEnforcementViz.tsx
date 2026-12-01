import { useEffect, useRef, useState } from 'react';
import { useViewportMotion } from '@/hooks/useViewportMotion';

type PolicyOutcome = 'ALLOW' | 'REQUIRE_APPROVAL' | 'HARD_DENY';

interface PolicyScenario {
  readonly outcome: PolicyOutcome;
  readonly shortLabel: string;
  readonly toolCall: string;
  readonly contextTag: string;
}

const SCENARIOS: readonly PolicyScenario[] = [
  {
    outcome: 'ALLOW',
    shortLabel: 'Allow',
    toolCall: 'documents.read',
    contextTag: 'LOCAL_CLOSED, trusted',
  },
  {
    outcome: 'REQUIRE_APPROVAL',
    shortLabel: 'Approval',
    toolCall: 'mail_sender.send',
    contextTag: 'EXTERNAL, [ACCT_1]',
  },
  {
    outcome: 'HARD_DENY',
    shortLabel: 'Deny',
    toolCall: 'notes.export',
    contextTag: 'OPEN_WORLD, tainted',
  },
] as const;

export function PolicyEnforcementViz() {
  const containerRef = useRef<HTMLDivElement>(null);
  const { isAnimating } = useViewportMotion(containerRef);
  const [scenarioIdx, setScenarioIdx] = useState(0);
  const [phase, setPhase] = useState<'incoming' | 'at_gate' | 'resolved'>('resolved');
  const [manualLock, setManualLock] = useState(false);

  useEffect(() => {
    if (!isAnimating || manualLock) return undefined;

    const timer = window.setTimeout(
      () => {
        if (phase === 'incoming') {
          setPhase('at_gate');
        } else if (phase === 'at_gate') {
          setPhase('resolved');
        } else {
          setPhase('incoming');
          setScenarioIdx((prev) => (prev + 1) % SCENARIOS.length);
        }
      },
      phase === 'incoming' ? 520 : phase === 'at_gate' ? 700 : 1900,
    );

    return () => window.clearTimeout(timer);
  }, [isAnimating, manualLock, phase]);

  useEffect(() => {
    if (!manualLock) return undefined;
    const resume = window.setTimeout(() => {
      setManualLock(false);
    }, 5500);
    return () => window.clearTimeout(resume);
  }, [manualLock, scenarioIdx]);

  const current = SCENARIOS[scenarioIdx] ?? SCENARIOS[0];
  if (!current) return null;

  const isHardDeny = current.outcome === 'HARD_DENY';
  const isApproval = current.outcome === 'REQUIRE_APPROVAL';

  let packetLeft = '8%';
  if (phase === 'at_gate') {
    packetLeft = '44%';
  } else if (phase === 'resolved') {
    if (current.outcome === 'ALLOW') packetLeft = '88%';
    else if (current.outcome === 'REQUIRE_APPROVAL') packetLeft = '47%';
    else packetLeft = '37%';
  }

  return (
    <div
      ref={containerRef}
      className="relative flex h-[176px] flex-col rounded-none bg-[#0a0a0a] lg:h-[160px]"
    >
      {/* Top call & monochrome scenario toggles */}
      <div className="flex h-7 shrink-0 items-center justify-between gap-2">
        <span className="truncate text-[10.5px] text-[#d4d4d8]">{current.toolCall}</span>
        <div className="flex shrink-0 items-center gap-1" role="group" aria-label="Policy outcomes">
          {SCENARIOS.map((item, idx) => {
            const active = idx === scenarioIdx;
            return (
              <button
                key={item.outcome}
                type="button"
                aria-pressed={active}
                onClick={() => {
                  setManualLock(true);
                  setScenarioIdx(idx);
                  setPhase('resolved');
                }}
                className={`cursor-pointer rounded-none px-1.5 py-0.5 text-[10.5px] leading-none transition-colors ${
                  active
                    ? 'bg-white/[0.1] text-white'
                    : 'bg-transparent text-[#71717a] hover:text-[#d4d4d8]'
                }`}
              >
                {item.shortLabel}
              </button>
            );
          })}
        </div>
      </div>

      {/* Execution gate track (neutral monochrome geometry, no rounded dots or glows) */}
      <div className="flex flex-1 flex-col justify-center">
        <div className="mb-2 flex items-center justify-between text-[10.5px] text-[#71717a]">
          <span>Request</span>
          <span>Policy gate</span>
          <span>Execute</span>
        </div>

        <div className="relative flex h-5 items-center">
          <div className="h-px w-full bg-white/15" />

          <div
            aria-hidden="true"
            className="absolute top-1/2 left-1/2 h-4 w-px -translate-x-1/2 -translate-y-1/2 bg-white/45"
          />

          <span
            aria-hidden="true"
            style={{ left: packetLeft }}
            className="absolute top-1/2 h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-none bg-white transition-all duration-500"
          />
        </div>
      </div>

      {/* Decision output — semantic colour reserved strictly for outcome status text */}
      <div className="flex h-7 shrink-0 items-center justify-between gap-2">
        <span
          className={`text-[10.5px] font-medium ${
            isHardDeny ? 'text-rose-400' : isApproval ? 'text-amber-300' : 'text-[#38bdf8]'
          }`}
        >
          {current.outcome}
        </span>
        <span className="truncate text-[10px] text-[#71717a]">{current.contextTag}</span>
      </div>
    </div>
  );
}
