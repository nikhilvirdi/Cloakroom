import { DEMO_FIELDS } from './securityDemo';

export const CLOAKING_DURATION = 4350;

const RAW_HOLD = 780;
const FIELD_STAGGER = 235;
const GLYPH_TRAVEL = 2520;
const GLYPH_STAGGER = 185;
const ANALYTICAL_START = 2610;
const ANALYTICAL_TRAVEL = 1180;
const SCRAMBLE_GLYPHS = '#X@=0+8%*/:<>$';

interface TextRun {
  readonly element: HTMLElement;
  readonly text: string;
  readonly x: number;
  readonly y: number;
  readonly font: string;
  readonly advances: readonly number[];
}

interface Glyph {
  readonly source: string;
  readonly target: string;
  readonly fromX: number;
  readonly toX: number;
  readonly spreadX: number;
  readonly spreadY: number;
  readonly delay: number;
  readonly rotation: number;
  readonly seed: number;
}

interface FieldMotion {
  readonly origin: TextRun;
  readonly destination: TextRun;
  readonly start: number;
  readonly end: number;
  readonly glyphs: readonly Glyph[];
}

const clamp = (value: number) => Math.min(1, Math.max(0, value));
const mix = (from: number, to: number, t: number) => from + (to - from) * t;
const smooth = (t: number) => t * t * (3 - 2 * t);

function sample(seed: number) {
  const value = Math.sin(seed * 127.1) * 43758.5453;
  return value - Math.floor(value);
}

function measureRun(
  ctx: CanvasRenderingContext2D,
  element: HTMLElement,
  canvas: DOMRect,
  text: string,
): TextRun {
  const box = element.getBoundingClientRect();
  const style = getComputedStyle(element);
  const font = [style.fontWeight, style.fontSize, style.fontFamily].join(' ');
  ctx.font = font;
  return {
    element,
    text,
    x: box.left - canvas.left,
    y: box.top + box.height / 2 - canvas.top,
    font,
    advances: Array.from(text, (_, index) => ctx.measureText(text.slice(0, index)).width),
  };
}

function planGlyphs(origin: TextRun, destination: TextRun, field: number): Glyph[] {
  const across = destination.x - origin.x > 160;
  const slots = Array.from(destination.text, (_, index) => index);
  slots.sort((a, b) => sample(a + field * 11) - sample(b + field * 11));

  return Array.from(
    { length: Math.max(origin.text.length, destination.text.length) },
    (_, index) => {
      const seed = (field + 1) * 61 + (index + 1) * 7;
      const slot = slots[index];
      const target = slot !== undefined ? (destination.text[slot] ?? '') : '';
      return {
        source: origin.text[index] ?? '',
        target,
        fromX: origin.x + (origin.advances[index] ?? origin.advances.at(-1) ?? 0),
        toX:
          destination.x +
          (slot === undefined ? sample(seed + 8) * 94 - 18 : (destination.advances[slot] ?? 0)),
        spreadX: (sample(seed + 1) - 0.5) * (across ? 280 : 168),
        spreadY: (sample(seed + 2) - 0.5) * (across ? 260 : 182),
        delay: sample(seed + 3) * GLYPH_STAGGER,
        rotation: (sample(seed + 4) - 0.5) * 1.15,
        seed,
      };
    },
  );
}

function drawGlyphs(
  ctx: CanvasRenderingContext2D,
  field: FieldMotion,
  elapsed: number,
  width: number,
  height: number,
) {
  ctx.font = field.origin.font;

  for (const glyph of field.glyphs) {
    const t = clamp((elapsed - field.start - glyph.delay) / GLYPH_TRAVEL);
    const spread = Math.sin(t * Math.PI);
    const travel = smooth(t);
    const noise = Math.sin(t * 8 + glyph.seed);
    const x = mix(glyph.fromX, glyph.toX, travel) + spread * (glyph.spreadX + noise * 11);
    const y =
      mix(field.origin.y, field.destination.y, travel) + spread * (glyph.spreadY + noise * 16);
    const glyphFrame = Math.floor(t * 18);
    const scrambled = SCRAMBLE_GLYPHS[(glyph.seed + glyphFrame) % SCRAMBLE_GLYPHS.length] ?? '#';
    const character = t >= 0.72 ? glyph.target : t < 0.22 ? glyph.source : scrambled;
    const enter = glyph.source ? 1 : clamp(t * 6);
    const exit = glyph.target ? 1 : clamp((0.73 - t) * 7);

    if (!character || enter * exit < 0.02) continue;

    ctx.save();
    ctx.translate(Math.min(width - 13, Math.max(1, x)), Math.min(height - 13, Math.max(13, y)));
    ctx.rotate(spread * glyph.rotation);
    const scale = 1 + spread * (0.15 + sample(glyph.seed + 5) * 0.55);
    ctx.scale(scale, scale);
    ctx.globalAlpha = enter * exit * (1 - spread * sample(glyph.seed + 6) * 0.48);
    ctx.fillStyle = t >= 0.72 ? '#dceeff' : t < 0.22 ? '#e4e4e7' : '#a1a1aa';
    ctx.fillText(character, 0, 0);
    ctx.restore();
  }
}

function drawAnalyticalValue(ctx: CanvasRenderingContext2D, field: FieldMotion, elapsed: number) {
  const t = clamp((elapsed - field.start) / ANALYTICAL_TRAVEL);
  ctx.save();
  ctx.globalAlpha = Math.min(1, t * 7, (1 - t) * 8);
  ctx.font = field.origin.font;
  ctx.fillStyle = '#d4d4d8';
  ctx.fillText(
    field.origin.text,
    mix(field.origin.x, field.destination.x, smooth(t)),
    mix(field.origin.y, field.destination.y, smooth(t)),
  );
  ctx.restore();
}

function setMoving(element: HTMLElement, moving: boolean) {
  if (element.hasAttribute('data-moving') !== moving) {
    element.toggleAttribute('data-moving', moving);
  }
}

export function createGlyphScene(stage: HTMLElement, canvas: HTMLCanvasElement) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;

  const origins = Array.from(stage.querySelectorAll<HTMLElement>('[data-cloak-origin]'));
  const destinations = Array.from(stage.querySelectorAll<HTMLElement>('[data-cloak-destination]'));
  let fields: FieldMotion[] = [];
  let width = 0;
  let height = 0;

  return {
    measure() {
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;

      width = rect.width;
      height = rect.height;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.textBaseline = 'middle';

      fields = DEMO_FIELDS.flatMap((field, index) => {
        const from = origins[index];
        const to = destinations[index];
        if (!from || !to) return [];
        const origin = measureRun(ctx, from, rect, field.value);
        const destination = measureRun(ctx, to, rect, field.handle ?? field.value);
        const start = field.handle
          ? RAW_HOLD + index * FIELD_STAGGER
          : ANALYTICAL_START + (index - 3) * FIELD_STAGGER;
        return [
          {
            origin,
            destination,
            start,
            end: start + (field.handle ? GLYPH_TRAVEL + GLYPH_STAGGER : ANALYTICAL_TRAVEL),
            glyphs: field.handle ? planGlyphs(origin, destination, index) : [],
          },
        ];
      });
    },
    draw(elapsed: number) {
      ctx.clearRect(0, 0, width, height);
      for (const field of fields) {
        const inTransit = elapsed >= field.start && elapsed < field.end;
        setMoving(field.origin.element, inTransit && field.glyphs.length > 0);
        setMoving(field.destination.element, elapsed < field.end);

        if (!inTransit) continue;
        if (field.glyphs.length) {
          drawGlyphs(ctx, field, elapsed, width, height);
        } else {
          drawAnalyticalValue(ctx, field, elapsed);
        }
      }
    },
  };
}
