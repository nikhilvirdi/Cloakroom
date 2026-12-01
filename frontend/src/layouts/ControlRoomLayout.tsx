import { Menu, Shield, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router';
import { Badge, ErrorBoundary, StatusIndicator } from '@/components';
import { CONTROL_ROOM_ROUTES, findRouteByPath, type RouteDefinition } from '@/config/navigation';
import { cn } from '@/lib/cn';
import { formatCount } from '@/lib/format';
import { isLoopbackAddress } from '@/lib/security';
import { getControlRoomSnapshot } from '@/mocks';

function SidebarBrand() {
  return (
    <div className="flex h-[var(--topbar-height)] shrink-0 items-center justify-between border-b border-border-subtle px-4">
      <div className="flex items-center gap-2.5">
        <span className="flex h-6 w-6 items-center justify-center rounded-[var(--radius-sm)] border border-border-default bg-surface text-text-primary">
          <Shield className="h-3.5 w-3.5" strokeWidth={1.75} />
        </span>
        <span className="text-[13px] font-medium tracking-[-0.015em] text-text-primary">
          Cloakroom
        </span>
      </div>
      <Badge variant="outline">CTRL</Badge>
    </div>
  );
}

interface SidebarNavProps {
  readonly routes: readonly RouteDefinition[];
  readonly pendingApprovalsCount: number;
  readonly quarantinedPinsCount: number;
  readonly onNavigate?: () => void;
}

function SidebarNav({
  routes,
  pendingApprovalsCount,
  quarantinedPinsCount,
  onNavigate,
}: SidebarNavProps) {
  return (
    <nav className="flex-1 space-y-1 px-2.5 py-3" aria-label="Control Room views">
      <div className="px-2 pb-1.5 font-mono text-[10px] tracking-[0.08em] text-text-subtle uppercase">
        Control Room
      </div>
      {routes.map((route) => {
        const Icon = route.icon;
        const badgeCount =
          route.id === 'approvals'
            ? pendingApprovalsCount
            : route.id === 'catalog'
              ? quarantinedPinsCount
              : 0;

        return (
          <NavLink
            key={route.id}
            to={route.path}
            onClick={onNavigate}
            className={({ isActive }) =>
              cn(
                'group flex items-center justify-between rounded-[var(--radius-md)] border px-2.5 py-1.5 text-[13px] transition-colors duration-150',
                isActive
                  ? 'border-border-subtle bg-surface-active font-medium text-text-primary'
                  : 'border-transparent text-text-secondary hover:bg-surface-hover hover:text-text-primary',
              )
            }
          >
            <span className="flex min-w-0 items-center gap-2.5">
              <Icon className="h-3.5 w-3.5 shrink-0 text-text-muted group-hover:text-text-primary" />
              <span className="truncate">{route.label}</span>
            </span>
            {badgeCount > 0 ? (
              <Badge
                variant={route.id === 'catalog' ? 'danger' : 'caution'}
                className="tabular-nums"
              >
                {badgeCount}
              </Badge>
            ) : null}
          </NavLink>
        );
      })}
    </nav>
  );
}

export function ControlRoomLayout() {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const location = useLocation();
  const snapshot = getControlRoomSnapshot();
  const activeRoute = findRouteByPath(location.pathname);

  useEffect(() => {
    if (!mobileMenuOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMobileMenuOpen(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [mobileMenuOpen]);

  const { system, dataSource } = snapshot;
  const loopbackVerified = isLoopbackAddress(system.bindAddress);

  return (
    <div className="flex min-h-screen bg-canvas text-text-primary">
      {/* Desktop fixed navigation rail */}
      <aside className="hidden w-[var(--sidebar-width)] shrink-0 flex-col border-r border-border-subtle bg-panel lg:flex">
        <SidebarBrand />
        <SidebarNav
          routes={CONTROL_ROOM_ROUTES}
          pendingApprovalsCount={system.pendingApprovalsCount}
          quarantinedPinsCount={system.quarantinedPinsCount}
        />
        <div className="space-y-2.5 border-t border-border-subtle p-3">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[11px] text-text-muted">Vault</span>
            <span className="font-mono text-[11px] text-text-primary tabular-nums">
              {system.vaultRevision.generationId} · #{system.vaultRevision.committedSeq}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="font-mono text-[11px] text-text-muted">Bind</span>
            <Badge variant={loopbackVerified ? 'verified' : 'danger'}>{system.bindAddress}</Badge>
          </div>
          <div className="flex items-center justify-between">
            <span className="font-mono text-[11px] text-text-muted">Source</span>
            <Badge variant={dataSource === 'mock' ? 'outline' : 'verified'}>
              {dataSource === 'mock' ? 'MOCK DATA' : 'LIVE API'}
            </Badge>
          </div>
        </div>
      </aside>

      {/* Mobile slide-over drawer */}
      {mobileMenuOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <button
            type="button"
            className="fixed inset-0 bg-black/60"
            aria-label="Close navigation menu"
            onClick={() => setMobileMenuOpen(false)}
          />
          <aside className="relative z-50 flex w-[var(--sidebar-width)] flex-col border-r border-border-default bg-panel">
            <div className="flex h-[var(--topbar-height)] items-center justify-between border-b border-border-subtle px-4">
              <span className="text-[13px] font-medium text-text-primary">Cloakroom</span>
              <button
                type="button"
                className="rounded-[var(--radius-sm)] p-1 text-text-muted hover:bg-surface-hover hover:text-text-primary"
                onClick={() => setMobileMenuOpen(false)}
                aria-label="Close navigation"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <SidebarNav
              routes={CONTROL_ROOM_ROUTES}
              pendingApprovalsCount={system.pendingApprovalsCount}
              quarantinedPinsCount={system.quarantinedPinsCount}
              onNavigate={() => setMobileMenuOpen(false)}
            />
          </aside>
        </div>
      ) : null}

      {/* Main workspace column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-[var(--topbar-height)] items-center justify-between gap-4 border-b border-border-subtle bg-panel/85 px-4 backdrop-blur-sm sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-sm)] border border-border-subtle bg-surface text-text-secondary hover:text-text-primary lg:hidden"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation menu"
              aria-expanded={mobileMenuOpen}
            >
              <Menu className="h-4 w-4" />
            </button>
            <div className="flex min-w-0 items-center gap-2 font-mono text-xs">
              <span className="text-text-subtle">control-room</span>
              <span className="text-text-subtle">/</span>
              <span className="truncate text-text-primary">
                {activeRoute ? activeRoute.shortLabel.toLowerCase() : 'not-found'}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-3 sm:gap-4">
            <StatusIndicator
              state={system.daemonStatus}
              label={`Gateway ${system.daemonStatus}`}
              className="hidden sm:inline-flex"
            />
            <span className="hidden h-3 w-px bg-border-subtle md:inline-block" aria-hidden />
            <span className="hidden font-mono text-xs text-text-muted tabular-nums md:inline">
              Catalog {system.catalog.exposedTools}/{system.catalog.totalTools} · ~
              {formatCount(system.catalog.exposedTokensApprox)} tok
            </span>
            <Badge variant="neutral" className="hidden tabular-nums sm:inline-flex">
              {system.policyRevision}
            </Badge>
          </div>
        </header>

        <main className="flex-1">
          <div className="mx-auto max-w-[1360px] px-4 py-6 sm:px-6">
            <ErrorBoundary>
              <Outlet />
            </ErrorBoundary>
          </div>
        </main>
      </div>
    </div>
  );
}
