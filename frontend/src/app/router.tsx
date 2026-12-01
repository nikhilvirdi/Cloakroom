import { createBrowserRouter } from 'react-router';
import { ControlRoomPlaceholderPage } from '@/pages/ControlRoomPlaceholderPage';
import { HomePage } from '@/pages/HomePage';

export const router = createBrowserRouter([
  {
    path: '/',
    element: <HomePage />,
  },
  {
    path: '/activity',
    element: <ControlRoomPlaceholderPage kind="activity" />,
  },
  {
    path: '*',
    element: <ControlRoomPlaceholderPage kind="not-found" />,
  },
]);
