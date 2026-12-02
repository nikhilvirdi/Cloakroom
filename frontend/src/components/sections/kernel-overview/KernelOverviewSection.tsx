import { DataMinimizationViz } from './DataMinimizationViz';
import { HumanAuthorizationViz } from './HumanAuthorizationViz';
import { PolicyEnforcementViz } from './PolicyEnforcementViz';
import { ToolIntegrityViz } from './ToolIntegrityViz';
import { TransactionalExecutionViz } from './TransactionalExecutionViz';

export function KernelOverviewSection() {
  return (
    <section
      id="product"
      aria-labelledby="kernel-overview-heading"
      className="w-full scroll-mt-[60px] bg-[#0a0a0a] pt-20 pb-12 sm:pt-24 sm:pb-14 lg:pt-32 lg:pb-16"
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
              <span className="text-[11px] font-medium tracking-[0.14em] text-[#d4d4d8]">
                Core capabilities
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
              <span className="text-white">Tool calls cross a local trust boundary</span>{' '}
              <span className="text-[#71717a]">
                where Kernel verifies definitions, authorizes dispatch and filters responses
              </span>
            </h2>
          </div>
        </div>

        {/* Five staggered visualizations bottom-aligned along a common baseline */}
        <div className="mt-14 grid grid-cols-1 gap-y-12 sm:grid-cols-2 sm:gap-x-6 lg:mt-20 lg:grid-cols-3 min-[90rem]:grid-cols-5 min-[90rem]:items-end min-[90rem]:gap-x-5">
          {/* Transactional execution */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="mb-1 block font-medium text-white">
                Transactional Execution &amp; Verified Rollback
              </strong>
              For supported R2 mutations, Kernel captures pre-state and verifies checksums before
              and after restoration.
            </p>
            <TransactionalExecutionViz />
          </div>

          {/* Out-of-band authorization */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="mb-1 block font-medium text-white">
                Out-of-Band Authorization
              </strong>
              The loopback Control Room previews the hydrated payload. A single-use approval binds
              its hash before dispatch.
            </p>
            <HumanAuthorizationViz />
          </div>

          {/* Information-flow control */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="mb-1 block font-medium text-white">
                Deterministic Information-Flow Control
              </strong>
              Policy evaluates confidentiality, session taint, sink class and reversibility to
              allow, require approval or deny.
            </p>
            <PolicyEnforcementViz />
          </div>

          {/* Session-bound pseudonymization */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="mb-1 block font-medium text-white">
                Session-Bound Pseudonymization
              </strong>
              Detected sensitive values become typed handles. An encrypted local vault keeps the
              original values for authorized hydration.
            </p>
            <DataMinimizationViz />
          </div>

          {/* Structural pinning */}
          <div className="min-w-0">
            <p className="mb-4 text-[17px] leading-[1.3] font-normal text-[#787880] xl:text-[18px]">
              <strong className="mb-1 block font-medium text-white">
                Structural Pinning &amp; Drift Detection
              </strong>
              DriftWatch checks schema and binding hashes. Structural drift quarantines the tool
              before dispatch.
            </p>
            <ToolIntegrityViz />
          </div>
        </div>
      </div>
    </section>
  );
}
