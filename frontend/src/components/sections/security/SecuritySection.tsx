import { SecurityVisualization } from './SecurityVisualization';
import './security.css';

export function SecuritySection() {
  return (
    <section
      id="security"
      aria-labelledby="security-heading"
      className="w-full bg-[#0a0a0a] py-20 sm:py-24 lg:py-32"
    >
      <div className="w-full px-5 sm:px-6 lg:px-8 xl:px-10">
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-12 lg:gap-6">
          <div className="flex flex-col justify-start lg:col-span-3">
            <div className="flex items-center gap-2">
              <svg width="7" height="8" viewBox="0 0 7 8" fill="none" aria-hidden="true">
                <path d="M0 0L7 4L0 8V0Z" fill="#38bdf8" />
              </svg>
              <span className="text-[11px] font-medium tracking-[0.14em] text-[#d4d4d8] uppercase">
                ENFORCE THE TRUST BOUNDARY
              </span>
            </div>

            <div
              aria-hidden="true"
              className="mt-4 font-heading text-[72px] leading-[0.88] font-extralight tracking-[-0.05em] text-white/[0.11] select-none sm:mt-5 sm:text-[84px] lg:text-[98px]"
            >
              04
            </div>
          </div>

          <div className="lg:col-span-9">
            <h2
              id="security-heading"
              className="text-[30px] leading-[1.15] font-normal tracking-[-0.03em] sm:text-[38px] lg:text-[48px]"
            >
              <span className="text-white">Trust is enforced, not assumed.</span>{' '}
              <span className="text-[#71717a]">
                Cloakroom evaluates data provenance, session taint and destination restrictions
                before allowing agents to act.
              </span>
            </h2>
          </div>
        </div>

        <div className="mt-12 lg:mt-16">
          <SecurityVisualization />
        </div>
      </div>
    </section>
  );
}
