import type { LucideIcon } from 'lucide-react';
import { Activity, History, LayoutDashboard, Server, Settings, Shield } from 'lucide-react';

export interface NavRouteItem {
  readonly id: 'overview' | 'activity' | 'transactions' | 'security' | 'servers' | 'settings';
  readonly path: string;
  readonly label: string;
  readonly icon: LucideIcon;
  readonly description: string;
  readonly implemented: boolean;
}

export const APP_VERSION = 'v0.2.0-proto';

export const NAV_ROUTES: readonly NavRouteItem[] = [
  {
    id: 'overview',
    path: '/',
    label: 'Overview',
    icon: LayoutDashboard,
    description: 'Operational CloakKernel telemetry, approvals, execution activity, and health.',
    implemented: true,
  },
  {
    id: 'activity',
    path: '/activity',
    label: 'Activity',
    icon: Activity,
    description: 'Full MCP tool invocation stream with cloaked vs. local payload inspection.',
    implemented: false,
  },
  {
    id: 'transactions',
    path: '/transactions',
    label: 'Transactions',
    icon: History,
    description: 'Append-only WAL transaction ledger, checksums, and verified LIFO undo.',
    implemented: false,
  },
  {
    id: 'security',
    path: '/security',
    label: 'Security',
    icon: Shield,
    description: 'Privacy tiers, gazetteer sources, taint lineage, and policy enforcement.',
    implemented: false,
  },
  {
    id: 'servers',
    path: '/servers',
    label: 'Servers',
    icon: Server,
    description: 'Connected downstream MCP servers, reversibility bindings, and DriftWatch pins.',
    implemented: false,
  },
  {
    id: 'settings',
    path: '/settings',
    label: 'Settings',
    icon: Settings,
    description: 'Vault custody lifecycle, timeout profiles, and Control Room preferences.',
    implemented: false,
  },
] as const;

export function findNavRoute(pathname: string): NavRouteItem | undefined {
  if (pathname === '/') {
    return NAV_ROUTES[0];
  }
  return NAV_ROUTES.find(
    (route) =>
      route.path !== '/' && (pathname === route.path || pathname.startsWith(`${route.path}/`)),
  );
}
