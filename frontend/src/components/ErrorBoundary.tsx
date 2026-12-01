import { ShieldAlert } from 'lucide-react';
import { Component, type ErrorInfo, type ReactNode } from 'react';
import { Button } from './Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from './Card';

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
    // Fail closed without surfacing raw runtime details in the UI DOM.
    console.error('Control Room UI render boundary triggered', {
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
        <Card className="mx-auto mt-10 max-w-lg border-[var(--status-danger-border)]">
          <CardHeader>
            <div className="flex items-center gap-2.5">
              <ShieldAlert className="h-4 w-4 text-danger" />
              <div>
                <CardTitle>View Rendering Halted</CardTitle>
                <CardDescription>
                  Fail-closed boundary prevented unverified UI state from rendering.
                </CardDescription>
              </div>
            </div>
          </CardHeader>
          <CardContent className="flex items-center justify-between gap-4">
            <span className="font-mono text-xs text-text-muted">
              No sensitive payload data was exposed.
            </span>
            <Button variant="secondary" size="sm" onClick={this.handleReset}>
              Reset View
            </Button>
          </CardContent>
        </Card>
      );
    }

    return this.props.children;
  }
}
