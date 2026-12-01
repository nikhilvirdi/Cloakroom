import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { useViewportMotion } from '@/hooks/useViewportMotion';
import {
  BEATS,
  HOSTS,
  INSTALL_COMMAND,
  buildConfig,
  configurationAt,
  stageAt,
  transcriptAt,
  type ConfigField,
  type HostExample,
} from './integrationDemo';

interface DemoViewProps {
  readonly host: HostExample;
  readonly elapsed: number;
}

function Terminal({
  host,
  elapsed,
  running,
  onCopy,
}: DemoViewProps & {
  readonly running: boolean;
  readonly onCopy: () => void;
}) {
  const logRef = useRef<HTMLDivElement>(null);
  const lines = transcriptAt(host, elapsed);
  const lineCount = lines.length;

  useLayoutEffect(() => {
    const log = logRef.current;
    if (log) log.scrollTop = lineCount <= 1 ? 0 : log.scrollHeight;
  }, [host, lineCount]);

  return (
    <div className="integration-terminal">
      <div className="integration-pane-heading">
        <p>Terminal</p>
        <button type="button" onClick={onCopy}>
          Copy install command
        </button>
      </div>
      <div
        ref={logRef}
        tabIndex={0}
        role="region"
        aria-label="Simulated terminal output"
        className="integration-shell"
      >
        {lines.map((line, index) => (
          <p key={line.at} data-kind={line.kind}>
            {line.kind === 'command' ? (
              <span aria-hidden="true" className="integration-prompt">
                {'$ '}
              </span>
            ) : null}
            {line.prefix ? <span>{line.prefix + ' '}</span> : null}
            {line.visible}
            {running && index === lineCount - 1 && line.visible.length < line.text.length ? (
              <span className="integration-caret" aria-hidden="true" />
            ) : null}
          </p>
        ))}
      </div>
    </div>
  );
}

function ConfigPreview({
  host,
  elapsed,
  onCopy,
}: DemoViewProps & { readonly onCopy: (json: string) => void }) {
  const [selected, setSelected] = useState<ConfigField>('command');
  const detailId = useId();
  const config = configurationAt(host, elapsed);
  const descriptions: Record<ConfigField, string> = {
    server:
      'The host keeps the same server entry. The planned setup preserves the downstream launcher in local configuration.',
    command: 'The original launcher is ' + host.launcher + '. The wrapped entry invokes cloak.',
    args: 'The wrapped arguments launch the local stdio shim with serve --stdio.',
  };

  const field = (name: ConfigField, label: string) => (
    <button
      type="button"
      aria-label={'Inspect ' + name}
      aria-describedby={detailId + '-' + name}
      data-inspected={selected === name}
      onFocus={() => setSelected(name)}
      onPointerEnter={() => setSelected(name)}
      onClick={() => setSelected(name)}
    >
      {JSON.stringify(label)}
    </button>
  );

  return (
    <div className="integration-config" data-config-phase={config.phase}>
      <div className="integration-pane-heading">
        <p>{host.file}</p>
        <button
          type="button"
          disabled={config.phase === 'editing'}
          onClick={() =>
            onCopy(JSON.stringify(buildConfig(host, config.phase === 'wrapped'), null, 2))
          }
        >
          Copy example JSON
        </button>
      </div>

      <div className="integration-config-code" aria-label="Example MCP configuration">
        <div>{'{'}</div>
        <div>{'  "mcpServers": {'}</div>
        <div>
          {'    '}
          {field('server', host.server)}
          {': {'}
        </div>
        {host.cli ? <div>{'      "type": "stdio",'}</div> : null}
        <div>
          {'      '}
          {field('command', 'command')}
          {': '}
          <span className="integration-changed">{JSON.stringify(config.command)}</span>
          {','}
        </div>
        <div>
          {'      '}
          {field('args', 'args')}
          {': ['}
        </div>
        {config.args.map((arg, index) =>
          index === 0 || arg ? (
            <div className="integration-changed" key={index}>
              {'        '}
              {JSON.stringify(arg)}
              {config.args[index + 1] ? ',' : ''}
            </div>
          ) : null,
        )}
        <div>{'      ]'}</div>
        <div>{'    }'}</div>
        <div>{'  }'}</div>
        <div>{'}'}</div>
      </div>

      <p className="integration-field-note">{descriptions[selected]}</p>
      {(Object.entries(descriptions) as [ConfigField, string][]).map(([name, detail]) => (
        <span key={name} hidden id={detailId + '-' + name}>
          {detail}
        </span>
      ))}
    </div>
  );
}

export function OnboardingDemo() {
  const demoRef = useRef<HTMLDivElement>(null);
  const elapsedRef = useRef(0);
  const { isAnimating, prefersReducedMotion } = useViewportMotion(demoRef);
  const [host, setHost] = useState<HostExample>(HOSTS[0]);
  const [elapsed, setElapsed] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [staticOriginal, setStaticOriginal] = useState(false);
  const [copyStatus, setCopyStatus] = useState('');

  const displayedTime = prefersReducedMotion ? (staticOriginal ? 0 : BEATS.end) : elapsed;
  const finished = displayedTime === BEATS.end;
  const running = isAnimating && playing && !finished;

  useEffect(() => {
    if (!running) return;

    let frame = 0;
    let lastTime: number | undefined;
    let lastPaint = elapsedRef.current;
    const tick = (now: number) => {
      const delta = lastTime === undefined ? 0 : Math.min(64, now - lastTime);
      lastTime = now;
      const next = Math.min(BEATS.end, elapsedRef.current + delta);
      elapsedRef.current = next;

      if (next - lastPaint >= 36 || next === BEATS.end) {
        lastPaint = next;
        setElapsed(next);
      }
      if (next < BEATS.end) frame = window.requestAnimationFrame(tick);
    };

    frame = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(frame);
  }, [running]);

  const replay = () => {
    elapsedRef.current = 0;
    setElapsed(0);
    setPlaying(true);
    setStaticOriginal(true);
    setCopyStatus('');
  };

  const togglePlayback = () => {
    if (prefersReducedMotion) {
      setStaticOriginal(false);
    } else if (finished) {
      replay();
    } else {
      setPlaying((previous) => !previous);
    }
  };

  const copy = async (text: string, success: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopyStatus(success);
    } catch {
      setCopyStatus('Copy unavailable in this browser.');
    }
  };

  return (
    <figure className="integration-demo" aria-label="Illustrative CloakKernel onboarding">
      <div className="integration-toolbar">
        <div className="integration-controls" role="group" aria-label="MCP host examples">
          {HOSTS.map((option) => (
            <button
              type="button"
              key={option.name}
              aria-pressed={option === host}
              onClick={() => {
                if (option === host) return;
                setHost(option);
                replay();
              }}
            >
              {option.name}
            </button>
          ))}
        </div>
        <div className="integration-controls" role="group" aria-label="Onboarding playback">
          <button
            type="button"
            onClick={togglePlayback}
            disabled={prefersReducedMotion && finished}
          >
            {playing && !finished && !prefersReducedMotion ? 'Pause' : 'Play'}
          </button>
          <button type="button" onClick={replay}>
            Replay
          </button>
        </div>
      </div>

      <div className="integration-meta">
        <p>Planned onboarding with synthetic host configurations</p>
        <p className="integration-stage" role="status">
          {stageAt(displayedTime)}
        </p>
      </div>

      <div ref={demoRef} className="integration-workbench">
        <Terminal
          host={host}
          elapsed={displayedTime}
          running={running}
          onCopy={() => void copy(INSTALL_COMMAND, 'Install command copied.')}
        />
        <ConfigPreview
          key={host.name}
          host={host}
          elapsed={displayedTime}
          onCopy={(json) => void copy(json, 'Example JSON copied.')}
        />
      </div>

      <figcaption className="integration-caption">
        <span>Host examples show intended compatibility. The terminal is a simulation.</span>
        <span role="status">{copyStatus}</span>
      </figcaption>
    </figure>
  );
}
