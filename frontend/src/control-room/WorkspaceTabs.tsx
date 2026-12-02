import type { KeyboardEvent, ReactNode } from 'react';
import type { WorkspaceView } from './workspaceViews';

export function WorkspaceTabs<T extends string>({
  id,
  label,
  views,
  view,
  onChange,
  disabled = false,
  children,
}: {
  id: string;
  label: string;
  views: readonly WorkspaceView<T>[];
  view: T;
  onChange: (view: T) => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  function handleKey(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let next: WorkspaceView<T> | undefined;
    switch (event.key) {
      case 'ArrowLeft':
        next = views[(index + views.length - 1) % views.length];
        break;
      case 'ArrowRight':
        next = views[(index + 1) % views.length];
        break;
      case 'Home':
        next = views[0];
        break;
      case 'End':
        next = views.at(-1);
        break;
      default:
        return;
    }
    event.preventDefault();
    if (!next || disabled) return;
    onChange(next.id);
    document.getElementById(`${id}-tab-${next.id}`)?.focus();
  }

  return (
    <>
      <div className="cr-view-tabs" role="tablist" aria-label={label}>
        {views.map((tab, index) => (
          <button
            key={tab.id}
            id={`${id}-tab-${tab.id}`}
            type="button"
            role="tab"
            aria-selected={view === tab.id}
            aria-controls={`${id}-panel-${tab.id}`}
            aria-disabled={disabled || undefined}
            tabIndex={view === tab.id ? 0 : -1}
            onClick={() => {
              if (!disabled) onChange(tab.id);
            }}
            onKeyDown={(event) => handleKey(event, index)}
          >
            {tab.label}
          </button>
        ))}
      </div>
      {views.map((tab) => (
        <section
          key={tab.id}
          id={`${id}-panel-${tab.id}`}
          className="cr-view-panel"
          role="tabpanel"
          aria-labelledby={`${id}-tab-${tab.id}`}
          tabIndex={0}
          hidden={view !== tab.id}
        >
          {view === tab.id ? children : null}
        </section>
      ))}
    </>
  );
}
