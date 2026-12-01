import { useEffect, useId, useRef, useState } from 'react';
import { useViewportMotion } from '@/hooks/useViewportMotion';
import { CLOAKING_DURATION, createGlyphScene } from './glyphMotion';
import { DEMO_FIELDS, SOURCE_TOOL } from './securityDemo';

export function SecurityVisualization() {
  const stageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const sceneRef = useRef<ReturnType<typeof createGlyphScene>>(null);
  const elapsedRef = useRef(0);
  const descriptionsId = useId();
  const { isAnimating, prefersReducedMotion } = useViewportMotion(stageRef);
  const [selectedName, setSelectedName] = useState('patient');
  const [replays, setReplays] = useState(0);
  const inspected = DEMO_FIELDS.find((field) => field.name === selectedName);

  useEffect(() => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    if (!stage || !canvas) return;

    const scene = createGlyphScene(stage, canvas);
    if (!scene) return;
    sceneRef.current = scene;

    const resize = () => {
      scene.measure();
      scene.draw(elapsedRef.current);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(stage);
    resize();
    void document.fonts.ready.then(() => {
      if (sceneRef.current === scene) resize();
    });

    return () => {
      sceneRef.current = null;
      observer.disconnect();
    };
  }, []);

  useEffect(() => {
    const scene = sceneRef.current;

    if (!scene) return;

    if (prefersReducedMotion) {
      elapsedRef.current = CLOAKING_DURATION;
      scene.draw(CLOAKING_DURATION);
      return;
    }

    if (!isAnimating || elapsedRef.current === CLOAKING_DURATION) return;

    let lastTime: number | undefined;
    let frame = 0;
    const tick = (now: number) => {
      const delta = lastTime === undefined ? 0 : Math.min(64, now - lastTime);
      lastTime = now;
      const elapsed = Math.min(CLOAKING_DURATION, elapsedRef.current + delta);
      elapsedRef.current = elapsed;
      scene.draw(elapsed);
      if (elapsed < CLOAKING_DURATION) {
        frame = window.requestAnimationFrame(tick);
      }
    };

    frame = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(frame);
  }, [isAnimating, prefersReducedMotion, replays]);

  const replay = () => {
    elapsedRef.current = 0;
    sceneRef.current?.draw(0);
    setReplays((previous) => previous + 1);
  };

  return (
    <figure className="security-visualization" aria-label="Payload cloaking demo">
      <div ref={stageRef} className="security-payload">
        {(['local', 'host'] as const).map((side) => (
          <div key={side} className={'security-' + side}>
            <div className="security-record-header">
              <h3 className="security-record-heading">
                {side === 'local' ? 'Local payload' : 'Agent-visible payload'}
              </h3>
              {side === 'host' && !prefersReducedMotion ? (
                <button
                  type="button"
                  className="security-replay"
                  aria-label="Replay cloaking animation"
                  onClick={replay}
                >
                  Replay
                </button>
              ) : null}
            </div>
            <dl className="security-record">
              {DEMO_FIELDS.map((field) => {
                const isLocal = side === 'local';
                const value = isLocal ? field.value : (field.handle ?? field.value);
                const descriptionId = [descriptionsId, side, field.name].join('-');
                const inspect = () => setSelectedName(field.name);
                return (
                  <div key={field.name} className="security-field">
                    <dt>{field.name}</dt>
                    <dd>
                      <button
                        type="button"
                        className="security-field-button"
                        aria-label={
                          field.name + ' in ' + (isLocal ? 'local' : 'agent-visible') + ' payload'
                        }
                        aria-describedby={descriptionId}
                        data-selected={selectedName === field.name}
                        onFocus={inspect}
                        onPointerEnter={inspect}
                        onClick={inspect}
                      >
                        <span
                          data-cloak-origin={isLocal ? '' : undefined}
                          data-cloak-destination={isLocal ? undefined : ''}
                          data-handle={!isLocal && field.handle ? '' : undefined}
                        >
                          {value}
                        </span>
                      </button>
                      <span id={descriptionId} hidden>
                        {value}. {field.handle ? 'Confidential' : 'Public'}. Untrusted. Source:{' '}
                        {SOURCE_TOOL}.
                      </span>
                    </dd>
                  </div>
                );
              })}
            </dl>
          </div>
        ))}
        <canvas ref={canvasRef} className="security-glyphs" aria-hidden="true" />
      </div>

      <div className="security-payload-caption">
        <div className="security-inspector">
          <p className="security-inspected-field">{selectedName}</p>
          <dl aria-label={'Classification for ' + selectedName}>
            <div>
              <dt>Confidentiality</dt>
              <dd>{inspected?.handle ? 'Confidential' : 'Public'}</dd>
            </div>
            <div>
              <dt>Integrity</dt>
              <dd className="security-taint-text">Untrusted</dd>
            </div>
            <div>
              <dt>Provenance</dt>
              <dd>{SOURCE_TOOL}</dd>
            </div>
          </dl>
        </div>
        <p className="security-scope">
          Handles pseudonymize identifiers for this session. Originals stay local and analytical
          values pass through intact.
        </p>
      </div>
    </figure>
  );
}
