import { Navigate, useLocation } from 'react-router';
import { viewSearch } from '@/control-room/workspaceViews';

export function LegacyControlRoomRedirect({ path, view }: { path: string; view: string }) {
  const { search, hash, state } = useLocation();

  return (
    <Navigate
      replace
      to={{ pathname: path, search: viewSearch(search, view), hash }}
      state={state}
    />
  );
}
