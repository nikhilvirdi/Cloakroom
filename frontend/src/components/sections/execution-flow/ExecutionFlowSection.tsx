import { ExecutionFlowDiagram } from './ExecutionFlowDiagram';

interface PillarBlock {
  readonly title: string;
  readonly body: string;
}

const EXPLANATORY_PILLARS: readonly PillarBlock[] = [
  {
    title: 'Ports and adapters',
    body: 'The hexagonal architecture keeps policy, the vault and downstream dispatch behind explicit interfaces. JSON-RPC crosses local IPC through a Unix domain socket or Windows named pipe.',
  },
  {
    title: 'Exact-payload authorization',
    body: 'Kernel can defer execution and return a pending reference to the host. The Control Room resolves approvals atomically and can batch eligible local R2 writes.',
  },
  {
    title: 'Tamper-evident audit trail',
    body: 'The SQLite write-ahead log records dispatch before sending the call. Ledger signing uses Ed25519 over a SHA-256 hash chain built from canonical JSON.',
  },
] as const;

export function ExecutionFlowSection() {
  return (
    <section
      id="how-it-works"
      aria-labelledby="execution-flow-heading"
      className="w-full scroll-mt-[60px] bg-[#0a0a0a] pt-12 pb-20 sm:pt-14 sm:pb-24 lg:pt-16 lg:pb-28"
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
              <span className="text-[11px] font-medium tracking-[0.14em] text-[#d4d4d8]">
                Execution architecture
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
              <span className="text-white">A single daemon runs the nine-stage pipeline</span>{' '}
              <span className="text-[#71717a]">
                for independent MCP sessions forwarded by thin stdio shims
              </span>
            </h2>
          </div>
        </div>

        {/* Lower Split Row: Architecture Visualization Left (~80%) + Vertical Text Column Right (~20%) */}
        <div className="mt-10 grid grid-cols-1 gap-10 lg:mt-12 2xl:grid-cols-[minmax(0,1fr)_268px] 2xl:items-start">
          <div className="min-w-0">
            <ExecutionFlowDiagram />
          </div>

          <div className="grid gap-7 md:grid-cols-3 2xl:grid-cols-1">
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
