import { TransactionsVisualization } from './TransactionsVisualization';

interface ExplanatoryBlock {
  readonly title: string;
  readonly body: string;
}

const RECOVERY_PILLARS: readonly ExplanatoryBlock[] = [
  {
    title: 'Capture before execution',
    body: 'Preserve the original state before an agent modifies a supported local resource.',
  },
  {
    title: 'Verify before restoring',
    body: 'Detect conflicting changes instead of overwriting external modifications.',
  },
  {
    title: 'Recover deterministically',
    body: 'Restore eligible mutations in reverse execution order and verify the recovered state.',
  },
] as const;

export function TransactionsSection() {
  return (
    <section
      aria-labelledby="transactions-heading"
      className="w-full bg-[#0a0a0a] py-20 sm:py-24 lg:py-32"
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
                RECOVER WITH CONFIDENCE
              </span>
            </div>

            <div
              aria-hidden="true"
              className="mt-4 font-heading text-[72px] leading-[0.88] font-extralight tracking-[-0.05em] text-white/[0.11] select-none sm:mt-5 sm:text-[84px] lg:text-[98px]"
            >
              03
            </div>
          </div>

          <div className="lg:col-span-9">
            <h2
              id="transactions-heading"
              className="text-[30px] leading-[1.15] font-normal tracking-[-0.03em] sm:text-[38px] lg:text-[48px]"
            >
              <span className="text-white">Execution with a way back.</span>{' '}
              <span className="text-[#71717a]">
                Supported local mutations are backed by pre-state snapshots, durable execution
                receipts and a verified path to recovery.
              </span>
            </h2>
          </div>
        </div>

        {/* Highlighted Secondary Editorial Statement (Aligned with right heading column) */}
        <div className="mt-12 grid grid-cols-1 lg:mt-16 lg:grid-cols-12 lg:gap-6">
          <div className="lg:col-span-9 lg:col-start-4">
            <div className="flex flex-col items-start gap-2">
              <span className="inline-block rounded-none bg-[#0d2137] px-3.5 py-1 font-heading text-[26px] leading-[1.15] font-normal tracking-[-0.03em] text-[#dceeff] sm:px-4 sm:py-1.5 sm:text-[34px] lg:text-[42px]">
                Every change.
              </span>
              <span className="inline-block rounded-none bg-[#0d2137] px-3.5 py-1 font-heading text-[26px] leading-[1.15] font-normal tracking-[-0.03em] text-[#dceeff] sm:px-4 sm:py-1.5 sm:text-[34px] lg:text-[42px]">
                A way back.
              </span>
            </div>

            <p className="mt-4 text-[13.5px] leading-[1.55] text-[#8c8c96] sm:text-[14.5px]">
              Capture the original state. Execute the mutation. Verify the restoration.
            </p>
          </div>
        </div>

        {/* Borderless Transaction State Particle Lifecycle Visualization */}
        <div className="mt-8 lg:mt-10">
          <TransactionsVisualization />
        </div>

        {/* Bottom Concise Explanatory Content */}
        <div className="mt-12 grid grid-cols-1 gap-8 md:grid-cols-3 lg:mt-14 lg:gap-10">
          {RECOVERY_PILLARS.map((pillar) => (
            <div key={pillar.title} className="min-w-0">
              <h3 className="text-[15px] leading-snug font-medium tracking-[-0.01em] text-white">
                {pillar.title}
              </h3>
              <p className="mt-2 text-[14px] leading-[1.55] font-normal text-[#787880]">
                {pillar.body}
              </p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
