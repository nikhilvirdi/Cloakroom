import { createBrowserRouter } from 'react-router';
import { AppShell } from '@/components/layout/AppShell';
import { NAV_ROUTES } from '@/config/navigation';
import { OverviewPage } from '@/features/overview/OverviewPage';
import { ModulePlaceholderPage, NotFoundPage } from '@/pages/ModulePlaceholderPage';

export const router = createBrowserRouter([
  {
    path: '/',
    element: <AppShell />,
    children: [
      {
        index: true,
        element: <OverviewPage />,
      },
      ...NAV_ROUTES.filter((route) => !route.implemented).map((route) => ({
        path: route.path.slice(1),
        element: <ModulePlaceholderPage route={route} />,
      })),
      {
        path: '*',
        element: <NotFoundPage />,
      },
    ],
  },
]);
