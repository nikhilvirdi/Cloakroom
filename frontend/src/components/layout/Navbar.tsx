import { Menu, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import {
  CONTROL_ROOM_PATH,
  DOCS_URL,
  GITHUB_REPO_URL,
  RESERVED_NAV_SECTIONS,
} from '@/config/links';

function GitHubIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="18"
      height="18"
      fill="currentColor"
      aria-hidden="true"
      className="shrink-0"
    >
      <path
        fillRule="evenodd"
        clipRule="evenodd"
        d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z"
      />
    </svg>
  );
}

export function Navbar() {
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    if (!mobileOpen) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMobileOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mobileOpen]);

  return (
    <header className="sticky top-0 z-30 w-full border-b border-white/[0.08] bg-[#0a0a0a]">
      <nav
        aria-label="Primary navigation"
        className="flex h-[60px] w-full items-center justify-between gap-4 px-5 sm:px-6 lg:px-8 xl:px-10"
      >
        {/* Left: Wordmark + Centre-left reserved navigation */}
        <div className="flex min-w-0 items-center gap-10">
          <Link
            to="/"
            className="shrink-0 text-[15px] font-semibold tracking-[-0.025em] text-white transition-opacity hover:opacity-90"
          >
            Cloakroom
          </Link>

          <ul className="hidden items-center gap-7 md:flex">
            {RESERVED_NAV_SECTIONS.map((item) => (
              <li key={item.label}>
                <span
                  role="link"
                  aria-disabled="true"
                  title={`${item.label} section is not yet available`}
                  className="cursor-not-allowed text-[14px] font-normal text-[#71717a] select-none"
                >
                  {item.label}
                </span>
              </li>
            ))}
          </ul>
        </div>

        {/* Right: GitHub, Docs, Open Control Room */}
        <div className="hidden items-center gap-5 md:flex">
          <a
            href={GITHUB_REPO_URL}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Cloakroom on GitHub"
            className="inline-flex h-8 w-8 items-center justify-center rounded-full text-[#a1a1aa] transition-colors hover:text-white"
          >
            <GitHubIcon />
          </a>

          <a
            href={DOCS_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[14px] font-normal text-[#a1a1aa] transition-colors hover:text-white"
          >
            Docs
          </a>

          <Link
            to={CONTROL_ROOM_PATH}
            className="inline-flex h-8.5 items-center rounded-full bg-white px-4 text-[13px] font-medium tracking-[-0.01em] text-[#0a0a0a] transition-colors hover:bg-[#e4e4e7]"
          >
            Open Control Room
          </Link>
        </div>

        {/* Mobile menu button */}
        <button
          type="button"
          onClick={() => setMobileOpen((prev) => !prev)}
          aria-expanded={mobileOpen}
          aria-controls="mobile-primary-menu"
          aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
          className="inline-flex h-9 w-9 cursor-pointer items-center justify-center rounded-md border border-white/[0.12] bg-[#121214] text-white transition-colors hover:border-white/25 md:hidden"
        >
          {mobileOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
        </button>
      </nav>

      {/* Mobile navigation drawer */}
      {mobileOpen ? (
        <div
          id="mobile-primary-menu"
          className="border-t border-white/[0.08] bg-[#0a0a0a] px-5 py-4 sm:px-6 md:hidden"
        >
          <ul className="space-y-2.5 border-b border-white/[0.08] pb-4">
            {RESERVED_NAV_SECTIONS.map((item) => (
              <li key={item.label} className="flex items-center justify-between py-1">
                <span
                  role="link"
                  aria-disabled="true"
                  className="cursor-not-allowed text-[14px] text-[#71717a] select-none"
                >
                  {item.label}
                </span>
                <span className="text-[11px] text-[#52525b]">Unavailable</span>
              </li>
            ))}
          </ul>

          <div className="mt-4 flex flex-col gap-3">
            <div className="flex items-center justify-between">
              <a
                href={DOCS_URL}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => setMobileOpen(false)}
                className="text-[14px] text-[#a1a1aa] hover:text-white"
              >
                Docs
              </a>
              <a
                href={GITHUB_REPO_URL}
                target="_blank"
                rel="noopener noreferrer"
                aria-label="Cloakroom on GitHub"
                onClick={() => setMobileOpen(false)}
                className="inline-flex items-center gap-2 text-[14px] text-[#a1a1aa] hover:text-white"
              >
                <GitHubIcon />
                <span>GitHub</span>
              </a>
            </div>

            <Link
              to={CONTROL_ROOM_PATH}
              onClick={() => setMobileOpen(false)}
              className="inline-flex h-10 w-full items-center justify-center rounded-full bg-white px-4 text-[13px] font-medium text-[#0a0a0a] transition-colors hover:bg-[#e4e4e7]"
            >
              Open Control Room
            </Link>
          </div>
        </div>
      ) : null}
    </header>
  );
}
