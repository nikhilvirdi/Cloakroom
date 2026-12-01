import { ArrowLeft, Compass, Layers } from 'lucide-react';
import { Link } from 'react-router';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { NavRouteItem } from '@/config/navigation';

export interface ModulePlaceholderPageProps {
  readonly route: NavRouteItem;
}

export function ModulePlaceholderPage({ route }: ModulePlaceholderPageProps) {
  const Icon = route.icon;

  return (
    <div className="mx-auto max-w-2xl py-8">
      <div className="rounded-[var(--radius-lg)] border border-border-default bg-surface p-5">
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--radius-md)] border border-border-default bg-app text-text-secondary">
              <Icon className="h-4 w-4" />
            </span>
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-medium text-text-primary">{route.label}</h2>
                <Badge variant="outline">
                  <Layers className="h-3 w-3" />
                  <span>Placeholder route</span>
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-text-secondary">{route.description}</p>
            </div>
          </div>
        </div>

        <div className="mt-4 flex items-center justify-between gap-3 border-t border-border-subtle pt-3.5">
          <span className="font-mono text-[11px] text-text-muted">
            Path {route.path} reserved for next phase
          </span>
          <Button variant="secondary" size="xs" asChild>
            <Link to="/">
              <ArrowLeft className="h-3 w-3" />
              <span>Return to Overview</span>
            </Link>
          </Button>
        </div>
      </div>
    </div>
  );
}

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-md py-12">
      <div className="flex flex-col items-center rounded-[var(--radius-lg)] border border-dashed border-border-default bg-surface px-6 py-8 text-center">
        <Compass className="mb-3 h-5 w-5 text-text-muted" />
        <h2 className="text-sm font-medium text-text-primary">Route not found</h2>
        <p className="mt-1 text-xs text-text-muted">
          This path is not configured in the Cloakroom Control Room router.
        </p>
        <Button variant="secondary" size="xs" className="mt-4" asChild>
          <Link to="/">
            <ArrowLeft className="h-3 w-3" />
            <span>Back to Overview</span>
          </Link>
        </Button>
      </div>
    </div>
  );
}
