import { RotateCw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useViewportMotion } from '@/hooks/useViewportMotion';

const SCRAMBLE_GLYPHS = 'X#0=+%*@8';

interface FieldMapping {
  readonly id: string;
  readonly keyName: string;
  readonly localValue: string;
  readonly handle: string;
}

const MAPPINGS: readonly FieldMapping[] = [
  {
    id: 'person',
    keyName: 'patient',
    localValue: 'Aarav Sharma',
    handle: '[PERSON_1]',
  },
  {
    id: 'acct',
    keyName: 'account',
    localValue: '4401928371',
    handle: '[ACCT_1]',
  },
  {
    id: 'email',
    keyName: 'contact',
    localValue: 'billing@lakeview.example',
    handle: '[EMAIL_1]',
  },
] as const;

function computeMorphedToken(
  source: string,
  target: string,
  progress: number,
  seed: number,
): string {
  if (progress <= 0) return source;
  if (progress >= 1) return target;

  const length = Math.round(source.length + (target.length - source.length) * progress);
  let output = '';
  for (let i = 0; i < length; i++) {
    const threshold = (i + 1) / Math.max(1, length);
    if (progress >= threshold * 0.85 + 0.12) {
      output += target[i] ?? '';
    } else {
      const glyphIdx = Math.floor((progress * 19 + i * 7 + seed * 3) % SCRAMBLE_GLYPHS.length);
      output += SCRAMBLE_GLYPHS[glyphIdx] ?? '*';
    }
  }
  return output;
}

export function DataMinimizationViz() {
  const containerRef = useRef<HTMLDivElement>(null);
  const replayTimerRef = useRef<number | null>(null);
  const { isAnimating } = useViewportMotion(containerRef);
  const [step, setStep] = useState(14);
  const [manualOverride, setManualOverride] = useState(false);

  useEffect(() => {
    return () => {
      if (replayTimerRef.current !== null) {
        window.clearTimeout(replayTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (!isAnimating || manualOverride) return undefined;

    if (step === 0) {
      const pauseRaw = window.setTimeout(() => setStep(1), 1650);
      return () => window.clearTimeout(pauseRaw);
    }
    if (step >= 14) {
      const pauseCloaked = window.setTimeout(() => setStep(0), 2700);
      return () => window.clearTimeout(pauseCloaked);
    }

    const frameTimer = window.setTimeout(() => {
      setStep((prev) => prev + 1);
    }, 55);
    return () => window.clearTimeout(frameTimer);
  }, [isAnimating, manualOverride, step]);

  useEffect(() => {
    if (!manualOverride) return undefined;
    if (step > 0 && step < 14) {
      const stepTimer = window.setTimeout(() => {
        setStep((prev) => prev + 1);
      }, 50);
      return () => window.clearTimeout(stepTimer);
    }
    const resumeTimer = window.setTimeout(() => {
      setManualOverride(false);
    }, 5000);
    return () => window.clearTimeout(resumeTimer);
  }, [manualOverride, step]);

  const overallProgress = step / 14;
  const isCloaked = step >= 14;
  const isMorphing = step > 0 && step < 14;

  const triggerReplay = () => {
    if (replayTimerRef.current !== null) {
      window.clearTimeout(replayTimerRef.current);
    }
    setManualOverride(true);
    setStep(0);
    replayTimerRef.current = window.setTimeout(() => {
      replayTimerRef.current = null;
      setStep(1);
    }, 120);
  };

  return (
    <div
      ref={containerRef}
      className="relative flex h-[340px] flex-col rounded-none bg-[#0a0a0a] lg:h-[350px]"
    >
      {/* Header */}
      <div className="flex h-7 shrink-0 items-center justify-between gap-2">
        <span className="truncate text-[11.5px] text-[#a1a1aa]">Local vault to MCP host</span>
        <button
          type="button"
          onClick={triggerReplay}
          className="inline-flex h-5 shrink-0 cursor-pointer items-center gap-1 rounded-none bg-white/[0.06] px-2 text-[10.5px] text-[#d4d4d8] transition-colors hover:bg-white/[0.12] hover:text-white"
        >
          <RotateCw className="h-2.5 w-2.5 text-[#a1a1aa]" />
          <span>Replay</span>
        </button>
      </div>

      {/* Inner split comparison */}
      <div className="flex min-h-0 flex-1 flex-col justify-between py-2">
        {/* Local machine JSON */}
        <div className="rounded-none bg-white/[0.025] p-2.5">
          <div className="mb-1.5 flex items-center justify-between text-[10.5px] text-[#71717a]">
            <span>Local record</span>
            <span>stays on device</span>
          </div>
          <pre className="overflow-hidden text-[10.5px] leading-[1.48] text-[#71717a] tabular-nums">
            <code>
              {`{\n`}
              {MAPPINGS.map((m) => (
                <span key={m.id} className="block truncate">
                  {'  '}
                  <span className="text-[#71717a]">{`"${m.keyName}"`}</span>
                  {`: `}
                  <span className="text-[#e4e4e7]">{`"${m.localValue}"`}</span>
                  {`,`}
                </span>
              ))}
              <span className="block truncate">
                {'  '}
                <span className="text-[#71717a]">{`"amount"`}</span>
                {`: `}
                <span className="text-[#a1a1aa]">{`"Rs 48,500"`}</span>
              </span>
              {`}`}
            </code>
          </pre>
        </div>

        {/* Animated token-substitution connectors (sharp square pulse, zero borders/pills) */}
        <div className="relative flex items-center justify-between gap-2 py-1">
          <svg
            aria-hidden="true"
            viewBox="0 0 180 28"
            className="h-7 w-full overflow-visible"
            preserveAspectRatio="none"
          >
            {[30, 90, 150].map((x) => (
              <g key={x}>
                <line
                  x1={x}
                  y1={0}
                  x2={x}
                  y2={28}
                  stroke={isMorphing ? 'rgba(255,255,255,0.4)' : 'rgba(255,255,255,0.16)'}
                  strokeWidth="1"
                  strokeDasharray="2 2"
                />
                <rect
                  x={x - 1.5}
                  y={isMorphing ? 4 + overallProgress * 18 : isCloaked ? 20 : 4}
                  width="3"
                  height="3"
                  fill={isMorphing || isCloaked ? '#ffffff' : '#71717a'}
                />
              </g>
            ))}
          </svg>
          <span
            className={`shrink-0 text-[10.5px] ${isCloaked ? 'text-[#38bdf8]' : 'text-[#71717a]'}`}
          >
            {isMorphing ? 'Masking' : isCloaked ? 'Cloaked' : 'Uncloaked'}
          </span>
        </div>

        {/* Cloaked MCP Host JSON */}
        <div className="rounded-none bg-white/[0.025] p-2.5">
          <div className="mb-1.5 flex items-center justify-between text-[10.5px] text-[#71717a]">
            <span>MCP host payload</span>
            <span className="text-[10px] text-[#71717a]">sess_8f2a</span>
          </div>
          <pre className="overflow-hidden text-[10.5px] leading-[1.48] text-[#71717a] tabular-nums">
            <code>
              {`{\n`}
              {MAPPINGS.map((m, idx) => {
                const rowProgress = Math.min(1, Math.max(0, (overallProgress - idx * 0.14) / 0.72));
                const rendered = computeMorphedToken(m.localValue, m.handle, rowProgress, idx + 1);
                const settled = rowProgress >= 1;

                return (
                  <span key={m.id} className="block truncate">
                    {'  '}
                    <span className="text-[#71717a]">{`"${m.keyName}"`}</span>
                    {`: `}
                    <span
                      className={
                        settled
                          ? 'text-[#38bdf8]'
                          : rowProgress > 0
                            ? 'text-white'
                            : 'text-[#e4e4e7]'
                      }
                    >
                      {`"${rendered}"`}
                    </span>
                    {`,`}
                  </span>
                );
              })}
              <span className="block truncate">
                {'  '}
                <span className="text-[#71717a]">{`"amount"`}</span>
                {`: `}
                <span className="text-[#d4d4d8]">{`"Rs 48,500"`}</span>
              </span>
              {`}`}
            </code>
          </pre>
        </div>
      </div>

      {/* Explicit non-anonymization footer note */}
      <div className="flex h-6 shrink-0 items-center text-[10.5px] text-[#71717a]">
        <span className="truncate">Session handles only, not formal anonymization</span>
      </div>
    </div>
  );
}
