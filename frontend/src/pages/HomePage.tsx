import GradientASCII from '@/components/background/GradientASCII';
import { Navbar } from '@/components/layout/Navbar';
import { ExecutionFlowSection } from '@/components/sections/execution-flow/ExecutionFlowSection';
import { IntegrationsSection } from '@/components/sections/integrations/IntegrationsSection';
import { KernelOverviewSection } from '@/components/sections/kernel-overview/KernelOverviewSection';
import { SecuritySection } from '@/components/sections/security/SecuritySection';
import { TransactionsSection } from '@/components/sections/transactions/TransactionsSection';
import { CONTROL_ROOM_PATH, DOCS_URL } from '@/config/links';
import { useEffect } from 'react';
import { Link } from 'react-router';

const HERO_COLORS = ['#1e3fd8', '#f6f8ff', '#a5d8ff', '#38bdf8'] as const;

export function HomePage() {
  useEffect(() => {
    const section = document.getElementById(window.location.hash.slice(1));
    section?.scrollIntoView();
  }, []);

  return (
    <div className="min-h-screen bg-[#0a0a0a] text-white">
      <Navbar />

      <main>
        <section
          aria-label="Reduct introduction"
          className="relative flex min-h-[calc(100svh-60px)] w-full items-end overflow-hidden bg-[#0a0a0a]"
        >
          {/* Full-width WebGL2 ASCII horizon behind foreground content */}
          <div className="absolute inset-0 z-0">
            <GradientASCII
              colors={HERO_COLORS}
              shape="horizon"
              characters=" =+xX0S8#@"
              cellSize={18}
              density={0.8}
            />
          </div>

          {/* Smooth transition fading glow cleanly into lower near-black region for headline contrast */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 bottom-0 z-10 h-[56%] bg-gradient-to-t from-[#0a0a0a] via-[#0a0a0a]/75 to-transparent"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 z-10 bg-[radial-gradient(62%_48%_at_18%_84%,rgba(10,10,10,0.68)_0%,transparent_100%)]"
          />

          {/* Lower-left editorial headline and actions */}
          <div className="pointer-events-none relative z-20 w-full px-5 pt-36 pb-12 sm:px-6 sm:pt-48 sm:pb-16 lg:px-8 lg:pt-60 lg:pb-20 xl:px-10">
            <h1 className="max-w-[1120px] text-[36px] leading-[1.125] font-normal tracking-[-0.04em] text-white sm:text-[48px] md:text-[60px] lg:text-[72px]">
              A deterministic execution kernel for MCP
            </h1>
            <p className="mt-4 max-w-[660px] text-[15px] leading-relaxed text-[#a1a1aa] sm:text-[17px]">
              Reduct evaluates information-flow policy before dispatch and pseudonymizes sensitive
              results before they reach the host. It verifies pinned tool definitions and journals
              execution for snapshot-backed recovery.
            </p>

            <div className="pointer-events-auto mt-7 flex flex-wrap items-center gap-3.5 sm:mt-8">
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
        </section>

        <KernelOverviewSection />

        <ExecutionFlowSection />

        <TransactionsSection />

        <SecuritySection />

        <IntegrationsSection />
      </main>
    </div>
  );
}
