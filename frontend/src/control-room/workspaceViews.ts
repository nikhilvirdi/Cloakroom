import { useLocation, useNavigate } from 'react-router';

export const ACTIVITY_VIEWS = [
  { id: 'live-execution', label: 'Live Execution' },
  { id: 'transactions', label: 'Transactions' },
  { id: 'recovery', label: 'Recovery' },
] as const;

export const SECURITY_VIEWS = [
  { id: 'sessions-provenance', label: 'Sessions and Provenance' },
  { id: 'trust-permissions', label: 'Trust and Permissions' },
  { id: 'servers-tools', label: 'Servers and Tools' },
] as const;

export type WorkspaceView<T extends string> = { id: T; label: string };

export function viewSearch(search: string, id: string) {
  const params = new URLSearchParams(search);
  params.set('view', id);
  return `?${params.toString()}`;
}

export function useWorkspaceView<T extends string>(
  views: readonly [WorkspaceView<T>, ...WorkspaceView<T>[]],
) {
  const location = useLocation();
  const navigate = useNavigate();
  const requested = new URLSearchParams(location.search).get('view');
  const view = views.find(({ id }) => id === requested)?.id ?? views[0].id;

  function selectView(id: T) {
    if (id === view) return;
    void navigate(
      {
        pathname: location.pathname,
        search: viewSearch(location.search, id),
        hash: location.hash,
      },
      { state: location.state, preventScrollReset: true },
    );
  }

  return { view, selectView, location };
}
