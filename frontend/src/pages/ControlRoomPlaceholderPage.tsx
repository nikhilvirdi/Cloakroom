import { Navbar } from '@/components/layout/Navbar';
import { DOCS_URL } from '@/config/links';
import { Link } from 'react-router';

export interface ControlRoomPlaceholderPageProps {
  readonly kind?: 'activity' | 'not-found';
}

export function ControlRoomPlaceholderPage({ kind = 'activity' }: ControlRoomPlaceholderPageProps) {
  const isActivity = kind === 'activity';

  return (
    <div className="min-h-screen bg-[#0a0a0a] text-white">
      <Navbar />

      <main className="mx-auto flex min-h-[calc(100svh-60px)] w-full max-w-[1360px] items-center px-5 py-16 sm:px-8 lg:px-10">
        <div className="max-w-lg border border-white/[0.1] bg-[#101012] p-6">
          <p className="text-[12px] tracking-[0.04em] text-[#71717a] uppercase">
            {isActivity ? '/activity: Reserved boundary' : '404: Route unavailable'}
          </p>
          <h1 className="mt-2 text-[22px] leading-snug font-normal tracking-[-0.02em] text-white">
            {isActivity ? 'Control Room route not yet enabled' : 'Requested route does not exist'}
          </h1>
          <p className="mt-2.5 text-[14px] leading-relaxed text-[#a1a1aa]">
            {isActivity
              ? 'The local Control Room interface runs on loopback (127.0.0.1) behind an authenticated gateway session and is outside the scope of this landing-page milestone.'
              : 'This path is not configured in the current Cloakroom web application.'}
          </p>

          <div className="mt-6 flex flex-wrap items-center gap-3">
            <Link
              to="/"
              className="inline-flex h-9 items-center rounded-full bg-white px-4 text-[13px] font-medium text-[#0a0a0a] transition-colors hover:bg-[#e4e4e7]"
            >
              Return home
            </Link>
            <a
              href={DOCS_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex h-9 items-center rounded-full border border-white/20 px-4 text-[13px] font-medium text-white transition-colors hover:border-white/40 hover:bg-white/[0.06]"
            >
              Read the docs
            </a>
          </div>
        </div>
      </main>
    </div>
  );
}
