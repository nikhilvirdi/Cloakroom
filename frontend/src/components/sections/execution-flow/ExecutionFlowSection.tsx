import { ExecutionFlowDiagram } from './ExecutionFlowDiagram';

interface PillarBlock {
  readonly title: string;
  readonly body: string;
}

const EXPLANATORY_PILLARS: readonly PillarBlock[] = [
  {
    title: 'Inspect every request',
    body: 'Every tool call is parsed, classified and evaluated before execution begins. Cloakroom determines what the agent is trying to touch before anything reaches your system.',
  },
  {
    title: 'Approve what matters',
    body: 'Sensitive, risky or irreversible actions pause for human review. Exact payloads, destinations and policy context are surfaced before execution is allowed.',
  },
  {
    title: 'Recover with confidence',
    body: 'Execution is tracked with receipts, snapshots and mutation history. When supported, changes can be rolled back after verification instead of being blindly trusted.',
  },
] as const;

export function ExecutionFlowSection() {
  return (
    <section
      aria-labelledby="execution-flow-heading"
      className="w-full bg-[#0a0a0a] pt-12 pb-20 sm:pt-14 sm:pb-24 lg:pt-16 lg:pb-28"
    >
      <div className="w-full px-5 sm:px-6 lg:px-8 xl:px-10">
        {/* Upper Editorial Header Row */}
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-12 lg:gap-6">
          <div className="flex flex-col justify-start lg:col-span-3">
            <div className="flex items-center gap-2">
              <svg
                width="7"
                height="8"
                viewBox="0 0 7 8"
                fill="none"
                aria-hidden="true"
                className="shrink-0"
              >
                <path d="M0 0L7 4L0 8V0Z" fill="#38bdf8" />
              </svg>
              <span className="text-[11px] font-medium tracking-[0.14em] text-[#d4d4d8] uppercase">
                CONTROL THE EXECUTION FLOW
              </span>
            </div>

            <div
              aria-hidden="true"
              className="mt-4 font-heading text-[72px] leading-[0.88] font-extralight tracking-[-0.05em] text-white/[0.11] select-none sm:mt-5 sm:text-[84px] lg:text-[98px]"
            >
              02
            </div>
          </div>

          <div className="lg:col-span-9">
            <h2
              id="execution-flow-heading"
              className="text-[30px] leading-[1.15] font-normal tracking-[-0.03em] sm:text-[38px] lg:text-[48px]"
            >
              <span className="text-white">From agent intent to controlled execution.</span>{' '}
              <span className="text-[#71717a]">
                Cloakroom inspects, authorizes and executes tool calls through a local kernel before
                anything reaches your systems.
              </span>
            </h2>
          </div>
        </div>

        {/* Lower Split Row: Architecture Visualization Left (~80%) + Vertical Text Column Right (~20%) */}
        <div className="mt-10 grid grid-cols-1 gap-10 lg:mt-12 lg:grid-cols-[minmax(0,1fr)_235px] lg:items-start lg:gap-8 xl:grid-cols-[minmax(0,1fr)_268px] xl:gap-10">
          <div className="min-w-0">
            <ExecutionFlowDiagram />
          </div>

          <div className="flex flex-col gap-7 lg:gap-8">
            {EXPLANATORY_PILLARS.map((item) => (
              <div key={item.title} className="min-w-0">
                <h3 className="text-[15px] leading-snug font-medium tracking-[-0.01em] text-white">
                  {item.title}
                </h3>
                <p className="mt-2 text-[14px] leading-[1.55] font-normal text-[#787880]">
                  {item.body}
                </p>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
