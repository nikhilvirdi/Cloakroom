import { createBrowserRouter, Navigate } from 'react-router';
import { CONTROL_ROOM_ROUTES } from '@/config/navigation';
import { ControlRoomLayout } from '@/layouts/ControlRoomLayout';
import { NotFoundView, RoutePlaceholder } from '@/layouts/RoutePlaceholder';

export const router = createBrowserRouter([
  {
    path: '/',
    element: <ControlRoomLayout />,
    children: [
      {
        index: true,
        element: <Navigate to="/live" replace />,
      },
      ...CONTROL_ROOM_ROUTES.map((route) => ({
        path: route.path.slice(1),
        element: <RoutePlaceholder route={route} />,
      })),
      {
        path: '*',
        element: <NotFoundView />,
      },
    ],
  },
]);
