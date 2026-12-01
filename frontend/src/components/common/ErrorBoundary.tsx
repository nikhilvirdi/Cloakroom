import { AlertTriangle } from 'lucide-react';
import { Component, type ErrorInfo, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';

export interface ErrorBoundaryProps {
  readonly children: ReactNode;
}

interface ErrorBoundaryState {
  readonly hasError: boolean;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  override state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('Control Room UI boundary caught error', {
      name: error.name,
      componentStack: info.componentStack,
    });
  }

  private handleReset = (): void => {
    this.setState({ hasError: false });
  };

  override render(): ReactNode {
    if (this.state.hasError) {
      return (
        <div className="mx-auto mt-8 max-w-lg rounded-[var(--radius-lg)] border border-[var(--status-danger-border)] bg-surface p-4">
          <div className="flex items-start gap-3">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
            <div className="min-w-0 flex-1 space-y-2">
              <p className="text-[13px] font-medium text-text-primary">
                Interface rendering halted cleanly
              </p>
              <p className="text-xs text-text-secondary">
                A fail-closed boundary prevented unverified component state from rendering.
              </p>
              <Button variant="secondary" size="xs" onClick={this.handleReset}>
                Retry View
              </Button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
