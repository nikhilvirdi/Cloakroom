import { RotateCcw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useViewportMotion } from '@/hooks/useViewportMotion';

interface TimelineStage {
  readonly id: number;
  readonly label: string;
  readonly meta: string;
  readonly checksum: string;
  readonly statusWord: string;
  readonly statusDetail: string;
  readonly statusTone: 'neutral' | 'committed' | 'restored';
}

const STAGES: readonly TimelineStage[] = [
  {
    id: 0,
    label: 'Pre-state snapshot',
    meta: 'snap_0047',
    checksum: '3d9a..48aa',
    statusWord: 'Captured',
    statusDetail: 'baseline sealed',
    statusTone: 'neutral',
  },
  {
    id: 1,
    label: 'File mutation',
    meta: 'ledger.db +3 rows, R2',
    checksum: 'pending',
    statusWord: 'Writing',
    statusDetail: 'local mutation staged',
    statusTone: 'neutral',
  },
  {
    id: 2,
    label: 'Committed state',
    meta: 'wal #47',
    checksum: '7b4e..63bb',
    statusWord: 'Committed',
    statusDetail: 'undo ready',
    statusTone: 'committed',
  },
  {
    id: 3,
    label: 'Checksum verification',
    meta: 'current === 7b4e..63bb',
    checksum: '7b4e..63bb',
    statusWord: 'Verifying',
    statusDetail: 'checking post-write hash',
    statusTone: 'neutral',
  },
  {
    id: 4,
    label: 'Successful rollback',
    meta: 'restored === 3d9a..48aa',
    checksum: '3d9a..48aa',
    statusWord: 'Restored',
    statusDetail: 'original state verified',
    statusTone: 'restored',
  },
] as const;

export function TransactionalExecutionViz() {
  const containerRef = useRef<HTMLDivElement>(null);
  const { isAnimating } = useViewportMotion(containerRef);
  const [stageIndex, setStageIndex] = useState(2);
  const [manualPaused, setManualPaused] = useState(false);

  useEffect(() => {
    if (!isAnimating || manualPaused) return undefined;
    const delayMs = stageIndex === 4 ? 3200 : stageIndex === 3 ? 1300 : 2100;
    const timer = window.setTimeout(() => {
      setStageIndex((prev) => (prev + 1) % STAGES.length);
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [isAnimating, manualPaused, stageIndex]);

  useEffect(() => {
    if (!isAnimating || !manualPaused) return undefined;
    const resumeTimer = window.setTimeout(() => {
      setManualPaused(false);
    }, 6500);
    return () => window.clearTimeout(resumeTimer);
  }, [isAnimating, manualPaused, stageIndex]);

  const currentStage = STAGES[stageIndex] ?? STAGES[0];
  if (!currentStage) return null;

  const isRestored = stageIndex === 4;

  const triggerUndoDemo = () => {
    setManualPaused(true);
    if (stageIndex === 4) {
      setStageIndex(0);
      return;
    }
    if (stageIndex < 3) {
      setStageIndex(3);
      return;
    }
    setStageIndex(4);
  };

  const statusColorClass =
    currentStage.statusTone === 'committed'
      ? 'text-[#38bdf8]'
      : currentStage.statusTone === 'restored'
        ? 'text-[#a5d8ff]'
        : 'text-white';

  return (
    <div
      ref={containerRef}
      className="relative flex h-[288px] flex-col rounded-none bg-[#0a0a0a] lg:h-[300px]"
    >
      {/* File identifier & active digest */}
      <div className="flex h-7 shrink-0 items-center justify-between gap-2">
        <span className="truncate text-[11px] text-[#d4d4d8]">finance/ledger.db</span>
        <span className="shrink-0 text-[10.5px] text-[#71717a] tabular-nums">
          {currentStage.checksum}
        </span>
      </div>

      {/* 5-stage vertical file-state timeline */}
      <div className="relative flex flex-1 flex-col justify-between py-2.5">
        {STAGES.map((stage, idx) => {
          const active = idx === stageIndex;
          const completed = idx < stageIndex;
          const restoredHighlight = isRestored && (idx === 0 || idx === 4);

          return (
            <button
              key={stage.id}
              type="button"
              onClick={() => {
                setManualPaused(true);
                setStageIndex(idx);
              }}
              aria-current={active ? 'step' : undefined}
              className="group relative flex w-full cursor-pointer items-start gap-3 text-left"
            >
              {/* Meaningful execution timeline track */}
              {idx < STAGES.length - 1 ? (
                <span
                  aria-hidden="true"
                  className={`absolute top-3.5 left-[3px] h-[calc(100%+6px)] w-px transition-colors duration-300 ${
                    completed ? 'bg-white/35' : 'bg-white/10'
                  }`}
                />
              ) : null}

              {/* Square node marker (border-radius: 0) */}
              <span
                aria-hidden="true"
                className={`relative z-10 mt-1.5 h-[7px] w-[7px] shrink-0 rounded-none transition-colors duration-300 ${
                  active
                    ? 'bg-white'
                    : restoredHighlight
                      ? 'bg-white/60'
                      : completed
                        ? 'bg-white/40'
                        : 'bg-white/15 group-hover:bg-white/35'
                }`}
              />

              <div className="min-w-0 flex-1">
                <div
                  className={`truncate text-[12.5px] leading-tight transition-colors ${
                    active
                      ? 'font-medium text-white'
                      : completed || restoredHighlight
                        ? 'text-[#a1a1aa]'
                        : 'text-[#71717a] group-hover:text-[#a1a1aa]'
                  }`}
                >
                  {stage.label}
                </div>
                <div className="mt-0.5 truncate text-[10px] leading-tight text-[#52525b] tabular-nums">
                  {stage.meta}
                </div>
              </div>
            </button>
          );
        })}
      </div>

      {/* Bottom status & undo trigger */}
      <div className="flex h-8 shrink-0 items-center justify-between gap-2">
        <span
          title={`${currentStage.statusWord}: ${currentStage.statusDetail}`}
          className="truncate text-[11px] text-[#71717a]"
        >
          <span className={statusColorClass}>{currentStage.statusWord}</span>
          {': '}
          {currentStage.statusDetail}
        </span>

        <button
          type="button"
          onClick={triggerUndoDemo}
          className="inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 rounded-none bg-white/[0.06] px-2.5 text-[11px] text-white transition-colors hover:bg-white/[0.12]"
        >
          <RotateCcw className="h-2.5 w-2.5 text-[#a1a1aa]" />
          <span>{isRestored ? 'Replay' : 'Undo'}</span>
        </button>
      </div>
    </div>
  );
}
