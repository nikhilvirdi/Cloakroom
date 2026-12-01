import { Check, Copy } from 'lucide-react';
import { useState } from 'react';
import { cn } from '@/lib/cn';

export interface CodeBlockProps {
  readonly content: string;
  readonly label?: string;
  readonly copyable?: boolean;
  readonly className?: string;
}

/**
 * Renders untrusted payloads exclusively as React JSX text nodes (never HTML interpolation).
 */
export function CodeBlock({ content, label, copyable = false, className }: CodeBlockProps) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    if (!navigator.clipboard) {
      return;
    }
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div
      className={cn(
        'overflow-hidden rounded-[var(--radius-md)] border border-border-default bg-code',
        className,
      )}
    >
      {label || copyable ? (
        <div className="flex items-center justify-between border-b border-border-subtle px-2.5 py-1.5">
          <span className="font-mono text-[11px] text-text-muted">{label ?? 'payload'}</span>
          {copyable ? (
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex cursor-pointer items-center gap-1 font-mono text-[11px] text-text-muted transition-colors hover:text-text-primary"
              aria-label={copied ? 'Copied text' : 'Copy text'}
            >
              {copied ? <Check className="h-3 w-3 text-success" /> : <Copy className="h-3 w-3" />}
              <span>{copied ? 'Copied' : 'Copy'}</span>
            </button>
          ) : null}
        </div>
      ) : null}
      <pre className="overflow-x-auto p-2.5 font-mono text-[12px] leading-relaxed break-words whitespace-pre-wrap text-text-secondary">
        <code>{content}</code>
      </pre>
    </div>
  );
}
