import { createBrowserRouter } from 'react-router';
import { NotFoundPage } from '@/pages/NotFoundPage';
import { HomePage } from '@/pages/HomePage';
import { ControlRoomLayout } from '@/control-room/ControlRoomLayout';
import { ApprovalsPage } from '@/control-room/ApprovalsPage';
import {
  APPROVALS_PATH,
  CONTROL_ROOM_PATH,
  OBSERVABILITY_PATH,
  SECURITY_PATH,
} from '@/config/links';
import { LegacyControlRoomRedirect } from './LegacyControlRoomRedirect';

const openingWorkspace = (
  <p className="cr-small" role="status">
    Opening Control Room…
  </p>
);

export const router = createBrowserRouter([
  {
    path: '/',
    element: <HomePage />,
  },
  {
    element: <ControlRoomLayout />,
    children: [
      {
        path: CONTROL_ROOM_PATH,
        lazy: async () => ({
          Component: (await import('@/control-room/ActivityPage')).ActivityPage,
        }),
        hydrateFallbackElement: openingWorkspace,
      },
      { path: APPROVALS_PATH, element: <ApprovalsPage /> },
      {
        path: OBSERVABILITY_PATH,
        lazy: async () => ({
          Component: (await import('@/control-room/ObservabilityPage')).ObservabilityPage,
        }),
        hydrateFallbackElement: openingWorkspace,
      },
      {
        path: SECURITY_PATH,
        lazy: async () => ({ Component: (await import('@/control-room/SecurityPage')).default }),
        hydrateFallbackElement: openingWorkspace,
      },
    ],
  },
  {
    path: '/transactions',
    element: <LegacyControlRoomRedirect path={CONTROL_ROOM_PATH} view="transactions" />,
  },
  {
    path: '/integrations',
    element: <LegacyControlRoomRedirect path={SECURITY_PATH} view="servers-tools" />,
  },
  {
    path: '*',
    element: <NotFoundPage />,
  },
]);
