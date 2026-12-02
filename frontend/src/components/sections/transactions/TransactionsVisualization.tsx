import { useCallback, useEffect, useRef, useState } from 'react';
import { useViewportMotion } from '../../../hooks/useViewportMotion';
import {
  LIFECYCLE_STAGES,
  MATRIX_COLS,
  MATRIX_ROWS,
  PARTICLE_SPECS,
  STAGE_START_TIMES_MS,
  TOTAL_CYCLE_MS,
  resolvePhaseAtTime,
  type LifecycleStageMeta,
  type ParticlePhaseId,
} from './transactionData';

function clamp01(value: number): number {
  return Math.max(0, Math.min(1, value));
}

function easeOutCubic(t: number): number {
  const k = clamp01(t);
  return 1 - Math.pow(1 - k, 3);
}

function easeInOutCubic(t: number): number {
  const k = clamp01(t);
  return k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
}

function hexToRgb(hex: string): readonly [number, number, number] {
  const clean = hex.replace('#', '');
  const r = Number.parseInt(clean.slice(0, 2), 16) || 228;
  const g = Number.parseInt(clean.slice(2, 4), 16) || 228;
  const b = Number.parseInt(clean.slice(4, 6), 16) || 231;
  return [r, g, b];
}

function mixColor(hexA: string, hexB: string, t: number, alpha = 1): string {
  const k = clamp01(t);
  const [ar, ag, ab] = hexToRgb(hexA);
  const [br, bg, bb] = hexToRgb(hexB);
  const r = Math.round(ar + (br - ar) * k);
  const g = Math.round(ag + (bg - ag) * k);
  const b = Math.round(ab + (bb - ab) * k);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

const MUTATED_BLUE_HEX = '#7dd3fc';
const MUTATED_BRIGHT_HEX = '#bae6fd';
const SNAPSHOT_TINT_HEX = '#a1a1aa';

interface ClusterGeometry {
  readonly isStacked: boolean;
  readonly pitch: number;
  readonly square: number;
  readonly clusterW: number;
  readonly clusterH: number;
  readonly centerX: number;
  readonly centerY: number;
  readonly snapX: number;
  readonly snapY: number;
  readonly activeX: number;
  readonly activeY: number;
}

function computeClusterGeometry(width: number, height: number): ClusterGeometry {
  const isStacked = width < 640;

  if (isStacked) {
    const pitch = Math.max(7, Math.min(13, Math.floor((width - 48) / (MATRIX_COLS + 4.5))));
    const square = Math.max(4, Math.round(pitch * 0.62));
    const clusterW = MATRIX_COLS * pitch;
    const clusterH = MATRIX_ROWS * pitch;
    const centerX = Math.round((width - clusterW) / 2);
    const midY = Math.round((height - clusterH) / 2) - 8;
    const topY = Math.max(22, Math.round(height * 0.24 - clusterH / 2));
    const bottomY = Math.min(height - clusterH - 36, Math.round(height * 0.72 - clusterH / 2));

    return {
      isStacked: true,
      pitch,
      square,
      clusterW,
      clusterH,
      centerX,
      centerY: midY,
      snapX: centerX,
      snapY: topY,
      activeX: centerX,
      activeY: bottomY,
    };
  }

  const pitch = Math.max(10, Math.min(19, Math.floor(width * 0.0145)));
  const square = Math.max(6, Math.round(pitch * 0.62));
  const clusterW = MATRIX_COLS * pitch;
  const clusterH = MATRIX_ROWS * pitch;
  const centerX = Math.round((width - clusterW) / 2);
  const centerY = Math.round((height - clusterH) / 2) - 8;

  // Center both left (Preserved snapshot) and right (Active resource) clusters across the viewport.
  const horizontalGap = Math.max(64, Math.round(width * 0.14));
  const pairTotalW = clusterW * 2 + horizontalGap + pitch * 3.5;
  const leftStart = Math.max(16, Math.round((width - pairTotalW) / 2));
  const snapX = leftStart;
  const activeX = leftStart + clusterW + horizontalGap;

  return {
    isStacked: false,
    pitch,
    square,
    clusterW,
    clusterH,
    centerX,
    centerY,
    snapX,
    snapY: centerY,
    activeX,
    activeY: centerY,
  };
}

function drawScene(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  elapsedMs: number,
): void {
  ctx.clearRect(0, 0, width, height);

  const geom = computeClusterGeometry(width, height);
  const { stage, localProgress } = resolvePhaseAtTime(elapsedMs);
  const phase = stage.id;

  // Compute snapshot split interpolation and per-group mutation factors (0 = pre-state, 1 = mutated).
  let splitT = 1;
  let snapshotPresence = 1;
  let m1 = 0;
  let m2 = 0;
  let m3 = 0;
  let scanProgress: number | null = null;
  let restoredScanProgress: number | null = null;

  if (phase === 'original') {
    splitT = 0;
    snapshotPresence = 0;
  } else if (phase === 'snapshot') {
    splitT = easeOutCubic(localProgress);
    snapshotPresence = clamp01(localProgress * 1.4);
  } else if (phase === 'mutate') {
    m1 = easeInOutCubic((localProgress - 0.04) / 0.28);
    m2 = easeInOutCubic((localProgress - 0.34) / 0.3);
    m3 = easeInOutCubic((localProgress - 0.66) / 0.28);
  } else if (phase === 'commit') {
    m1 = 1;
    m2 = 1;
    m3 = 1;
  } else if (phase === 'verify') {
    m1 = 1;
    m2 = 1;
    m3 = 1;
    scanProgress = clamp01(localProgress);
  } else if (phase === 'rollback') {
    // Reconstruct in strict reverse mutation order: Group 3 -> Group 2 -> Group 1.
    m3 = 1 - easeInOutCubic(localProgress / 0.31);
    m2 = 1 - easeInOutCubic((localProgress - 0.34) / 0.31);
    m1 = 1 - easeInOutCubic((localProgress - 0.67) / 0.33);
  } else if (phase === 'restored') {
    restoredScanProgress = localProgress < 0.45 ? clamp01(localProgress / 0.45) : null;
  }

  const currentSnapOriginX = geom.centerX + (geom.snapX - geom.centerX) * splitT;
  const currentSnapOriginY = geom.centerY + (geom.snapY - geom.centerY) * splitT;
  const currentActiveOriginX = geom.centerX + (geom.activeX - geom.centerX) * splitT;
  const currentActiveOriginY = geom.centerY + (geom.activeY - geom.centerY) * splitT;

  // 1. Draw Preserved Snapshot cluster (strictly immutable once captured).
  if (snapshotPresence > 0.01) {
    for (const p of PARTICLE_SPECS) {
      if (p.kind !== 'core') {
        continue;
      }

      const px = Math.round(currentSnapOriginX + p.col * geom.pitch);
      const py = Math.round(currentSnapOriginY + p.row * geom.pitch);
      const baseAlpha = 0.68 * snapshotPresence;

      let highlight = 0;
      const activeScan = scanProgress ?? restoredScanProgress;
      if (activeScan !== null) {
        const colNorm = p.col / Math.max(1, MATRIX_COLS - 1);
        const dist = Math.abs(colNorm - activeScan);
        if (dist < 0.09) {
          highlight = 1 - dist / 0.09;
        }
      }

      ctx.fillStyle = mixColor(
        p.baseTone,
        highlight > 0.15 ? '#e4e4e7' : SNAPSHOT_TINT_HEX,
        0.25,
        Math.min(0.95, baseAlpha + highlight * 0.25),
      );
      ctx.fillRect(px, py, geom.square, geom.square);
    }

    // Verification scan hairline across snapshot during verify / initial restored sweep.
    const snapScan = scanProgress ?? restoredScanProgress;
    if (snapScan !== null) {
      const scanX = Math.round(
        currentSnapOriginX + snapScan * (geom.clusterW - geom.pitch + geom.square),
      );
      ctx.fillStyle = 'rgba(165, 216, 255, 0.55)';
      ctx.fillRect(
        scanX,
        currentSnapOriginY - 6,
        1.5,
        geom.clusterH - geom.pitch + geom.square + 12,
      );
    }
  }

  // 2. Draw Active Resource cluster with deterministic group mutations and LIFO reconstruction.
  for (const p of PARTICLE_SPECS) {
    const groupFactor = p.group === 1 ? m1 : p.group === 2 ? m2 : p.group === 3 ? m3 : 0;

    if (p.mutatesVia === 'appear' && groupFactor <= 0.01) {
      continue;
    }

    let sizeScale = 1;
    if (p.mutatesVia === 'disappear') {
      sizeScale = 1 - groupFactor;
    } else if (p.mutatesVia === 'appear') {
      sizeScale = groupFactor;
    }

    if (sizeScale <= 0.02) {
      continue;
    }

    const drawCol = p.col + (p.mutatedCol - p.col) * groupFactor;
    const drawRow = p.row + (p.mutatedRow - p.row) * groupFactor;

    // Gentle deterministic arc offset during Group 1 and Group 3 transfers makes reverse ordering unmistakable.
    const arcLift =
      p.mutatesVia === 'move' || p.mutatesVia === 'shift'
        ? Math.sin(groupFactor * Math.PI) * (p.group === 1 ? -10 : 10)
        : 0;

    const sqSize = Math.max(1, Math.round(geom.square * sizeScale));
    const inset = (geom.square - sqSize) / 2;
    const px = Math.round(currentActiveOriginX + drawCol * geom.pitch + inset);
    const py = Math.round(currentActiveOriginY + drawRow * geom.pitch + inset + arcLift);

    let activeScanBoost = 0;
    const activeBeam = scanProgress ?? restoredScanProgress;
    if (activeBeam !== null) {
      const colNorm = Math.min(1.15, drawCol / Math.max(1, MATRIX_COLS - 1));
      const dist = Math.abs(colNorm - activeBeam);
      if (dist < 0.09) {
        activeScanBoost = 1 - dist / 0.09;
      }
    }

    const blueMix = p.mutatesVia === 'appear' ? 1 : clamp01(groupFactor * 1.15);
    const targetHex =
      activeScanBoost > 0.2 && groupFactor > 0.1 ? MUTATED_BRIGHT_HEX : MUTATED_BLUE_HEX;
    const alpha =
      (p.mutatesVia === 'appear' ? 0.92 * sizeScale : 0.96 * sizeScale) + activeScanBoost * 0.04;

    ctx.fillStyle = mixColor(p.baseTone, targetHex, blueMix, Math.min(1, alpha));
    ctx.fillRect(px, py, sqSize, sqSize);
  }

  // Active verification beam across the Active resource.
  const activeBeam = scanProgress ?? restoredScanProgress;
  if (activeBeam !== null) {
    const activeSpan =
      phase === 'verify'
        ? geom.clusterW + geom.pitch * 3.2 - geom.square
        : geom.clusterW - geom.pitch + geom.square;
    const beamX = Math.round(currentActiveOriginX + activeBeam * activeSpan);
    ctx.fillStyle = 'rgba(125, 211, 252, 0.8)';
    ctx.fillRect(
      beamX,
      currentActiveOriginY - 8,
      1.5,
      geom.clusterH - geom.pitch + geom.square + 16,
    );
  }

  // 3. Minimal contextual labels directly beneath particle clusters (Geist, zero chrome).
  ctx.font = "500 12px 'Geist Variable', 'Geist', sans-serif";
  ctx.textBaseline = 'top';

  if (snapshotPresence > 0.3) {
    const snapLabelY = currentSnapOriginY + geom.clusterH + (geom.isStacked ? 4 : 8);
    ctx.fillStyle = `rgba(140, 140, 150, ${0.9 * snapshotPresence})`;
    ctx.textAlign = 'left';
    ctx.fillText('Preserved snapshot', currentSnapOriginX, snapLabelY);

    const activeLabelY = currentActiveOriginY + geom.clusterH + (geom.isStacked ? 4 : 8);
    ctx.fillStyle = phase === 'restored' ? '#dceeff' : '#d4d4d8';
    ctx.textAlign = 'left';
    const activeCaption = phase === 'restored' ? 'Restored resource' : 'Active resource';
    ctx.fillText(activeCaption, currentActiveOriginX, activeLabelY);
  } else {
    const centerLabelY = currentActiveOriginY + geom.clusterH + 8;
    ctx.fillStyle = '#d4d4d8';
    ctx.textAlign = 'left';
    ctx.fillText('Local resource', currentActiveOriginX, centerLabelY);
  }
}

export function TransactionsVisualization() {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const { isAnimating, isInView, prefersReducedMotion } = useViewportMotion(containerRef);

  const [displayPhase, setDisplayPhase] = useState<LifecycleStageMeta>(
    () =>
      LIFECYCLE_STAGES[0] ?? {
        id: 'original',
        label: 'Original state',
        summary: 'Structured local R2 resource prior to execution.',
        durationMs: 1650,
      },
  );
  const [reducedPhaseId, setReducedPhaseId] = useState<'commit' | 'restored'>('commit');
  const [holdAfterRestore, setHoldAfterRestore] = useState(false);

  const elapsedMsRef = useRef(0);
  const hasEnteredViewRef = useRef(false);
  const stageCaptionRef = useRef<HTMLDivElement>(null);
  const [keyboardOnAction, setKeyboardOnAction] = useState(false);

  const jumpToPhase = useCallback((phaseId: ParticlePhaseId, shouldHoldAtEnd = false) => {
    stageCaptionRef.current?.focus({ preventScroll: true });
    const targetMs = STAGE_START_TIMES_MS[phaseId] ?? 0;
    elapsedMsRef.current = targetMs;
    setHoldAfterRestore(shouldHoldAtEnd);
    const meta = resolvePhaseAtTime(targetMs).stage;
    setDisplayPhase(meta);
    if (phaseId === 'commit' || phaseId === 'restored') {
      setReducedPhaseId(phaseId);
    }

    const canvas = canvasRef.current;
    if (canvas) {
      const ctx = canvas.getContext('2d');
      const rect = canvas.getBoundingClientRect();
      if (ctx && rect.width > 0 && rect.height > 0) {
        drawScene(ctx, rect.width, rect.height, targetMs);
      }
    }
  }, []);

  // Sync backing store resolution cleanly across window and container resizes.
  useEffect(() => {
    const canvas = canvasRef.current;
    const wrapper = canvas?.parentElement;
    if (!canvas || !wrapper) {
      return;
    }

    const updateCanvasSize = () => {
      const rect = wrapper.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) {
        return;
      }
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
      const ctx = canvas.getContext('2d');
      if (ctx) {
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        const renderMs = prefersReducedMotion
          ? STAGE_START_TIMES_MS[reducedPhaseId]
          : elapsedMsRef.current;
        drawScene(ctx, rect.width, rect.height, renderMs);
      }
    };

    updateCanvasSize();
    const observer = new ResizeObserver(updateCanvasSize);
    observer.observe(wrapper);

    return () => {
      observer.disconnect();
    };
  }, [prefersReducedMotion, reducedPhaseId]);

  // Automatically start the execution lifecycle on initial viewport entry and run deterministic RAF loop.
  useEffect(() => {
    if (isInView && !hasEnteredViewRef.current) {
      hasEnteredViewRef.current = true;
      elapsedMsRef.current = 0;
    }

    if (prefersReducedMotion) {
      const canvas = canvasRef.current;
      if (canvas) {
        const ctx = canvas.getContext('2d');
        const rect = canvas.getBoundingClientRect();
        if (ctx && rect.width > 0 && rect.height > 0) {
          drawScene(ctx, rect.width, rect.height, STAGE_START_TIMES_MS[reducedPhaseId]);
        }
      }
      return;
    }

    const restoreStopMs = STAGE_START_TIMES_MS.restored + 1450;
    if (
      !isAnimating ||
      keyboardOnAction ||
      (holdAfterRestore && elapsedMsRef.current >= restoreStopMs)
    ) {
      return;
    }

    let rafId = 0;
    let lastNow = performance.now();

    const frameLoop = (now: number) => {
      const dt = Math.min(48, Math.max(0, now - lastNow));
      lastNow = now;

      let nextElapsed = elapsedMsRef.current + dt;

      // If user initiated Undo, rest steadily on Verified Restoration until Replay is clicked.
      const finishedRestoring = holdAfterRestore && nextElapsed >= restoreStopMs;
      if (finishedRestoring) {
        nextElapsed = restoreStopMs;
      } else if (nextElapsed >= TOTAL_CYCLE_MS) {
        nextElapsed = nextElapsed % TOTAL_CYCLE_MS;
      }

      elapsedMsRef.current = nextElapsed;

      const resolved = resolvePhaseAtTime(nextElapsed);
      setDisplayPhase((prev) => (prev.id === resolved.stage.id ? prev : resolved.stage));

      const canvas = canvasRef.current;
      if (canvas) {
        const ctx = canvas.getContext('2d');
        const rect = canvas.getBoundingClientRect();
        if (ctx && rect.width > 0 && rect.height > 0) {
          drawScene(ctx, rect.width, rect.height, nextElapsed);
        }
      }

      if (!finishedRestoring) rafId = window.requestAnimationFrame(frameLoop);
    };

    rafId = window.requestAnimationFrame(frameLoop);
    return () => {
      window.cancelAnimationFrame(rafId);
    };
  }, [
    holdAfterRestore,
    isAnimating,
    isInView,
    keyboardOnAction,
    prefersReducedMotion,
    reducedPhaseId,
  ]);

  const activeStage = prefersReducedMotion
    ? resolvePhaseAtTime(STAGE_START_TIMES_MS[reducedPhaseId]).stage
    : displayPhase;

  const showUndoControl = activeStage.id === 'commit';
  const showReplayControl = activeStage.id === 'restored';

  return (
    <div
      ref={containerRef}
      className="w-full"
      aria-label="Deterministic transaction particle lifecycle demonstration"
    >
      {/* Pure, borderless particle canvas blended directly into near-black #0a0a0a ground */}
      <div className="relative h-[420px] w-full sm:h-[360px] lg:h-[400px]">
        <canvas
          ref={canvasRef}
          className="block h-full w-full"
          role="img"
          aria-label="Animated square particles representing local R2 resource snapshot capture, mutation, verification, reverse rollback, and verified restoration"
        />
      </div>

      {/* Minimal contextual stage caption and contextual Undo / Replay action */}
      <div className="mt-4 flex min-h-[44px] flex-wrap items-center justify-between gap-4">
        <div ref={stageCaptionRef} className="min-w-0" tabIndex={-1}>
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="text-[14px] font-medium text-white">{activeStage.label}</span>
            <span className="text-[13.5px] text-[#8c8c96]">{activeStage.summary}</span>
          </div>
          <p className="mt-1 text-[12px] text-[#64646d]">
            Illustrative synthetic R2 state demonstration
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {showUndoControl ? (
            <button
              type="button"
              onFocus={(event) =>
                setKeyboardOnAction(event.currentTarget.matches(':focus-visible'))
              }
              onBlur={() => setKeyboardOnAction(false)}
              onClick={() => jumpToPhase(prefersReducedMotion ? 'restored' : 'verify', true)}
              className="cursor-pointer rounded-none bg-white/[0.08] px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-white/[0.15] focus-visible:bg-white/[0.18]"
            >
              Undo
            </button>
          ) : null}

          {showReplayControl ? (
            <button
              type="button"
              onFocus={(event) =>
                setKeyboardOnAction(event.currentTarget.matches(':focus-visible'))
              }
              onBlur={() => setKeyboardOnAction(false)}
              onClick={() => jumpToPhase(prefersReducedMotion ? 'commit' : 'original', false)}
              className="cursor-pointer rounded-none bg-white/[0.06] px-4 py-2 text-[13px] font-medium text-[#d4d4d8] transition-colors hover:bg-white/[0.12] hover:text-white focus-visible:bg-white/[0.16]"
            >
              Replay
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
