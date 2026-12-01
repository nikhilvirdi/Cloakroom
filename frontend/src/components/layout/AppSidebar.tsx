import { Moon, PanelLeftClose, PanelLeftOpen, Sun } from 'lucide-react';
import { NavLink } from 'react-router';
import { Badge } from '@/components/ui/badge';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { APP_VERSION, NAV_ROUTES } from '@/config/navigation';
import type { ThemeMode } from '@/hooks/useTheme';
import { cn } from '@/lib/cn';
import type { KernelConnectionStatus } from '@/types';

export interface AppSidebarProps {
  readonly collapsed: boolean;
  readonly onToggleCollapse: () => void;
  readonly theme: ThemeMode;
  readonly onToggleTheme: () => void;
  readonly kernelConnection: KernelConnectionStatus;
  readonly pendingApprovalsCount: number;
  readonly onNavigate?: () => void;
  readonly mobile?: boolean;
}

function CloakroomMark() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 18 18"
      fill="none"
      aria-hidden="true"
      className="shrink-0 text-text-primary"
    >
      <rect
        x="1.5"
        y="1.5"
        width="15"
        height="15"
        rx="3.5"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeOpacity="0.85"
      />
      <path
        d="M11.5 6.25A3.5 3.5 0 1 0 11.5 11.75"
        stroke="var(--accent)"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <circle cx="11.5" cy="9" r="1.15" fill="currentColor" />
    </svg>
  );
}

function kernelLabel(status: KernelConnectionStatus): {
  readonly text: string;
  readonly dotClass: string;
} {
  switch (status) {
    case 'disconnected':
      return { text: 'Disconnected', dotClass: 'bg-[var(--status-danger-dot)]' };
    case 'degraded':
      return { text: 'Degraded (demo)', dotClass: 'bg-[var(--status-pending-dot)]' };
    case 'syncing':
      return { text: 'Syncing (demo)', dotClass: 'bg-accent' };
    default:
      return { text: 'Demo fixture', dotClass: 'bg-[var(--status-success-dot)]' };
  }
}

export function AppSidebar({
  collapsed,
  onToggleCollapse,
  theme,
  onToggleTheme,
  kernelConnection,
  pendingApprovalsCount,
  onNavigate,
  mobile = false,
}: AppSidebarProps) {
  const compact = collapsed && !mobile;
  const kernel = kernelLabel(kernelConnection);

  return (
    <div className="flex h-full flex-col bg-sidebar text-text-primary">
      {/* Brand bar */}
      <div
        className={cn(
          'flex h-[var(--topbar-height)] shrink-0 items-center border-b border-border-default',
          compact ? 'justify-center px-2' : 'justify-between px-3',
        )}
      >
        <NavLink
          to="/"
          onClick={onNavigate}
          className="flex min-w-0 items-center gap-2.5 rounded-[var(--radius-sm)] focus-visible:outline-none"
          aria-label="Cloakroom Overview"
        >
          <CloakroomMark />
          {!compact ? (
            <span className="truncate text-[13px] font-semibold tracking-[-0.02em] text-text-primary">
              Cloakroom
            </span>
          ) : null}
        </NavLink>
        {!compact ? (
          <Badge variant="outline" className="text-[10px]">
            DEMO
          </Badge>
        ) : null}
      </div>

      {/* Primary navigation */}
      <nav aria-label="Control Room navigation" className="flex-1 space-y-0.5 px-2 py-2.5">
        {NAV_ROUTES.map((item) => {
          const Icon = item.icon;
          const showPending = item.id === 'overview' && pendingApprovalsCount > 0;

          const linkElement = (
            <NavLink
              key={item.id}
              to={item.path}
              end={item.path === '/'}
              onClick={onNavigate}
              className={({ isActive }) =>
                cn(
                  'group relative flex h-8 items-center rounded-[var(--radius-md)] border text-[13px] transition-colors duration-100',
                  compact ? 'justify-center px-0' : 'justify-between px-2.5',
                  isActive
                    ? 'border-border-default bg-active font-medium text-text-primary'
                    : 'border-transparent text-text-secondary hover:bg-hover hover:text-text-primary',
                )
              }
            >
              {({ isActive }) => (
                <>
                  <span className="flex min-w-0 items-center gap-2.5">
                    <Icon
                      className={cn(
                        'h-4 w-4 shrink-0 transition-colors',
                        isActive
                          ? 'text-text-primary'
                          : 'text-text-muted group-hover:text-text-primary',
                      )}
                      strokeWidth={1.75}
                    />
                    {!compact ? <span className="truncate">{item.label}</span> : null}
                  </span>
                  {showPending && !compact ? (
                    <Badge variant="pending" className="tabular-nums">
                      {pendingApprovalsCount}
                    </Badge>
                  ) : null}
                  {showPending && compact ? (
                    <span
                      aria-label={`${pendingApprovalsCount} pending approvals`}
                      className="absolute top-1.5 right-1.5 h-1.5 w-1.5 rounded-full bg-[var(--status-pending-dot)]"
                    />
                  ) : null}
                </>
              )}
            </NavLink>
          );

          if (compact) {
            return (
              <Tooltip key={item.id}>
                <TooltipTrigger asChild>{linkElement}</TooltipTrigger>
                <TooltipContent side="right">
                  {item.label}
                  {showPending ? ` (${pendingApprovalsCount} pending)` : ''}
                </TooltipContent>
              </Tooltip>
            );
          }

          return linkElement;
        })}
      </nav>

      {/* Compact operational footer */}
      <div className="border-t border-border-default p-2">
        {!compact ? (
          <div className="mb-1.5 flex items-center justify-between px-2 py-1">
            <span className="inline-flex items-center gap-2 font-mono text-[11px] text-text-secondary">
              <span className={cn('h-1.5 w-1.5 rounded-full', kernel.dotClass)} aria-hidden />
              <span>{kernel.text}</span>
            </span>
            <span className="font-mono text-[10px] text-text-muted tabular-nums">
              {APP_VERSION}
            </span>
          </div>
        ) : (
          <div className="mb-1.5 flex justify-center py-1">
            <Tooltip>
              <TooltipTrigger asChild>
                <span
                  tabIndex={0}
                  aria-label={`Kernel status: ${kernel.text}`}
                  className="inline-flex h-5 w-5 items-center justify-center rounded-[var(--radius-sm)]"
                >
                  <span className={cn('h-2 w-2 rounded-full', kernel.dotClass)} />
                </span>
              </TooltipTrigger>
              <TooltipContent side="right">
                {kernel.text} · {APP_VERSION}
              </TooltipContent>
            </Tooltip>
          </div>
        )}

        <div className={cn('flex items-center gap-1', compact ? 'flex-col' : 'justify-between')}>
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                onClick={onToggleTheme}
                aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
                className={cn(
                  'inline-flex h-7 cursor-pointer items-center rounded-[var(--radius-md)] border border-transparent text-xs text-text-secondary transition-colors hover:border-border-default hover:bg-hover hover:text-text-primary',
                  compact ? 'w-8 justify-center px-0' : 'flex-1 justify-start gap-2 px-2',
                )}
              >
                {theme === 'dark' ? (
                  <Sun className="h-3.5 w-3.5 shrink-0" />
                ) : (
                  <Moon className="h-3.5 w-3.5 shrink-0" />
                )}
                {!compact ? <span>{theme === 'dark' ? 'Light theme' : 'Dark theme'}</span> : null}
              </button>
            </TooltipTrigger>
            <TooltipContent side={compact ? 'right' : 'top'}>
              Toggle dark / light theme
            </TooltipContent>
          </Tooltip>

          {!mobile ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  onClick={onToggleCollapse}
                  aria-label={collapsed ? 'Expand sidebar ([)' : 'Collapse sidebar ([)'}
                  className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-[var(--radius-md)] border border-transparent text-text-muted transition-colors hover:border-border-default hover:bg-hover hover:text-text-primary"
                >
                  {collapsed ? (
                    <PanelLeftOpen className="h-3.5 w-3.5" />
                  ) : (
                    <PanelLeftClose className="h-3.5 w-3.5" />
                  )}
                </button>
              </TooltipTrigger>
              <TooltipContent side={compact ? 'right' : 'top'}>
                {collapsed ? 'Expand sidebar' : 'Collapse sidebar'} ( [ )
              </TooltipContent>
            </Tooltip>
          ) : null}
        </div>
      </div>
    </div>
  );
}
