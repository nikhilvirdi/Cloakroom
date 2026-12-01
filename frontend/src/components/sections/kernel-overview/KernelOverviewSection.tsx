import { DataMinimizationViz } from './DataMinimizationViz';
import { HumanAuthorizationViz } from './HumanAuthorizationViz';
import { PolicyEnforcementViz } from './PolicyEnforcementViz';
import { ToolIntegrityViz } from './ToolIntegrityViz';
import { TransactionalExecutionViz } from './TransactionalExecutionViz';

export function KernelOverviewSection() {
  return (
    <section
      aria-labelledby="kernel-overview-heading"
      className="w-full bg-[#0a0a0a] pt-20 pb-12 sm:pt-24 sm:pb-14 lg:pt-32 lg:pb-16"
    >
      <div className="w-full px-5 sm:px-6 lg:px-8 xl:px-10">
        {/* Section header matching Neon reference proportion */}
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
                CONTROL AGENT EXECUTION
              </span>
            </div>

            <div
              aria-hidden="true"
              className="mt-4 font-heading text-[72px] leading-[0.88] font-extralight tracking-[-0.05em] text-white/[0.11] select-none sm:mt-5 sm:text-[84px] lg:text-[98px]"
            >
              01
            </div>
          </div>

          <div className="lg:col-span-9">
            <h2
              id="kernel-overview-heading"
              className="text-[30px] leading-[1.15] font-normal tracking-[-0.03em] sm:text-[38px] lg:text-[48px]"
            >
              <span className="text-white">More than an MCP gateway.</span>{' '}
              <span className="text-[#71717a]">
                Cloakroom unifies transactional execution, human authorization, deterministic
                policies, data minimization and tool integrity in a single local kernel.
              </span>
            </h2>
          </div>
        </div>

        {/* Five staggered visualizations bottom-aligned along a common baseline */}
        <div className="mt-14 grid grid-cols-1 gap-y-12 md:grid-cols-2 md:gap-x-5 lg:mt-20 lg:grid-cols-5 lg:items-end lg:gap-x-4 xl:gap-x-5">
          {/* Feature 1 — Transactional Execution (300px) */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="font-medium text-white">Transactional Execution.</strong> Execute
              local mutations with verified snapshots and restore previous states when needed.
            </p>
            <TransactionalExecutionViz />
          </div>

          {/* Feature 2 — Human Authorization (230px) */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="font-medium text-white">Human Authorization.</strong> Review
              sensitive actions and their exact payloads before they execute.
            </p>
            <HumanAuthorizationViz />
          </div>

          {/* Feature 3 — Policy Enforcement (160px) */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="font-medium text-white">Policy Enforcement.</strong> Evaluate tool
              calls against deterministic policies, data provenance and destination restrictions.
            </p>
            <PolicyEnforcementViz />
          </div>

          {/* Feature 4 — Data Minimization (350px) */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="font-medium text-white">Data Minimization.</strong> Replace
              sensitive information with session-bound handles while keeping original values local.
            </p>
            <DataMinimizationViz />
          </div>

          {/* Feature 5 — Tool Integrity (120px) */}
          <div className="min-w-0 md:col-span-2 lg:col-span-1">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="font-medium text-white">Tool Integrity.</strong> Pin tool schemas
              and bindings, detect unexpected changes and quarantine untrusted modifications.
            </p>
            <ToolIntegrityViz />
          </div>
        </div>
      </div>
    </section>
  );
}
