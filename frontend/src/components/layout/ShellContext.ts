import { createContext, useContext } from 'react';
import type { ThemeMode } from '@/hooks/useTheme';
import type { DemoScenario, OverviewResponse, TimeRangeKey } from '@/types';

export interface ControlRoomShellContextValue {
  readonly theme: ThemeMode;
  readonly toggleTheme: () => void;
  readonly sidebarCollapsed: boolean;
  readonly toggleSidebar: () => void;
  readonly timeRange: TimeRangeKey;
  readonly setTimeRange: (range: TimeRangeKey) => void;
  readonly scenario: DemoScenario;
  readonly setScenario: (scenario: DemoScenario) => void;
  readonly overview: OverviewResponse;
}

export const ControlRoomShellContext = createContext<ControlRoomShellContextValue | null>(null);

export function useControlRoomShell(): ControlRoomShellContextValue {
  const ctx = useContext(ControlRoomShellContext);
  if (!ctx) {
    throw new Error('useControlRoomShell must be rendered inside AppShell');
  }
  return ctx;
}
