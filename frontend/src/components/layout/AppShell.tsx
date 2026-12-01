import { useCallback, useMemo, useState } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router';
import { ErrorBoundary } from '@/components/common/ErrorBoundary';
import { Sheet, SheetContent } from '@/components/ui/sheet';
import { findNavRoute } from '@/config/navigation';
import { getOverviewSnapshot } from '@/data';
import { useKeyboardShortcut } from '@/hooks/useKeyboardShortcut';
import { useTheme } from '@/hooks/useTheme';
import { cn } from '@/lib/cn';
import type { DemoScenario, TimeRangeKey } from '@/types';
import { AppSidebar } from './AppSidebar';
import { ControlRoomShellContext } from './ShellContext';
import { TopHeader } from './TopHeader';

const SIDEBAR_STORAGE_KEY = 'cloakroom-sidebar-collapsed';

function readSidebarPreference(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === 'true';
  } catch {
    return false;
  }
}

export function AppShell() {
  const { theme, toggleTheme } = useTheme();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(readSidebarPreference);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [timeRange, setTimeRange] = useState<TimeRangeKey>('24h');
  const [scenario, setScenario] = useState<DemoScenario>('nominal');

  const location = useLocation();
  const navigate = useNavigate();

  const toggleSidebar = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(next));
      } catch {
        // Ignore storage write restriction.
      }
      return next;
    });
  }, []);

  useKeyboardShortcut('[', toggleSidebar);

  const overview = useMemo(() => getOverviewSnapshot(timeRange, scenario), [timeRange, scenario]);

  const activeRoute = findNavRoute(location.pathname);
  const pageTitle = activeRoute?.label ?? 'Not found';

  const handlePendingShortcut = useCallback(() => {
    if (location.pathname !== '/') {
      navigate('/');
      window.setTimeout(() => {
        document.getElementById('pending-approvals')?.scrollIntoView({ behavior: 'smooth' });
      }, 60);
      return;
    }
    const target = document.getElementById('pending-approvals');
    if (target) {
      target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, [location.pathname, navigate]);

  const shellValue = useMemo(
    () => ({
      theme,
      toggleTheme,
      sidebarCollapsed,
      toggleSidebar,
      timeRange,
      setTimeRange,
      scenario,
      setScenario,
      overview,
    }),
    [theme, toggleTheme, sidebarCollapsed, toggleSidebar, timeRange, scenario, overview],
  );

  return (
    <ControlRoomShellContext.Provider value={shellValue}>
      <div className="flex min-h-screen bg-app text-text-primary">
        {/* Desktop persistent navigation rail */}
        <aside
          className={cn(
            'hidden shrink-0 border-r border-border-default transition-[width] duration-150 lg:sticky lg:top-0 lg:block lg:h-screen',
            sidebarCollapsed ? 'w-[var(--sidebar-width-collapsed)]' : 'w-[var(--sidebar-width)]',
          )}
        >
          <AppSidebar
            collapsed={sidebarCollapsed}
            onToggleCollapse={toggleSidebar}
            theme={theme}
            onToggleTheme={toggleTheme}
            kernelConnection={overview.kernelConnection}
            pendingApprovalsCount={overview.metrics.pendingApprovals}
          />
        </aside>

        {/* Mobile/tablet slide-over sidebar */}
        <Sheet open={mobileNavOpen} onOpenChange={setMobileNavOpen}>
          <SheetContent side="left" className="p-0" aria-label="Navigation drawer">
            <AppSidebar
              collapsed={false}
              mobile
              onToggleCollapse={toggleSidebar}
              theme={theme}
              onToggleTheme={toggleTheme}
              kernelConnection={overview.kernelConnection}
              pendingApprovalsCount={overview.metrics.pendingApprovals}
              onNavigate={() => setMobileNavOpen(false)}
            />
          </SheetContent>
        </Sheet>

        {/* Main workspace column */}
        <div className="flex min-w-0 flex-1 flex-col">
          <TopHeader
            pageTitle={pageTitle}
            kernelConnection={overview.kernelConnection}
            timeRange={timeRange}
            onChangeTimeRange={setTimeRange}
            scenario={scenario}
            onChangeScenario={setScenario}
            lastSyncAt={overview.lastSyncAt}
            pendingApprovalsCount={overview.metrics.pendingApprovals}
            onOpenPendingShortcut={handlePendingShortcut}
            onOpenMobileNav={() => setMobileNavOpen(true)}
          />

          <main className="flex-1 overflow-x-hidden">
            <div className="mx-auto max-w-[1440px] p-4 sm:p-5">
              <ErrorBoundary>
                <Outlet />
              </ErrorBoundary>
            </div>
          </main>
        </div>
      </div>
    </ControlRoomShellContext.Provider>
  );
}
