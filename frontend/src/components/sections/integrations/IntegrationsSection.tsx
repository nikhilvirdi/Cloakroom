import { Link } from 'react-router';
import GradientASCII from '@/components/background/GradientASCII';
import { CONTROL_ROOM_PATH, DOCS_URL } from '@/config/links';
import { OnboardingDemo } from './OnboardingDemo';
import './integrations.css';

const INTEGRATION_PILLARS = [
  {
    title: 'Downstream client pooling',
    body: 'The daemon starts configured MCP servers on demand and reuses their client connections across isolated host sessions.',
  },
  {
    title: 'BM25 lexical retrieval',
    body: 'The meta-tool façade searches an indexed tool catalog and returns matching definitions on demand to limit schema volume in the host context.',
  },
  {
    title: 'Recursive JSON Schema rewriting',
    body: 'Host-facing schemas admit typed handles where supported. After payload hydration, Kernel validates the arguments against the original schema before dispatch.',
  },
] as const;

export function IntegrationsSection() {
  return (
    <section
      id="integrations"
      aria-labelledby="integrations-heading"
      className="w-full bg-[#0a0a0a] pt-20 sm:pt-24 lg:pt-32"
    >
      <div className="w-full px-5 sm:px-6 lg:px-8 xl:px-10">
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-12 lg:gap-6">
          <div className="flex flex-col justify-start lg:col-span-3">
            <div className="flex items-center gap-2">
              <svg width="7" height="8" viewBox="0 0 7 8" fill="none" aria-hidden="true">
                <path d="M0 0L7 4L0 8V0Z" fill="#38bdf8" />
              </svg>
              <span className="text-[11px] font-medium tracking-[0.14em] text-[#d4d4d8]">
                MCP integration
              </span>
            </div>

            <div
              aria-hidden="true"
              className="mt-4 font-heading text-[72px] leading-[0.88] font-extralight tracking-[-0.05em] text-white/[0.11] select-none sm:mt-5 sm:text-[84px] lg:text-[98px]"
            >
              05
            </div>
          </div>

          <div className="lg:col-span-9">
            <h2
              id="integrations-heading"
              className="text-[30px] leading-[1.15] font-normal tracking-[-0.03em] sm:text-[38px] lg:text-[48px]"
            >
              <span className="text-white">Connect MCP hosts through stdio</span>{' '}
              <span className="text-[#71717a]">
                with native passthrough or a meta-tool façade for on-demand discovery
              </span>
            </h2>
          </div>
        </div>

        <div className="mt-12 lg:mt-16">
          <OnboardingDemo />
        </div>

        <div className="mt-12 grid grid-cols-1 gap-8 md:grid-cols-3 lg:mt-14 lg:gap-10">
          {INTEGRATION_PILLARS.map((pillar) => (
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

      <div
        id="closing-cta"
        className="closing-cta relative isolate mt-8 overflow-hidden sm:mt-10 lg:mt-14"
      >
        <div className="closing-cta-waves pointer-events-none absolute inset-0" aria-hidden="true">
          <GradientASCII
            shape="waves"
            cellSize={14}
            density={0.9}
            glow={0}
            grain={0.025}
            flow={0.4}
            flicker={0.14}
            intro={false}
          />
        </div>

        <div className="relative z-10 grid grid-cols-1 px-5 py-28 sm:px-6 sm:py-32 lg:grid-cols-12 lg:gap-6 lg:px-8 lg:py-36 xl:px-10">
          <div className="lg:col-span-9 lg:col-start-4">
            <h3 className="text-[30px] leading-[1.15] font-normal tracking-[-0.03em] sm:text-[38px] lg:text-[48px]">
              Inspect the local execution ledger
            </h3>
            <div className="mt-7 flex flex-wrap items-center gap-3.5 sm:mt-8">
              <Link
                to={CONTROL_ROOM_PATH}
                className="inline-flex h-11 items-center rounded-full bg-white px-6 text-[14px] font-medium tracking-[-0.01em] text-[#0a0a0a] transition-colors hover:bg-[#e4e4e7]"
              >
                Open Control Room
              </Link>
              <a
                href={DOCS_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex h-11 items-center rounded-full border border-white/20 bg-[#0a0a0a]/80 px-6 text-[14px] font-medium tracking-[-0.01em] text-white transition-colors hover:border-white/40 hover:bg-white/[0.06]"
              >
                Read the docs
              </a>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
