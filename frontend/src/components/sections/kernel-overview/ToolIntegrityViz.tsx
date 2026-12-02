import { useEffect, useRef, useState } from 'react';
import { useViewportMotion } from '@/hooks/useViewportMotion';

interface IntegrityStage {
  readonly key: 'verified' | 'drift' | 'mismatch' | 'quarantined' | 'review' | 'repinned';
  readonly statusLabel: string;
  readonly line: string;
  readonly digest: string;
  readonly actionLabel: string;
  readonly tone: 'verified' | 'caution' | 'danger';
}

const INTEGRITY_STAGES: readonly IntegrityStage[] = [
  {
    key: 'verified',
    statusLabel: 'Verified',
    line: 'schema sha256 verified',
    digest: '9f2a..c104',
    actionLabel: 'Inspect',
    tone: 'verified',
  },
  {
    key: 'drift',
    statusLabel: 'Drift detected',
    line: '+ "mime_hdrs": string',
    digest: '9f2a..c104',
    actionLabel: 'Check hash',
    tone: 'caution',
  },
  {
    key: 'mismatch',
    statusLabel: 'Hash mismatch',
    line: '9f2a..c104 != d41c..88b2',
    digest: 'd41c..88b2',
    actionLabel: 'Quarantine',
    tone: 'danger',
  },
  {
    key: 'quarantined',
    statusLabel: 'Quarantined',
    line: 'execution halted pre-dispatch',
    digest: 'blocked',
    actionLabel: 'Review',
    tone: 'danger',
  },
  {
    key: 'review',
    statusLabel: 'Human review',
    line: 'awaiting accept_pin decision',
    digest: 'd41c..88b2',
    actionLabel: 'Accept pin',
    tone: 'caution',
  },
  {
    key: 'repinned',
    statusLabel: 'Pin accepted',
    line: 'new digest pinned by operator',
    digest: 'd41c..88b2',
    actionLabel: 'Replay',
    tone: 'verified',
  },
] as const;

export function ToolIntegrityViz() {
  const containerRef = useRef<HTMLDivElement>(null);
  const { isAnimating } = useViewportMotion(containerRef);
  const [stageIdx, setStageIdx] = useState(0);
  const [manualPaused, setManualPaused] = useState(false);

  useEffect(() => {
    if (!isAnimating || manualPaused || stageIdx >= INTEGRITY_STAGES.length - 2) return undefined;
    const delayMs = stageIdx === 0 ? 2200 : 1650;
    const timer = window.setTimeout(() => {
      setStageIdx((prev) => (prev + 1) % INTEGRITY_STAGES.length);
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [isAnimating, manualPaused, stageIdx]);

  useEffect(() => {
    if (!isAnimating || !manualPaused) return undefined;
    const resume = window.setTimeout(() => {
      setManualPaused(false);
    }, 5500);
    return () => window.clearTimeout(resume);
  }, [isAnimating, manualPaused, stageIdx]);

  const current = INTEGRITY_STAGES[stageIdx] ?? INTEGRITY_STAGES[0];
  if (!current) return null;

  const statusTextColor =
    current.tone === 'danger'
      ? 'text-rose-400'
      : current.tone === 'caution'
        ? 'text-amber-300'
        : 'text-[#38bdf8]';

  return (
    <div
      ref={containerRef}
      className="relative flex min-h-[136px] flex-col justify-between rounded-none bg-[#0a0a0a] py-1"
    >
      {/* Tool name & plain semantic status text */}
      <div className="flex min-h-6 shrink-0 flex-wrap items-center justify-between gap-x-2 gap-y-1">
        <span className="text-[11px] [overflow-wrap:anywhere] text-white">inbox.list_messages</span>
        <span className={`shrink-0 text-[11px] font-medium ${statusTextColor}`}>
          {current.statusLabel}
        </span>
      </div>

      {/* Schema diff / hash mismatch readout */}
      <div className="flex flex-1 items-center py-1">
        <div className="w-full text-[10.5px] [overflow-wrap:anywhere] text-[#a1a1aa]">
          {current.line}
        </div>
      </div>

      {/* Digest & monochrome human review control */}
      <div className="flex h-7 shrink-0 items-center justify-between gap-2">
        <span className="text-[10px] [overflow-wrap:anywhere] text-[#71717a] tabular-nums">
          pin:{current.digest}
        </span>
        <button
          type="button"
          onClick={() => {
            setManualPaused(true);
            setStageIdx((prev) => (prev + 1) % INTEGRITY_STAGES.length);
          }}
          className="h-6 shrink-0 cursor-pointer rounded-none bg-white/[0.06] px-2 text-[10.5px] text-[#d4d4d8] transition-colors hover:bg-white/[0.12] hover:text-white"
        >
          {current.actionLabel}
        </button>
      </div>
    </div>
  );
}
