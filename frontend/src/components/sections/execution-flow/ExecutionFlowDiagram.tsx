import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
} from 'react';
import { useViewportMotion } from '../../../hooks/useViewportMotion';
import {
  ARCHITECTURE_EDGES,
  ARCHITECTURE_NODES,
  ARCHITECTURE_ZONES,
  BRANCH_JUNCTIONS,
  DIAGRAM_VIEWBOX,
  EXECUTION_STEPS,
  PIPELINE_STAGES,
  getConnectedNodeIds,
  getIncidentEdgeIds,
  type ArchitectureEdge,
  type ArchitectureNode,
  type ArchitectureNodeId,
  type PipelineStageItem,
  type Point,
  type StatusTone,
} from './flowData';

const FONT_INTER: CSSProperties = {
  fontFamily: "'Inter Variable', 'Inter', sans-serif",
};

const FONT_GEIST_MONO: CSSProperties = {
  fontFamily: "'Geist Mono Variable', 'Geist Mono', monospace",
};

const STATUS_TEXT_COLOR: Record<StatusTone, string> = {
  neutral: '#8c8c96',
  accent: '#7dd3fc',
  caution: '#d4a359',
};

const NODE_MAP = new Map<ArchitectureNodeId, ArchitectureNode>(
  ARCHITECTURE_NODES.map((node) => [node.id, node]),
);

const EDGE_MAP = new Map<string, ArchitectureEdge>(
  ARCHITECTURE_EDGES.map((edge) => [edge.id, edge]),
);

const DISPATCH_EDGE_IDS = [
  'dispatch_inbox',
  'dispatch_mail',
  'dispatch_documents',
  'dispatch_finance',
] as const;

const MOBILE_ZONE_GROUPS: readonly {
  readonly label: string;
  readonly status?: string;
  readonly tone?: StatusTone;
  readonly nodeIds: readonly ArchitectureNodeId[];
}[] = [
  {
    label: 'Human Operator & Untrusted Hosts',
    status: 'UNTRUSTED ZONE',
    tone: 'caution',
    nodeIds: ['human', 'host_a', 'host_b'],
  },
  {
    label: 'Thin IPC Shims',
    nodeIds: ['shim_a', 'shim_b'],
  },
  {
    label: 'cloakd: Deterministic Execution Kernel',
    status: 'TRUSTED, NO LLM',
    tone: 'accent',
    nodeIds: ['listener', 'control_room', 'ledger', 'vault', 'pipeline', 'snapshots'],
  },
  {
    label: 'Isolated Ports (One-Way Imports)',
    nodeIds: ['registry_port', 'policy_port', 'hydrator_gate', 'dispatcher_port', 'snapshot_port'],
  },
  {
    label: 'Downstream MCP Servers',
    nodeIds: ['inbox', 'mail_sender', 'documents', 'finance'],
  },
] as const;

function pointsToSvgPath(points: readonly Point[]): string {
  if (points.length === 0) {
    return '';
  }
  return points.map(([px, py], idx) => `${idx === 0 ? 'M' : 'L'} ${px} ${py}`).join(' ');
}

function samplePolyline(points: readonly Point[], progress: number, reverse = false): Point {
  const clamped = Math.max(0, Math.min(1, reverse ? 1 - progress : progress));
  if (points.length === 0) {
    return [0, 0];
  }
  const first = points[0];
  if (!first || points.length === 1) {
    return first ?? [0, 0];
  }

  let totalLength = 0;
  const segmentLengths: number[] = [];
  for (let i = 0; i < points.length - 1; i += 1) {
    const a = points[i];
    const b = points[i + 1];
    if (!a || !b) {
      segmentLengths.push(0);
      continue;
    }
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    segmentLengths.push(len);
    totalLength += len;
  }

  if (totalLength === 0) {
    return first;
  }

  const targetDist = clamped * totalLength;
  let traversed = 0;

  for (let i = 0; i < segmentLengths.length; i += 1) {
    const segLen = segmentLengths[i] ?? 0;
    const start = points[i];
    const end = points[i + 1];
    if (!start || !end) {
      continue;
    }
    if (traversed + segLen >= targetDist || i === segmentLengths.length - 1) {
      const localT = segLen > 0 ? (targetDist - traversed) / segLen : 0;
      return [start[0] + (end[0] - start[0]) * localT, start[1] + (end[1] - start[1]) * localT];
    }
    traversed += segLen;
  }

  return points[points.length - 1] ?? first;
}

interface Inspection {
  readonly nodeId: ArchitectureNodeId;
  readonly stage?: PipelineStageItem;
}

const R4_DENIAL_INDEX = EXECUTION_STEPS.findIndex((step) => step.id === 't2_denied');

function nextTraceIndex(index: number) {
  const next = (index + 1) % EXECUTION_STEPS.length;
  return next === R4_DENIAL_INDEX ? next + 1 : next;
}

const TRACE_BUTTON =
  'cursor-pointer bg-white/[0.06] px-2.5 py-1 text-[11px] text-[#d4d4d8] transition-colors hover:bg-white/10 hover:text-white aria-disabled:cursor-default aria-disabled:opacity-45';

export function ExecutionFlowDiagram() {
  const containerRef = useRef<HTMLDivElement>(null);
  const { isAnimating, prefersReducedMotion } = useViewportMotion(containerRef);

  const [stepIndex, setStepIndex] = useState(0);
  const [hovered, setHovered] = useState<Inspection | null>(null);
  const [focused, setFocused] = useState<Inspection | null>(null);
  const [selected, setSelected] = useState<Inspection | null>(null);
  const [paused, setPaused] = useState(false);
  const [announcement, setAnnouncement] = useState('');

  const packetRefs = useRef<(SVGRectElement | null)[]>([]);
  const nextStepRef = useRef<HTMLButtonElement>(null);

  const currentStep = EXECUTION_STEPS[stepIndex] ?? EXECUTION_STEPS[0];
  const isAwaitingApproval = currentStep?.requiresApproval === true;
  const inspection = focused ?? hovered ?? selected;
  const inspectedNodeId = inspection?.nodeId ?? null;
  const inspectedStage = inspection?.stage;

  const inspect = (nodeId: ArchitectureNodeId, stage?: PipelineStageItem) => {
    const target = { nodeId, stage };
    return {
      onMouseEnter: () => setHovered(target),
      onMouseLeave: () => setHovered(null),
      onFocus: () => setFocused(target),
      onBlur: () => setFocused(null),
      onClick: () => setSelected(target),
    };
  };

  const dismissInspection = () => {
    setHovered(null);
    setFocused(null);
    setSelected(null);
  };

  const handleInspectionKey = (
    event: KeyboardEvent,
    nodeId: ArchitectureNodeId,
    stage?: PipelineStageItem,
  ) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      const target = { nodeId, stage };
      setFocused(target);
      setSelected(target);
    }
  };

  const showStep = (index: number) => {
    dismissInspection();
    setStepIndex(index);
    const step = EXECUTION_STEPS[index];
    if (step) setAnnouncement(`${step.statusText}. ${step.summary}`);
  };

  const nextStep = () => {
    if (isAwaitingApproval) return;
    setPaused(true);
    showStep(nextTraceIndex(stepIndex));
  };

  const decide = (approved: boolean) => {
    nextStepRef.current?.focus();
    showStep(approved ? nextTraceIndex(stepIndex) : R4_DENIAL_INDEX);
  };

  const activeNodeSet = useMemo(
    () => new Set<ArchitectureNodeId>(currentStep?.activeNodes ?? []),
    [currentStep],
  );
  const activeEdgeSet = useMemo(
    () => new Set<string>(currentStep?.activeEdges ?? []),
    [currentStep],
  );

  const incidentEdgeSet = useMemo(
    () => (inspectedNodeId ? getIncidentEdgeIds(inspectedNodeId) : null),
    [inspectedNodeId],
  );
  const connectedNodeSet = useMemo(
    () => (inspectedNodeId ? getConnectedNodeIds(inspectedNodeId) : null),
    [inspectedNodeId],
  );

  // Continuous RAF step clock updating active packet coordinates directly without per-frame React renders.
  useEffect(() => {
    if (!currentStep || !isAnimating || paused || inspectedNodeId !== null) return undefined;

    if (!packetRefs.current[0]?.getClientRects().length) {
      if (isAwaitingApproval) return undefined;
      const timer = window.setTimeout(
        () => setStepIndex(nextTraceIndex(stepIndex)),
        currentStep.durationMs,
      );
      return () => window.clearTimeout(timer);
    }

    let rafId = 0;
    const stepStart = performance.now();
    const duration = currentStep.durationMs;
    const packets = currentStep.packets;

    const tick = (now: number) => {
      const elapsed = now - stepStart;
      const rawT = Math.min(1, elapsed / duration);
      const easedT = rawT < 0.5 ? 2 * rawT * rawT : 1 - Math.pow(-2 * rawT + 2, 2) / 2;

      for (let i = 0; i < packets.length; i += 1) {
        const pkt = packets[i];
        const el = packetRefs.current[i];
        if (!pkt || !el) {
          continue;
        }
        const edge = EDGE_MAP.get(pkt.edgeId);
        if (!edge) {
          continue;
        }
        const staggerOffset = packets.length > 1 ? (i / packets.length) * 0.16 : 0;
        const localT = Math.max(0, Math.min(1, (easedT - staggerOffset) / (1 - staggerOffset)));
        const [px, py] = samplePolyline(edge.points, localT, pkt.reverse);
        el.setAttribute('x', String(px - 2));
        el.setAttribute('y', String(py - 2));
        el.setAttribute('opacity', localT > 0.02 && localT < 0.98 ? '0.95' : '0.2');
      }

      if (elapsed >= duration) {
        if (!isAwaitingApproval) setStepIndex(nextTraceIndex(stepIndex));
        return;
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => {
      window.cancelAnimationFrame(rafId);
    };
  }, [currentStep, inspectedNodeId, isAnimating, isAwaitingApproval, paused, stepIndex]);

  const inspectedNode = inspectedNodeId ? NODE_MAP.get(inspectedNodeId) : undefined;

  const inspectionDetail = inspectedStage ? (
    <div>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[12px]">
        <span className="font-sans font-medium text-white">
          {inspectedStage.label}: {inspectedStage.title}
        </span>
        <span className="font-mono text-[11px]" style={{ color: STATUS_TEXT_COLOR.accent }}>
          Staged Request Pipeline
        </span>
      </div>
      <p className="mt-1 font-sans text-[13.5px] leading-[1.5] text-[#8c8c96]">
        {inspectedStage.detail}
      </p>
    </div>
  ) : inspectedNode ? (
    <div>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[12px]">
        <span className="font-sans font-medium text-white">{inspectedNode.title}</span>
        <span
          className="font-mono text-[11px]"
          style={{ color: STATUS_TEXT_COLOR[inspectedNode.statusTone ?? 'neutral'] }}
        >
          {inspectedNode.boundary}
        </span>
        <span className="font-sans text-[#64646d]">{inspectedNode.directNeighborsSummary}</span>
      </div>
      <p className="mt-1 font-sans text-[13.5px] leading-[1.5] text-[#8c8c96]">
        {inspectedNode.roleSummary}
      </p>
    </div>
  ) : null;

  const isAnyDispatchHighlighted = DISPATCH_EDGE_IDS.some((id) =>
    incidentEdgeSet ? incidentEdgeSet.has(id) : activeEdgeSet.has(id),
  );
  const isPromptHighlighted = ['human_host_a', 'human_host_b'].some((id) =>
    incidentEdgeSet ? incidentEdgeSet.has(id) : activeEdgeSet.has(id),
  );

  return (
    <div
      ref={containerRef}
      className="flex w-full flex-col select-none"
      onKeyDown={(event) => {
        if (event.key === 'Escape') dismissInspection();
      }}
      aria-label="Interactive Kernel local deterministic execution architecture"
    >
      {/* Trace controls precede the stacked breakdown on narrow screens. */}
      <div className="mb-4 min-h-[78px]">
        {currentStep ? (
          <div>
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[12px]">
              <span className="font-sans font-medium text-[#d4d4d8]">{currentStep.traceName}</span>
              <span className="font-sans text-[#8c8c96]">{currentStep.stageLabel}</span>
              <span
                className="font-mono text-[11px]"
                style={{ color: STATUS_TEXT_COLOR[currentStep.statusTone] }}
              >
                {currentStep.statusText}
              </span>
            </div>
            <p className="mt-1 font-sans text-[13.5px] leading-[1.5] text-[#8c8c96]">
              {currentStep.summary}
            </p>
          </div>
        ) : null}
        <div className="mt-2 flex flex-wrap gap-2">
          {!prefersReducedMotion ? (
            <button
              type="button"
              className={TRACE_BUTTON}
              onClick={() => {
                dismissInspection();
                setPaused((value) => !value);
              }}
            >
              {paused ? 'Play trace' : 'Pause trace'}
            </button>
          ) : null}
          <button
            ref={nextStepRef}
            type="button"
            className={TRACE_BUTTON}
            onClick={nextStep}
            aria-disabled={isAwaitingApproval}
          >
            Next step
          </button>
          {isAwaitingApproval ? (
            <>
              <button type="button" className={TRACE_BUTTON} onClick={() => decide(true)}>
                Approve
              </button>
              <button type="button" className={TRACE_BUTTON} onClick={() => decide(false)}>
                Deny
              </button>
            </>
          ) : null}
        </div>
      </div>
      {/* Desktop Horizontal Schematic (Zero borders, zero dot grid, zero radius) */}
      <div className="hidden xl:block">
        <svg
          viewBox={`0 0 ${DIAGRAM_VIEWBOX.width} ${DIAGRAM_VIEWBOX.height}`}
          className="block h-auto w-full overflow-visible"
          role="group"
          aria-labelledby="kernel-svg-title"
          style={FONT_INTER}
        >
          <title id="kernel-svg-title">
            Kernel Local Execution Architecture: MCP Hosts, Thin Stdio Shims, cloakd 9-Stage
            Pipeline, Isolated Ports, Encrypted Vault, Signed WAL Ledger, Snapshots, and Downstream
            MCP Servers
          </title>

          <defs>
            <marker
              id="arrow-end-idle"
              viewBox="0 0 8 8"
              refX="7"
              refY="4"
              markerWidth="4.5"
              markerHeight="4.5"
              orient="auto"
            >
              <path d="M 0 1.2 L 7 4 L 0 6.8 z" fill="rgba(255,255,255,0.34)" />
            </marker>
            <marker
              id="arrow-start-idle"
              viewBox="0 0 8 8"
              refX="1"
              refY="4"
              markerWidth="4.5"
              markerHeight="4.5"
              orient="auto"
            >
              <path d="M 8 1.2 L 1 4 L 8 6.8 z" fill="rgba(255,255,255,0.34)" />
            </marker>
            <marker
              id="arrow-end-active"
              viewBox="0 0 8 8"
              refX="7"
              refY="4"
              markerWidth="5"
              markerHeight="5"
              orient="auto"
            >
              <path d="M 0 1.2 L 7 4 L 0 6.8 z" fill="rgba(255,255,255,0.88)" />
            </marker>
            <marker
              id="arrow-start-active"
              viewBox="0 0 8 8"
              refX="1"
              refY="4"
              markerWidth="5"
              markerHeight="5"
              orient="auto"
            >
              <path d="M 8 1.2 L 1 4 L 8 6.8 z" fill="rgba(255,255,255,0.88)" />
            </marker>
            <marker
              id="arrow-end-dim"
              viewBox="0 0 8 8"
              refX="7"
              refY="4"
              markerWidth="4.5"
              markerHeight="4.5"
              orient="auto"
            >
              <path d="M 0 1.2 L 7 4 L 0 6.8 z" fill="rgba(255,255,255,0.1)" />
            </marker>
            <marker
              id="arrow-start-dim"
              viewBox="0 0 8 8"
              refX="1"
              refY="4"
              markerWidth="4.5"
              markerHeight="4.5"
              orient="auto"
            >
              <path d="M 8 1.2 L 1 4 L 8 6.8 z" fill="rgba(255,255,255,0.1)" />
            </marker>
          </defs>

          {/* Trust & Isolation Zone Surfaces (Zero borders, zero radius, subtle neutral hierarchy) */}
          {ARCHITECTURE_ZONES.map((zone) => {
            const isZoneDimmed =
              inspectedNodeId !== null &&
              zone.id === 'downstream' &&
              !['inbox', 'mail_sender', 'documents', 'finance', 'dispatcher_port'].includes(
                inspectedNodeId,
              );

            return (
              <g
                key={zone.id}
                style={{
                  opacity: isZoneDimmed ? 0.55 : 1,
                  transition: 'opacity 180ms ease-out',
                }}
              >
                <rect
                  x={zone.x}
                  y={zone.y}
                  width={zone.width}
                  height={zone.height}
                  rx={0}
                  fill={zone.fill}
                />
                {zone.id === 'cloakd' ? (
                  <text
                    x={zone.x + 12}
                    y={zone.y + 19}
                    fontSize={11}
                    fill="#b4b4bd"
                    style={FONT_INTER}
                  >
                    <tspan style={FONT_GEIST_MONO} fill="#ffffff">
                      cloakd
                    </tspan>
                    <tspan>: {zone.title}</tspan>
                    {zone.statusTag ? (
                      <tspan
                        style={FONT_GEIST_MONO}
                        fontSize={9.5}
                        fill={STATUS_TEXT_COLOR[zone.statusTone ?? 'accent']}
                        dx={8}
                      >
                        ({zone.statusTag})
                      </tspan>
                    ) : null}
                  </text>
                ) : (
                  <>
                    <text
                      x={zone.x + zone.width / 2}
                      y={zone.y + 18}
                      textAnchor="middle"
                      fontSize={12}
                      fontWeight={500}
                      fill="#d4d4d8"
                      style={FONT_INTER}
                    >
                      {zone.title}
                    </text>
                    {zone.subtitleLines?.map((subLine, subIdx) => (
                      <text
                        key={subLine}
                        x={zone.x + zone.width / 2}
                        y={zone.y + 32 + subIdx * 12}
                        textAnchor="middle"
                        fontSize={10}
                        fill="#787880"
                        style={FONT_INTER}
                      >
                        {subLine}
                      </text>
                    ))}
                  </>
                )}
              </g>
            );
          })}

          {/* Base Connectors (non-overlapping idle layout with clean tree stems & spines) */}
          {ARCHITECTURE_EDGES.map((edge) => {
            const isDispatchLeaf = DISPATCH_EDGE_IDS.includes(
              edge.id as (typeof DISPATCH_EDGE_IDS)[number],
            );
            const isSecondaryPromptLeaf = edge.id === 'human_host_b';
            const baseDimmed = incidentEdgeSet !== null;

            // Render static base tree structure once on dispatch_inbox (stem+spine+top branch) and clean leaves on siblings.
            const idlePathPoints: readonly Point[] =
              edge.id === 'dispatch_inbox'
                ? [
                    [816, 404],
                    [954, 404],
                    [954, 235],
                    [988, 235],
                  ]
                : (edge.idlePoints ?? edge.points);

            // Prevent overlapping vertical spine segment on documents/finance idle strokes by drawing only clean horizontal branch + lower spine once.
            const cleanBasePoints: readonly Point[] =
              edge.id === 'dispatch_mail'
                ? [
                    [954, 312],
                    [988, 312],
                  ]
                : edge.id === 'dispatch_documents'
                  ? [
                      [954, 389],
                      [988, 389],
                    ]
                  : edge.id === 'dispatch_finance'
                    ? [
                        [954, 404],
                        [954, 466],
                        [988, 466],
                      ]
                    : idlePathPoints;

            const isEdgeHighlighted = incidentEdgeSet
              ? incidentEdgeSet.has(edge.id)
              : activeEdgeSet.has(edge.id);

            const baseStroke = baseDimmed
              ? 'rgba(255, 255, 255, 0.08)'
              : 'rgba(255, 255, 255, 0.17)';
            const baseMarkerTone = baseDimmed ? 'dim' : 'idle';
            const showBaseStart = Boolean(
              edge.arrowStart &&
              !isSecondaryPromptLeaf &&
              (edge.id === 'dispatch_inbox' || !isDispatchLeaf),
            );
            const showBaseEnd = Boolean(edge.arrowEnd);

            const labelHighlighted =
              edge.id === 'dispatch_inbox'
                ? isAnyDispatchHighlighted
                : edge.id === 'human_host_a'
                  ? isPromptHighlighted
                  : isEdgeHighlighted;

            const labelFill = labelHighlighted
              ? '#e4e4e7'
              : incidentEdgeSet
                ? '#45454c'
                : '#8c8c96';

            return (
              <g key={edge.id}>
                {/* Base resting stroke */}
                <path
                  d={pointsToSvgPath(cleanBasePoints)}
                  fill="none"
                  stroke={baseStroke}
                  strokeWidth={1.1}
                  strokeDasharray={edge.kind === 'oob' ? '4 3' : undefined}
                  markerStart={showBaseStart ? `url(#arrow-start-${baseMarkerTone})` : undefined}
                  markerEnd={showBaseEnd ? `url(#arrow-end-${baseMarkerTone})` : undefined}
                  style={{ transition: 'stroke 180ms ease-out' }}
                />

                {/* Active or hovered overlay stroke tracing the complete end-to-end edge */}
                {isEdgeHighlighted ? (
                  <path
                    d={pointsToSvgPath(edge.points)}
                    fill="none"
                    stroke={
                      incidentEdgeSet ? 'rgba(255, 255, 255, 0.78)' : 'rgba(255, 255, 255, 0.54)'
                    }
                    strokeWidth={incidentEdgeSet ? 1.55 : 1.4}
                    strokeDasharray={edge.kind === 'oob' ? '4 3' : undefined}
                    markerStart={edge.arrowStart ? 'url(#arrow-start-active)' : undefined}
                    markerEnd={edge.arrowEnd ? 'url(#arrow-end-active)' : undefined}
                    style={{ transition: 'stroke 180ms ease-out' }}
                  />
                ) : null}

                {edge.label && edge.labelPos ? (
                  <text
                    x={edge.labelPos[0]}
                    y={edge.labelPos[1]}
                    textAnchor={edge.labelAnchor ?? 'middle'}
                    fontSize={10}
                    fill={labelFill}
                    style={edge.labelMono ? FONT_GEIST_MONO : FONT_INTER}
                  >
                    {edge.label}
                  </text>
                ) : null}

                {edge.labelLines && edge.labelPos ? (
                  <text
                    x={edge.labelPos[0]}
                    y={edge.labelPos[1]}
                    textAnchor={edge.labelAnchor ?? 'middle'}
                    fontSize={10.5}
                    fill={labelFill}
                    style={FONT_INTER}
                  >
                    {edge.labelLines.map((line, lineIdx) => (
                      <tspan key={line} x={edge.labelPos?.[0] ?? 0} dy={lineIdx === 0 ? 0 : 12.5}>
                        {line}
                      </tspan>
                    ))}
                  </text>
                ) : null}
              </g>
            );
          })}

          {/* Branching Junction Markers */}
          {BRANCH_JUNCTIONS.map(([jx, jy]) => (
            <rect
              key={`${jx}-${jy}`}
              x={jx - 1.5}
              y={jy - 1.5}
              width={3}
              height={3}
              rx={0}
              fill="rgba(255, 255, 255, 0.35)"
            />
          ))}

          {/* Architecture Component Nodes */}
          {ARCHITECTURE_NODES.map((node) => {
            const isInspected = inspectedNodeId === node.id;
            const isConnected = connectedNodeSet ? connectedNodeSet.has(node.id) : false;
            const isStepActive = !inspectedNodeId && activeNodeSet.has(node.id);
            const isDimmed = inspectedNodeId !== null && !isConnected;
            const nodeEvents = inspect(node.id);

            const surfaceFill = isInspected
              ? 'rgba(255, 255, 255, 0.085)'
              : isConnected
                ? 'rgba(255, 255, 255, 0.055)'
                : isStepActive
                  ? 'rgba(255, 255, 255, 0.068)'
                  : 'rgba(255, 255, 255, 0.032)';

            const titleFill = isInspected || isStepActive || isConnected ? '#ffffff' : '#e4e4e7';
            const secondaryFill = isInspected || isStepActive ? '#a1a1aa' : '#85858f';

            const centerX = node.x + node.width / 2;
            const isPipeline = node.id === 'pipeline';
            const isStore = node.group === 'store';

            return (
              <g
                key={node.id}
                style={{
                  opacity: isDimmed ? 0.3 : 1,
                  transition: 'opacity 180ms ease-out',
                }}
              >
                <rect
                  x={node.x}
                  y={node.y}
                  width={node.width}
                  height={node.height}
                  rx={0}
                  fill={surfaceFill}
                />

                {isStore ? (
                  <rect
                    x={node.x}
                    y={node.y}
                    width={node.width}
                    height={3}
                    rx={0}
                    fill={
                      isInspected || isStepActive
                        ? 'rgba(255,255,255,0.28)'
                        : 'rgba(255,255,255,0.11)'
                    }
                  />
                ) : null}

                {isPipeline ? (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 20}
                      textAnchor="middle"
                      fontSize={12.5}
                      fontWeight={600}
                      fill={titleFill}
                      style={FONT_INTER}
                    >
                      Staged Request
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 35}
                      textAnchor="middle"
                      fontSize={12.5}
                      fontWeight={600}
                      fill={titleFill}
                      style={FONT_INTER}
                    >
                      Pipeline
                    </text>
                  </>
                ) : node.id === 'human' ? (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 24}
                      textAnchor="middle"
                      fontSize={12.5}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_INTER}
                    >
                      Human
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 39}
                      textAnchor="middle"
                      fontSize={12.5}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_INTER}
                    >
                      User
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 55}
                      textAnchor="middle"
                      fontSize={10}
                      fill={secondaryFill}
                      style={FONT_INTER}
                    >
                      Operator
                    </text>
                  </>
                ) : node.id === 'shim_a' || node.id === 'shim_b' ? (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 21}
                      textAnchor="middle"
                      fontSize={11}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_GEIST_MONO}
                    >
                      cloak serve
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 35}
                      textAnchor="middle"
                      fontSize={10.5}
                      fill={titleFill}
                      style={FONT_GEIST_MONO}
                    >
                      --stdio
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 52}
                      textAnchor="middle"
                      fontSize={10.5}
                      fill={secondaryFill}
                      style={FONT_INTER}
                    >
                      Thin Shim
                    </text>
                  </>
                ) : node.id === 'listener' ? (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 38}
                      textAnchor="middle"
                      fontSize={12}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_INTER}
                    >
                      UDS / Named
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 54}
                      textAnchor="middle"
                      fontSize={12}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_INTER}
                    >
                      Pipe Listener
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 76}
                      textAnchor="middle"
                      fontSize={10}
                      fill={secondaryFill}
                      style={FONT_INTER}
                    >
                      Session Mux
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 91}
                      textAnchor="middle"
                      fontSize={10}
                      fill={secondaryFill}
                      style={FONT_INTER}
                    >
                      + Peer Cred
                    </text>
                  </>
                ) : node.id === 'control_room' ? (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 20}
                      textAnchor="middle"
                      fontSize={12.5}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_INTER}
                    >
                      Out-of-Band
                    </text>
                    <text
                      x={centerX}
                      y={node.y + 35}
                      textAnchor="middle"
                      fontSize={12.5}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_INTER}
                    >
                      Control Room
                    </text>
                    {node.lines.map((line, idx) => (
                      <text
                        key={line}
                        x={centerX}
                        y={node.y + 53 + idx * 13}
                        textAnchor="middle"
                        fontSize={10}
                        fill={idx === 2 ? STATUS_TEXT_COLOR.accent : secondaryFill}
                        style={FONT_INTER}
                      >
                        {line}
                      </text>
                    ))}
                  </>
                ) : node.id === 'snapshots' ? (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 24}
                      textAnchor="middle"
                      fontSize={12}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_GEIST_MONO}
                    >
                      {node.title}
                    </text>
                    {node.lines.map((line, idx) => (
                      <text
                        key={line}
                        x={centerX}
                        y={node.y + 42 + idx * 14}
                        textAnchor="middle"
                        fontSize={10}
                        fill={secondaryFill}
                        style={FONT_INTER}
                      >
                        {line}
                      </text>
                    ))}
                  </>
                ) : node.group === 'store' ? (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 30}
                      textAnchor="middle"
                      fontSize={12.5}
                      fontWeight={500}
                      fill={titleFill}
                      style={FONT_GEIST_MONO}
                    >
                      {node.title}
                    </text>
                    {node.lines.map((line, idx) => (
                      <text
                        key={line}
                        x={centerX}
                        y={node.y + 52 + idx * 15}
                        textAnchor="middle"
                        fontSize={10.5}
                        fill={secondaryFill}
                        style={FONT_INTER}
                      >
                        {line}
                      </text>
                    ))}
                  </>
                ) : node.group === 'port' ? (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 21}
                      textAnchor="middle"
                      fontSize={12}
                      fontWeight={500}
                      fill={titleFill}
                      style={node.id === 'hydrator_gate' ? FONT_INTER : FONT_GEIST_MONO}
                    >
                      {node.title}
                    </text>
                    {node.lines.map((line, idx) => (
                      <text
                        key={line}
                        x={centerX}
                        y={node.y + 37 + idx * 13}
                        textAnchor="middle"
                        fontSize={10.5}
                        fill={secondaryFill}
                        style={FONT_INTER}
                      >
                        {line}
                      </text>
                    ))}
                  </>
                ) : (
                  <>
                    <text
                      x={centerX}
                      y={node.y + 21}
                      textAnchor="middle"
                      fontSize={node.group === 'downstream' ? 12.5 : 13}
                      fontWeight={500}
                      fill={titleFill}
                      style={node.group === 'downstream' ? FONT_GEIST_MONO : FONT_INTER}
                    >
                      {node.title}
                    </text>
                    {node.lines.map((line, idx) => (
                      <text
                        key={line}
                        x={centerX}
                        y={node.y + 38 + idx * 13}
                        textAnchor="middle"
                        fontSize={11}
                        fill={secondaryFill}
                        style={FONT_INTER}
                      >
                        {line}
                      </text>
                    ))}
                    {node.statusLine ? (
                      <text
                        x={centerX}
                        y={node.y + node.height - 11}
                        textAnchor="middle"
                        fontSize={9}
                        fill={STATUS_TEXT_COLOR[node.statusTone ?? 'neutral']}
                        style={FONT_GEIST_MONO}
                      >
                        {node.statusLine}
                      </text>
                    ) : null}
                  </>
                )}
                <rect
                  x={node.x}
                  y={node.y}
                  width={node.width}
                  height={isPipeline ? 41 : node.height}
                  fill="transparent"
                  role="button"
                  tabIndex={0}
                  aria-label={node.title}
                  aria-describedby={`architecture-node-${node.id}`}
                  className="cursor-pointer focus-visible:stroke-[#a5d8ff]"
                  {...nodeEvents}
                  onKeyDown={(event) => handleInspectionKey(event, node.id)}
                />
                {isPipeline ? (
                  <>
                    {PIPELINE_STAGES.map((stage) => {
                      const isStageHighlighted =
                        inspectedStage?.index === stage.index ||
                        (!inspectedNodeId && currentStep?.activeStageIndex === stage.index);

                      return (
                        <g
                          key={stage.index}
                          role="button"
                          tabIndex={0}
                          aria-label={stage.label}
                          aria-describedby={`architecture-stage-${stage.index}`}
                          className="group/stage cursor-pointer"
                          {...inspect(node.id, stage)}
                          onKeyDown={(event) => handleInspectionKey(event, node.id, stage)}
                        >
                          <rect
                            x={node.x + 5}
                            y={stage.y}
                            width={node.width - 10}
                            height={stage.height}
                            className="group-focus-visible/stage:stroke-[#a5d8ff]"
                            rx={0}
                            fill={
                              isStageHighlighted
                                ? 'rgba(255, 255, 255, 0.095)'
                                : 'rgba(255, 255, 255, 0.022)'
                            }
                          />
                          <text
                            x={centerX}
                            y={stage.y + stage.height / 2 + 4.2}
                            textAnchor="middle"
                            fontSize={12}
                            fontWeight={isStageHighlighted ? 600 : 500}
                            fill={isStageHighlighted ? '#ffffff' : '#b4b4bd'}
                            style={FONT_INTER}
                          >
                            {stage.label}
                          </text>
                        </g>
                      );
                    })}
                  </>
                ) : null}
              </g>
            );
          })}

          {/* Moving Request / Response Packets along true paths */}
          {!prefersReducedMotion && currentStep && inspectedNodeId === null
            ? currentStep.packets.map((pkt, idx) => (
                <rect
                  key={`${currentStep.id}-${pkt.edgeId}-${idx}`}
                  ref={(el) => {
                    packetRefs.current[idx] = el;
                  }}
                  x={-20}
                  y={-20}
                  width={4.5}
                  height={4.5}
                  rx={0}
                  fill="#ffffff"
                  opacity={0}
                  className="pointer-events-none"
                />
              ))
            : null}
        </svg>
      </div>

      {/* Mobile and tablet breakdown */}
      <div className="flex flex-col gap-3 xl:hidden">
        {MOBILE_ZONE_GROUPS.map((group) => (
          <div key={group.label} className="bg-white/[0.02] p-3">
            <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
              <span className="font-sans text-[12px] font-medium text-[#b4b4bd]">
                {group.label}
              </span>
              {group.status ? (
                <span
                  className="font-mono text-[10px]"
                  style={{ color: STATUS_TEXT_COLOR[group.tone ?? 'neutral'] }}
                >
                  {group.status}
                </span>
              ) : null}
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {group.nodeIds.map((nodeId) => {
                const node = NODE_MAP.get(nodeId);
                if (!node) {
                  return null;
                }
                const isInspected = inspectedNodeId === node.id;
                const isConnected = connectedNodeSet ? connectedNodeSet.has(node.id) : false;
                const isStepActive = !inspectedNodeId && activeNodeSet.has(node.id);
                const isDimmed = inspectedNodeId !== null && !isConnected;

                return (
                  <div
                    key={node.id}
                    className={`rounded-none p-2.5 text-left transition-colors ${
                      isInspected || isStepActive
                        ? 'bg-white/[0.08] text-white'
                        : isConnected
                          ? 'bg-white/[0.05] text-white'
                          : 'bg-white/[0.03] text-[#d4d4d8]'
                    } ${isDimmed ? 'opacity-35' : 'opacity-100'}`}
                  >
                    <button
                      type="button"
                      aria-describedby={`architecture-node-${node.id}`}
                      className="block w-full cursor-pointer text-left"
                      {...inspect(node.id)}
                    >
                      <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
                        <span
                          className={`text-[12.5px] font-medium text-white ${
                            node.group === 'store' ||
                            node.group === 'shim' ||
                            node.group === 'downstream'
                              ? 'font-mono'
                              : 'font-sans'
                          }`}
                        >
                          {node.title}
                        </span>
                        {node.statusLine ? (
                          <span
                            className="font-mono text-[10px]"
                            style={{ color: STATUS_TEXT_COLOR[node.statusTone ?? 'neutral'] }}
                          >
                            {node.statusLine}
                          </span>
                        ) : null}
                      </div>
                      <p className="mt-1 font-sans text-[12px] text-[#787880]">
                        {node.lines.join(', ')}
                      </p>
                    </button>
                    {node.id === 'pipeline' ? (
                      <div className="mt-2 grid grid-cols-3 gap-1">
                        {PIPELINE_STAGES.map((stage) => {
                          const stageActive =
                            !inspectedNodeId && currentStep?.activeStageIndex === stage.index;
                          return (
                            <button
                              key={stage.index}
                              type="button"
                              aria-describedby={`architecture-stage-${stage.index}`}
                              {...inspect(node.id, stage)}
                              className={`cursor-pointer px-1.5 py-1 text-center font-sans text-[10.5px] ${
                                stageActive
                                  ? 'bg-white/[0.09] font-medium text-white'
                                  : 'bg-white/[0.03] text-[#8c8c96]'
                              }`}
                            >
                              {stage.label}
                            </button>
                          );
                        })}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
            {inspectedNodeId && group.nodeIds.includes(inspectedNodeId) ? (
              <div className="mt-2 px-2.5">{inspectionDetail}</div>
            ) : null}
          </div>
        ))}
      </div>

      <div className="mt-4 hidden xl:block">{inspectionDetail}</div>
      {ARCHITECTURE_NODES.map((node) => (
        <span key={node.id} id={`architecture-node-${node.id}`} hidden>
          {node.boundary}. {node.roleSummary}
        </span>
      ))}
      {PIPELINE_STAGES.map((stage) => (
        <span key={stage.index} id={`architecture-stage-${stage.index}`} hidden>
          {stage.title}. {stage.detail}
        </span>
      ))}
      <span role="status" className="sr-only">
        {announcement}
      </span>
    </div>
  );
}
