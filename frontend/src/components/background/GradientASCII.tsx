'use client';

import type { HTMLAttributes } from 'react';
import { useEffect, useRef, useState } from 'react';
import './GradientASCII.css';

const MAX_COLORS = 8;
const MAX_CLICKS = 4;
const MAX_TRAIL = 24;
const MAX_KEYWORDS = 8;
const MAX_KEYWORD_LEN = 10;
const CLICK_LIFE = 1.2;
const TRAIL_LIFE = 0.7;
const TRAIL_STEP = 0.015;
const INTRO_SECONDS = 2.4;
const ATLAS_CELL_W = 60;
const ATLAS_CELL_H = 100;
const ATLAS_COLUMNS = 16;
const FONT_SCALE = 0.78;
const DEFAULT_COLORS = ['#1e3fd8', '#f6f8ff', '#a5d8ff', '#38bdf8'] as const;
const DEFAULT_CHARACTERS = ' =+xX0S8#@';
const EXTENDED_POOL = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ.:;-_=+*#%&@$<>/\\|~^?!()[]{}';
const CLOAKROOM_KEYWORDS = [
  'KERNEL',
  'CLOAK',
  'VAULT',
  'MCP',
  'POLICY',
  'ROLLBACK',
  'WAL',
  'TAINT',
  'CIPHER',
  'HYDRATE',
  'SNAPSHOT',
  'TRUST',
  'HASH',
  'SESSION',
  'EXECUTE',
] as const;

const DEFAULT_FONT = '"Geist Variable", "Geist", sans-serif';

const SHAPES = { horizon: 0, pinch: 1, rise: 2, eclipse: 3, waves: 4 } as const;
const CLICK_EFFECTS = { none: 0, wave: 1, burst: 2 } as const;

export type GradientASCIIShape = keyof typeof SHAPES;
export type GradientASCIIClickEffect = keyof typeof CLICK_EFFECTS;

export interface GradientASCIIProps extends HTMLAttributes<HTMLDivElement> {
  readonly colors?: readonly string[];
  readonly shape?: GradientASCIIShape;
  readonly characters?: string;
  readonly cellSize?: number;
  readonly density?: number;
  readonly glyphOpacity?: number;
  readonly glow?: number;
  readonly depthOfField?: number;
  readonly flicker?: number;
  readonly softness?: number;
  readonly scale?: number;
  readonly flow?: number;
  readonly speed?: number;
  readonly gradientOpacity?: number;
  readonly grain?: number;
  readonly variation?: number;
  readonly mouseInteraction?: boolean;
  readonly scrambleRadius?: number;
  readonly clickEffect?: GradientASCIIClickEffect;
  readonly intro?: boolean;
  readonly lightMode?: boolean;
  readonly fontFamily?: string;
  readonly dpr?: number;
}

interface NormalizedSettings {
  readonly colors: readonly string[];
  readonly shape: number;
  readonly characters: string;
  readonly cellSize: number;
  readonly density: number;
  readonly glyphOpacity: number;
  readonly glow: number;
  readonly depthOfField: number;
  readonly flicker: number;
  readonly softness: number;
  readonly scale: number;
  readonly flow: number;
  readonly speed: number;
  readonly gradientOpacity: number;
  readonly grain: number;
  readonly variation: number;
  readonly mouseInteraction: boolean;
  readonly scrambleRadius: number;
  readonly clickEffect: number;
  readonly intro: boolean;
  readonly lightMode: boolean;
  readonly fontFamily: string;
  readonly dpr: number | undefined;
}

interface ShaderProgram {
  readonly program: WebGLProgram;
  readonly uniforms: Record<string, WebGLUniformLocation | null>;
}

interface RenderTarget {
  readonly textures: WebGLTexture[];
  readonly framebuffer: WebGLFramebuffer;
  width: number;
  height: number;
}

interface GlyphAtlas {
  readonly texture: WebGLTexture;
  readonly count: number;
  readonly rampCount: number;
  readonly grid: readonly [number, number];
  readonly indexMap: ReadonlyMap<string, number>;
}

interface TrailPoint {
  readonly x: number;
  readonly y: number;
  age: number;
}

interface ClickPoint {
  readonly x: number;
  readonly y: number;
  age: number;
}

interface KeywordInstance {
  readonly word: string;
  readonly col: number;
  readonly topRow: number;
  age: number;
  readonly emergeSec: number;
  readonly holdSec: number;
  readonly dissolveSec: number;
  readonly lockOrder: readonly number[];
  readonly unlockOrder: readonly number[];
}

type RgbTriple = readonly [number, number, number];
type LabTriple = readonly [number, number, number];

const VERTEX = `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
  vUv = p;
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

const COMMON = `
float hash12(vec2 p) {
  vec3 q = fract(vec3(p.xyx) * 0.1031);
  q += dot(q, q.yzx + 33.33);
  return fract((q.x + q.y) * q.z);
}
`;

const FIELD = `#version 300 es
precision highp float;
precision highp int;
uniform float uAspect;
uniform float uTime;
uniform int uShape;
uniform vec3 uRamp[8];
uniform int uCount;
uniform float uScale;
uniform float uSoftness;
uniform float uFlow;
uniform vec2 uSeed;
uniform vec4 uTrail[24];
uniform float uRadius;
uniform vec4 uClicks[4];
uniform int uClickEffect;
uniform float uIntro;
uniform float uFrame;
in vec2 vUv;
layout(location = 0) out vec4 outColor;
layout(location = 1) out vec4 outAux;
${COMMON}
vec2 hash22(vec2 p) {
  vec3 q = fract(vec3(p.xyx) * vec3(0.1031, 0.103, 0.0973));
  q += dot(q, q.yzx + 33.33);
  return fract((q.xx + q.yz) * q.zy) * 2.0 - 1.0;
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = dot(hash22(i), f);
  float b = dot(hash22(i + vec2(1.0, 0.0)), f - vec2(1.0, 0.0));
  float c = dot(hash22(i + vec2(0.0, 1.0)), f - vec2(0.0, 1.0));
  float d = dot(hash22(i + vec2(1.0, 1.0)), f - vec2(1.0, 1.0));
  return 0.5 + 0.5 * mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

vec3 labToRgb(vec3 lab) {
  float l = lab.x + 0.3963377774 * lab.y + 0.2158037573 * lab.z;
  float m = lab.x - 0.1055613458 * lab.y - 0.0638541728 * lab.z;
  float s = lab.x - 0.0894841775 * lab.y - 1.2914855480 * lab.z;
  l = l * l * l;
  m = m * m * m;
  s = s * s * s;
  return vec3(
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
  );
}

vec3 encode(vec3 c) {
  c = clamp(c, 0.0, 1.0);
  return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c));
}

vec3 horizon(vec2 p, float time, out float order) {
  float span = 0.5 * max(uAspect, 1.0);
  float x = p.x / span;
  float arch = -0.17 - 0.2 * x * x + 0.02 * sin(time * 0.6);
  float soft = mix(0.05, 0.22, uSoftness);
  float edge = p.y - arch;
  float rim = 0.38 * smoothstep(-soft, 0.42, edge);
  vec2 sun = vec2(0.08 * sin(time * 0.31) * span, 0.58);
  float spread = length((p - sun) / vec2(0.95 * span, 0.75));
  float sky = mix(0.55, 1.0, smoothstep(0.2, 0.95, spread));
  order = clamp(edge * 1.3, 0.0, 1.0);
  return vec3(rim, sky, smoothstep(0.18, 0.62, edge));
}

vec3 pinch(vec2 p, float time, out float order) {
  float span = 0.5 * max(uAspect, 0.75);
  float x = p.x / span;
  float sway = 0.02 * sin(x * 1.7 + time * 0.55);
  float breathe = 1.0 + 0.06 * sin(time * 0.8);
  float width = (0.13 + 0.22 * x * x) * breathe * mix(0.85, 1.2, uSoftness);
  float y = abs(p.y - sway) / width;
  float t = exp(-pow(y, 2.2)) * (0.42 + 0.58 * exp(-x * x * 1.8));
  order = clamp(abs(p.y - sway) * 2.4 + abs(x) * 0.3, 0.0, 1.0);
  return vec3(t, t, 0.0);
}

vec3 rise(vec2 p, float time, out float order) {
  float wide = max(uAspect, 0.9);
  vec2 center = vec2(0.05 * sin(time * 0.45) * wide, -0.7);
  vec2 radius = vec2(0.82 * wide, 0.64 * (1.0 + 0.04 * sin(time * 0.8)));
  float d = length((p - center) / radius);
  float soft = mix(0.6, 1.15, uSoftness);
  float t = clamp(pow(clamp(1.0 - d, 0.0, 1.0), soft) * 1.35, 0.0, 1.0);
  order = clamp((d - 0.2) * 1.3, 0.0, 1.0);
  return vec3(t, t, 0.0);
}

vec3 eclipse(vec2 p, float time, out float order) {
  float fit = min(1.0, uAspect * 1.25);
  float r = 0.23 * fit * (1.0 + 0.015 * sin(time * 0.9));
  float angle = atan(p.y, p.x);
  float rays = noise(vec2(cos(angle), sin(angle)) * 2.2 + time * 0.08) * 0.8 + 0.6;
  float d = length(p) - r;
  float reach = mix(0.07, 0.15, uSoftness) * rays * fit;
  float t = smoothstep(-0.006, 0.006 + 0.02 * uSoftness, d) * exp(-max(d, 0.0) / reach);
  order = clamp(d * 2.0, 0.0, 1.0);
  return vec3(t, t, 0.0);
}

vec3 waves(vec2 p, float time, out float order) {
  float x = p.x / max(0.5 * uAspect, 0.4);
  float intensity = 0.0;

  for (int i = 0; i < 4; i++) {
    float band = float(i);
    float phase = x * 3.7 - time * (0.92 + band * 0.08) + band * 0.52;
    float center = 0.125 * (band - 1.5) + 0.145 * sin(phase)
      + 0.055 * sin(x * 7.5 + time * 0.65 + band * 1.17);
    float width = 0.061 + 0.019 * cos(x * 3.2 + time * 0.74 + band);
    float distance = abs(p.y - center) / width;
    float crest = 0.75 + 0.23 * sin(phase * 0.68 + band * 1.25);
    float ribbon = crest * (1.0 - smoothstep(0.03, 1.25, distance));
    float shoulder = 0.27 * (1.0 - smoothstep(0.0, 2.1, distance));
    intensity = max(intensity, ribbon + shoulder);
  }

  order = clamp(abs(p.y) * 1.5, 0.0, 1.0);
  float t = clamp(intensity, 0.0, 1.0);
  return vec3(t, t, 0.0);
}

vec4 tone(float t) {
  float x = smoothstep(0.3, 1.0, t) * float(uCount - 1);
  int index = int(floor(x));
  return vec4(mix(uRamp[index], uRamp[min(index + 1, uCount - 1)], fract(x)), smoothstep(0.0, 0.38, t));
}

void main() {
  vec2 p = (vUv - 0.5) * vec2(uAspect, 1.0);
  float time = uTime;
  vec2 q = p / uScale;
  vec2 warp = vec2(
    noise(q * 1.6 + uSeed + vec2(0.0, time * 0.3)),
    noise(q * 1.6 + uSeed.yx + vec2(4.3, -time * 0.24))
  ) - 0.5;
  q += warp * uFlow * (uShape == 3 ? 0.04 : 0.18);
  float order = 0.0;
  vec3 shape;
  if (uShape == 0) shape = horizon(q, time, order);
  else if (uShape == 1) shape = pinch(q, time, order);
  else if (uShape == 2) shape = rise(q, time, order);
  else if (uShape == 3) shape = eclipse(q, time, order);
  else shape = waves(q, time, order);

  float reveal = clamp((uIntro * 1.45 - order) / 0.45, 0.0, 1.0);
  reveal = reveal * reveal * (3.0 - 2.0 * reveal);

  float scramble = 0.0;
  for (int i = 0; i < 24; i++) {
    vec4 point = uTrail[i];
    if (point.z <= 0.0) continue;
    vec2 d = p - point.xy;
    scramble = max(scramble, point.z * exp(-dot(d, d) / (uRadius * uRadius)));
  }
  for (int i = 0; i < 4; i++) {
    vec4 c = uClicks[i];
    if (c.w <= 0.0) continue;
    float d = length(p - c.xy);
    if (uClickEffect == 1) {
      scramble = max(scramble, exp(-pow((d - c.z * 0.75) / 0.06, 2.0)) * c.w);
    } else if (uClickEffect == 2) {
      float size = 0.08 + 0.22 * (1.0 - exp(-c.z * 5.0));
      scramble = max(scramble, (1.0 - smoothstep(size * 0.6, size, d)) * c.w);
    }
  }
  vec2 t = clamp(shape.xy * mix(0.7, 1.0, reveal), 0.0, 1.0);
  vec4 mixed = mix(tone(t.x), tone(t.y), shape.z);
  vec3 color = encode(labToRgb(mixed.rgb));
  float alpha = mixed.a * reveal;
  float dither = (hash12(gl_FragCoord.xy + uFrame * 13.7) - 0.5) / 255.0;
  outColor = clamp(vec4(color * alpha + dither, alpha + dither), 0.0, 1.0);
  outAux = vec4(reveal, scramble, 0.0, 1.0);
}`;

const GLYPHS = `
uniform sampler2D uField;
uniform sampler2D uAux;
uniform sampler2D uAtlas;
uniform sampler2D uKeywordTex;
uniform vec4 uKeywordRects[8];
uniform vec2 uResolution;
uniform vec2 uCell;
uniform vec2 uOffset;
uniform vec2 uAtlasGrid;
uniform float uCount;
uniform float uRampCount;
uniform float uDensity;
uniform float uOpacity;
uniform float uFlicker;
uniform float uDepth;
uniform float uGlyphTime;
uniform float uSeedValue;
uniform float uLight;
uniform float uReduced;
${COMMON}
float sampleGlyph(float index, vec2 local, vec2 coord, float soft) {
  float column = mod(index, uAtlasGrid.x);
  float row = floor(index / uAtlasGrid.x);
  vec2 atlasUv = vec2((column + local.x) / uAtlasGrid.x, (row + 1.0 - local.y) / uAtlasGrid.y);
  vec2 continuous = coord / uAtlasGrid;
  float scale = exp2(soft);
  return textureGrad(uAtlas, atlasUv, dFdx(continuous) * scale, dFdy(continuous) * scale).a;
}

vec4 glyphAt(vec2 px) {
  vec2 coord = (px - uOffset) / uCell;
  vec2 cell = floor(coord);
  vec2 local = coord - cell;
  vec2 uv = clamp(((cell + 0.5) * uCell + uOffset) / uResolution, vec2(0.0), vec2(1.0));
  vec4 field = texture(uField, uv);
  vec4 aux = texture(uAux, uv);
  vec3 visible = uLight > 0.5 ? field.rgb + (1.0 - field.a) : field.rgb;
  float luma = dot(visible, vec3(0.2126, 0.7152, 0.0722));
  float value = uLight > 0.5 ? clamp((1.0 - luma) * 1.5, 0.0, 1.0) : luma;

  // Independent asynchronous timing seeds per cell (prevents lockstep grid updates)
  float pick = hash12(cell + uSeedValue * 7.31);
  float level = hash12(cell * 1.73 + 4.1 + uSeedValue);
  float rateSeed = hash12(cell * 4.19 + 11.7 + uSeedValue * 3.1);
  float phaseSeed = hash12(cell * 2.87 + 5.3 + uSeedValue * 1.9);

  float interval = mix(0.2, 1.45, rateSeed * rateSeed);
  float cellClock = uGlyphTime * (0.75 + uFlicker * 1.75) + phaseSeed * 43.0;
  float localTick = uReduced > 0.5 ? floor(phaseSeed * 43.0) : floor(cellClock / interval);
  float tickFrac = uReduced > 0.5 ? 1.0 : fract(cellClock / interval);
  float switchFlash = uReduced > 0.5 ? 0.0 : exp(-tickFrac * 5.0) * 0.24;

  float tone = clamp(pow(value, 0.75) + (level - 0.5) * 0.12, 0.0, 1.0);
  float randChar = hash12(cell * 2.31 + vec2(localTick * 17.7, localTick * 9.13));
  float randPool = hash12(cell * 3.17 + vec2(localTick * 11.3, rateSeed * 29.0));

  float rampCount = max(1.0, uRampCount);
  float rampIndex = floor(clamp(tone + (randPool - 0.5) * 0.25, 0.0, 1.0) * (rampCount - 1.0) + 0.5);
  float poolSize = max(1.0, uCount - rampCount);
  float poolIndex = rampCount + floor(randChar * poolSize);
  float usePool = step(0.16 - tone * 0.08, randPool);
  float index = mix(rampIndex, poolIndex, clamp(usePool, 0.0, 1.0));

  // Embedded vertical Cloakroom keywords emerging and dissolving naturally in the grid
  float kwLock = 0.0;
  for (int k = 0; k < 8; k++) {
    vec4 rect = uKeywordRects[k];
    if (rect.w < 0.5) continue;
    if (abs(cell.x - rect.x) < 0.25) {
      float dy = rect.y - cell.y;
      if (dy >= -0.25 && dy < rect.z - 0.25) {
        int pos = clamp(int(floor(dy + 0.5)), 0, 9);
        vec4 kw = texelFetch(uKeywordTex, ivec2(pos, k), 0);
        float targetIndex = floor(kw.r * 255.0 + 0.5);
        float lock = kw.g;
        if (lock > 0.02) {
          kwLock = max(kwLock, lock);
          float settleGate = step(
            hash12(cell * 5.31 + floor(uGlyphTime * 16.0) * 3.17),
            smoothstep(0.05, 0.86, lock)
          );
          if (lock >= 0.86 || settleGate > 0.5) {
            index = targetIndex;
          }
        }
      }
    }
  }

  float decode = max(aux.g, 1.0 - aux.r);
  if (decode > 0.02) {
    float frame = floor(uGlyphTime * 20.0);
    if (hash12(cell * 3.7 + frame * 5.3) < decode * 1.25 && (kwLock < 0.2 || decode > 0.24)) {
      index = 1.0 + floor(hash12(cell + frame * 1.37) * (uCount - 1.0));
    }
  }

  float breath = hash12(cell * 1.37 + floor(localTick * 0.25) * 7.1 + uSeedValue * 2.3);
  float basePresent = step(mix(pick, breath, 0.28), uDensity * mix(1.0, 0.34 + tone * 1.08, 0.55));
  float present = max(basePresent, step(0.2, kwLock));
  float cutoff = smoothstep(0.03, 0.1, value);
  float focus = step(hash12(cell * 0.71 + 9.2 + uSeedValue), uDepth);
  float coverage = sampleGlyph(index, local, coord, focus * 1.2);
  float cellGain = mix(1.0, 0.38 + 0.62 * level, 0.55) + switchFlash * 0.35;
  float alpha = uOpacity * present * cutoff * coverage * mix(cellGain, 1.08, kwLock * 0.82) * (1.0 - focus * 0.5);

  if (uLight < 0.5) {
    vec3 baseLight = field.rgb * 0.55 + vec3(0.03) * field.a;
    vec3 keywordTint = mix(field.rgb * 0.92 + vec3(0.14), vec3(0.95, 0.98, 1.0), 0.28) * field.a;
    vec3 light = mix(baseLight, keywordTint, kwLock * 0.62);
    return vec4(light * alpha, mix(0.6, 0.8, kwLock) * field.a * alpha);
  }
  vec3 ink = visible * 0.8;
  return vec4(ink * alpha, alpha);
}
`;

const HALO = `#version 300 es
precision highp float;
uniform float uDownscale;
in vec2 vUv;
out vec4 outColor;
${GLYPHS}
void main() {
  outColor = glyphAt(gl_FragCoord.xy * uDownscale);
}`;

const BLUR = `#version 300 es
precision highp float;
uniform sampler2D uSource;
uniform vec2 uStep;
in vec2 vUv;
out vec4 outColor;
void main() {
  vec4 sum = texture(uSource, vUv) * 0.2270270270;
  sum += texture(uSource, vUv + uStep * 1.3846153846) * 0.3162162162;
  sum += texture(uSource, vUv - uStep * 1.3846153846) * 0.3162162162;
  sum += texture(uSource, vUv + uStep * 3.2307692308) * 0.0702702703;
  sum += texture(uSource, vUv - uStep * 3.2307692308) * 0.0702702703;
  outColor = sum;
}`;

const COMPOSITE = `#version 300 es
precision highp float;
uniform sampler2D uHalo;
uniform float uGlow;
uniform float uGradient;
uniform float uGrain;
uniform float uFrame;
in vec2 vUv;
out vec4 outColor;
${GLYPHS}
void main() {
  vec4 base = texture(uField, vUv) * uGradient;
  vec4 glyph = glyphAt(gl_FragCoord.xy);
  vec4 halo = texture(uHalo, vUv) * uGlow;
  vec4 color;
  if (uLight < 0.5) {
    color = base + glyph + halo;
  } else {
    color = glyph + base * (1.0 - glyph.a);
    color += halo * 0.6 * (1.0 - color.a);
  }
  float grain = (hash12(gl_FragCoord.xy + uFrame * vec2(17.0, 59.0)) + hash12(gl_FragCoord.xy * 1.31 + uFrame * 7.0) - 1.0) * uGrain;
  float body = clamp(color.a, 0.0, 1.0);
  color.rgb += grain * (0.25 + body) * 0.5;
  color.a = clamp(color.a, 0.0, 1.0);
  color.rgb = clamp(color.rgb, 0.0, color.a);
  outColor = color;
}`;

const clamp = (value: number, min: number, max: number): number =>
  Math.min(max, Math.max(min, value));

const toLinear = (value: number): number =>
  value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;

const toLab = ([r, g, b]: RgbTriple): LabTriple => {
  const lr = toLinear(r);
  const lg = toLinear(g);
  const lb = toLinear(b);
  const l = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb);
  const m = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb);
  const s = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
};

const compile = (gl: WebGL2RenderingContext, type: number, source: string): WebGLShader | null => {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  return shader;
};

const link = (gl: WebGL2RenderingContext, fragmentSource: string): ShaderProgram | null => {
  const vertex = compile(gl, gl.VERTEX_SHADER, VERTEX);
  const fragment = compile(gl, gl.FRAGMENT_SHADER, fragmentSource);
  const program = gl.createProgram();
  if (!vertex || !fragment || !program) {
    if (vertex) gl.deleteShader(vertex);
    if (fragment) gl.deleteShader(fragment);
    if (program) gl.deleteProgram(program);
    return null;
  }
  gl.attachShader(program, vertex);
  gl.attachShader(program, fragment);
  gl.linkProgram(program);
  gl.deleteShader(vertex);
  gl.deleteShader(fragment);
  return { program, uniforms: {} };
};

const resolve = (gl: WebGL2RenderingContext, item: ShaderProgram): boolean => {
  if (!gl.getProgramParameter(item.program, gl.LINK_STATUS)) return false;
  const count = Number(gl.getProgramParameter(item.program, gl.ACTIVE_UNIFORMS) ?? 0);
  for (let i = 0; i < count; i++) {
    const info = gl.getActiveUniform(item.program, i);
    if (!info) continue;
    const name = info.name.replace(/\[0\]$/, '');
    item.uniforms[name] = gl.getUniformLocation(item.program, name);
  }
  return true;
};

const createTarget = (gl: WebGL2RenderingContext, count: number): RenderTarget | null => {
  const framebuffer = gl.createFramebuffer();
  if (!framebuffer) return null;
  const textures: WebGLTexture[] = [];
  for (let i = 0; i < count; i++) {
    const texture = gl.createTexture();
    if (!texture) {
      textures.forEach((created) => gl.deleteTexture(created));
      gl.deleteFramebuffer(framebuffer);
      return null;
    }
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    textures.push(texture);
  }
  return { textures, framebuffer, width: 0, height: 0 };
};

const sizeTarget = (
  gl: WebGL2RenderingContext,
  target: RenderTarget,
  width: number,
  height: number,
): void => {
  if (target.width === width && target.height === height) return;
  target.width = width;
  target.height = height;
  gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer);
  target.textures.forEach((texture, i) => {
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0 + i, gl.TEXTURE_2D, texture, 0);
  });
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
};

const buildAtlas = (
  gl: WebGL2RenderingContext,
  characters: string,
  fontFamily: string,
): GlyphAtlas | null => {
  const rampChars = [...new Set([...characters].filter((char) => char !== '\n' && char !== '\r'))];
  if (!rampChars.length) rampChars.push(' ');
  const seen = new Set(rampChars);
  const extendedChars: string[] = [];
  for (const ch of [...EXTENDED_POOL]) {
    if (!seen.has(ch)) {
      seen.add(ch);
      extendedChars.push(ch);
    }
  }
  // Ensure every letter from every Cloakroom keyword is always present in the atlas.
  for (const word of CLOAKROOM_KEYWORDS) {
    for (const ch of word) {
      if (!seen.has(ch)) {
        seen.add(ch);
        extendedChars.push(ch);
      }
    }
  }
  const list = [...rampChars, ...extendedChars].slice(0, 255);
  const rampCount = Math.min(rampChars.length, list.length);

  const indexMap = new Map<string, number>();
  list.forEach((ch, idx) => indexMap.set(ch, idx));

  const font = `300 ${Math.round(ATLAS_CELL_H * FONT_SCALE)}px ${fontFamily}`;
  const columns = Math.min(ATLAS_COLUMNS, list.length);
  const rows = Math.ceil(list.length / columns);
  const canvas = document.createElement('canvas');
  canvas.width = ATLAS_CELL_W * columns;
  canvas.height = ATLAS_CELL_H * rows;
  const context = canvas.getContext('2d');
  if (context) {
    context.font = font;
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    context.fillStyle = '#fff';
    list.forEach((char, index) => {
      const column = index % columns;
      const row = Math.floor(index / columns);
      context.fillText(
        char,
        column * ATLAS_CELL_W + ATLAS_CELL_W / 2,
        row * ATLAS_CELL_H + ATLAS_CELL_H / 2 + 3,
      );
    });
  }
  const texture = gl.createTexture();
  if (!texture) return null;
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, canvas);
  gl.generateMipmap(gl.TEXTURE_2D);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  return {
    texture,
    count: list.length,
    rampCount,
    grid: [columns, rows],
    indexMap,
  };
};

const createShuffledOrder = (length: number): number[] => {
  const arr = Array.from({ length }, (_, idx) => idx);
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    const tmp = arr[i];
    const swap = arr[j];
    if (tmp !== undefined && swap !== undefined) {
      arr[i] = swap;
      arr[j] = tmp;
    }
  }
  return arr;
};

const createKeywordTexture = (gl: WebGL2RenderingContext): WebGLTexture | null => {
  const tex = gl.createTexture();
  if (!tex) return null;
  const zero = new Uint8Array(MAX_KEYWORD_LEN * MAX_KEYWORDS * 4);
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texImage2D(
    gl.TEXTURE_2D,
    0,
    gl.RGBA8,
    MAX_KEYWORD_LEN,
    MAX_KEYWORDS,
    0,
    gl.RGBA,
    gl.UNSIGNED_BYTE,
    zero,
  );
  return tex;
};

export function GradientASCII({
  colors = DEFAULT_COLORS,
  shape = 'horizon',
  characters = DEFAULT_CHARACTERS,
  cellSize = 18,
  density = 0.8,
  glyphOpacity = 0.85,
  glow = 0.2,
  depthOfField = 0,
  flicker = 0.2,
  softness = 0.5,
  scale = 1,
  flow = 0.5,
  speed = 1,
  gradientOpacity = 0.9,
  grain = 0.08,
  variation = 0,
  mouseInteraction = true,
  scrambleRadius = 0.1,
  clickEffect = 'wave',
  intro = true,
  lightMode = false,
  fontFamily = DEFAULT_FONT,
  dpr,
  className = '',
  style,
  ...rest
}: GradientASCIIProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const wakeRef = useRef<(() => void) | null>(null);
  const [webglUnavailable, setWebglUnavailable] = useState(false);

  const palette = (Array.isArray(colors) && colors.length ? colors : DEFAULT_COLORS).slice(
    0,
    MAX_COLORS,
  );
  const firstColor = palette[0] ?? DEFAULT_COLORS[0];

  const settings: NormalizedSettings = {
    colors: palette.length > 1 ? palette : [firstColor, firstColor],
    shape: SHAPES[shape] ?? 0,
    characters: characters || DEFAULT_CHARACTERS,
    cellSize: clamp(cellSize, 6, 64),
    density: clamp(density, 0, 1),
    glyphOpacity: clamp(glyphOpacity, 0, 1),
    glow: clamp(glow, 0, 2),
    depthOfField: clamp(depthOfField, 0, 1),
    flicker: clamp(flicker, 0, 1),
    softness: clamp(softness, 0, 1),
    scale: clamp(scale, 0.4, 2.5),
    flow: clamp(flow, 0, 2),
    speed: Math.max(0, speed),
    gradientOpacity: clamp(gradientOpacity, 0, 1),
    grain: clamp(grain, 0, 0.4),
    variation: Math.max(0, variation),
    mouseInteraction,
    scrambleRadius: clamp(scrambleRadius, 0.02, 0.4),
    clickEffect: CLICK_EFFECTS[clickEffect] ?? 1,
    intro,
    lightMode,
    fontFamily: fontFamily || DEFAULT_FONT,
    dpr,
  };

  const settingsRef = useRef<NormalizedSettings>(settings);

  useEffect(() => {
    settingsRef.current = settings;
    wakeRef.current?.();
  });

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    const gl = canvas?.getContext('webgl2', {
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
      depth: false,
      stencil: false,
    });
    if (!container || !canvas || !gl) {
      setWebglUnavailable(true);
      return undefined;
    }

    const parallel = gl.getExtension('KHR_parallel_shader_compile') as {
      readonly COMPLETION_STATUS_KHR: number;
    } | null;

    const field = link(gl, FIELD);
    const halo = link(gl, HALO);
    const blur = link(gl, BLUR);
    const composite = link(gl, COMPOSITE);
    if (!field || !halo || !blur || !composite) {
      [field, halo, blur, composite].forEach((item) => {
        if (item) gl.deleteProgram(item.program);
      });
      setWebglUnavailable(true);
      return undefined;
    }

    const programs = [field, halo, blur, composite];
    if (!parallel && !programs.every((item) => resolve(gl, item))) {
      programs.forEach((item) => gl.deleteProgram(item.program));
      setWebglUnavailable(true);
      return undefined;
    }

    const vao = gl.createVertexArray();
    const fieldTarget = createTarget(gl, 2);
    const haloA = createTarget(gl, 1);
    const haloB = createTarget(gl, 1);
    const keywordTex = createKeywordTexture(gl);
    if (!vao || !fieldTarget || !haloA || !haloB || !keywordTex) {
      if (vao) gl.deleteVertexArray(vao);
      if (keywordTex) gl.deleteTexture(keywordTex);
      [fieldTarget, haloA, haloB].forEach((target) => {
        if (!target) return;
        target.textures.forEach((texture) => gl.deleteTexture(texture));
        gl.deleteFramebuffer(target.framebuffer);
      });
      programs.forEach((item) => gl.deleteProgram(item.program));
      setWebglUnavailable(true);
      return undefined;
    }

    const probe = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
    const colorCache = new Map<string, RgbTriple>();
    const parse = (value: string): RgbTriple => {
      const key = String(value);
      const cached = colorCache.get(key);
      if (cached) return cached;
      let rgb: RgbTriple = [0, 0, 0];
      if (probe) {
        probe.clearRect(0, 0, 1, 1);
        probe.fillStyle = '#000000';
        probe.fillStyle = key;
        probe.fillRect(0, 0, 1, 1);
        const [r = 0, g = 0, b = 0] = probe.getImageData(0, 0, 1, 1).data;
        rgb = [r / 255, g / 255, b / 255];
      }
      colorCache.set(key, rgb);
      return rgb;
    };

    const motionQuery = window.matchMedia?.('(prefers-reduced-motion: reduce)');
    let reduce = motionQuery?.matches ?? false;

    const view = { width: 1, height: 1, ratio: 1 };
    const ramp = new Float32Array(MAX_COLORS * 3);
    const clickData = new Float32Array(MAX_CLICKS * 4);
    const clicks: ClickPoint[] = [];
    const trailData = new Float32Array(MAX_TRAIL * 4);
    const trail: TrailPoint[] = [];

    const keywordSlots: (KeywordInstance | null)[] = Array.from(
      { length: MAX_KEYWORDS },
      () => null,
    );
    const keywordRectData = new Float32Array(MAX_KEYWORDS * 4);
    const keywordTexData = new Uint8Array(MAX_KEYWORD_LEN * MAX_KEYWORDS * 4);

    const pointer = { x: 0, y: 0, inside: false };
    let atlas: GlyphAtlas | null = null;
    let atlasKey = '';
    let paletteKey = '';
    let time = 0;
    let glyphTime = 0;
    let introClock = settingsRef.current.intro && !reduce ? 0 : 1;
    let spawnCooldown = 0.35;
    let frameSeed = 0;
    let grainClock = 0;
    let raf = 0;
    let last = 0;
    let visible = true;
    let disposed = false;
    let ready = !parallel;

    const gridDimensions = (): { readonly cols: number; readonly rows: number } => {
      const s = settingsRef.current;
      const cellH = s.cellSize * view.ratio;
      const cellW = cellH * (ATLAS_CELL_W / ATLAS_CELL_H);
      return {
        cols: Math.max(1, Math.ceil(canvas.width / cellW)),
        rows: Math.max(1, Math.ceil(canvas.height / cellH)),
      };
    };

    const spawnKeyword = (initialAge = 0): KeywordInstance | null => {
      const { cols, rows } = gridDimensions();
      if (cols < 10 || rows < 14) return null;

      const activeWords = new Set<string>();
      const occupiedCols = new Set<number>();
      for (const slot of keywordSlots) {
        if (!slot) continue;
        activeWords.add(slot.word);
        for (let dc = -3; dc <= 3; dc++) {
          occupiedCols.add(slot.col + dc);
        }
      }

      const candidates = CLOAKROOM_KEYWORDS.filter(
        (word) =>
          !activeWords.has(word) && word.length <= MAX_KEYWORD_LEN && word.length + 6 <= rows,
      );
      const wordPool =
        candidates.length > 0
          ? candidates
          : CLOAKROOM_KEYWORDS.filter((word) => word.length + 6 <= rows);
      const word = wordPool[Math.floor(Math.random() * wordPool.length)];
      if (!word) return null;

      const isWaves = settingsRef.current.shape === SHAPES.waves;
      // Waves span the center of the grid. The horizon puts its brightest rows above it.
      const upperBand = Math.floor(rows * (isWaves ? 0.78 : 1)) - 2;
      const lowerBand = Math.floor(rows * (isWaves ? 0.27 : 0.44));
      const minTopRow = Math.min(upperBand, lowerBand + word.length);
      const maxTopRow = Math.max(minTopRow, upperBand);
      const topRow = minTopRow + Math.floor(Math.random() * (maxTopRow - minTopRow + 1));

      let chosenCol = -1;
      const minCol = 2;
      const maxCol = Math.max(minCol, cols - 3);
      for (let attempt = 0; attempt < 20; attempt++) {
        const candidate = minCol + Math.floor(Math.random() * (maxCol - minCol + 1));
        if (!occupiedCols.has(candidate)) {
          chosenCol = candidate;
          break;
        }
      }
      if (chosenCol < 0) return null;

      return {
        word,
        col: chosenCol,
        topRow,
        age: initialAge,
        emergeSec: 0.65 + Math.random() * 0.75,
        holdSec: 1.7 + Math.random() * 2.5,
        dissolveSec: 0.7 + Math.random() * 0.85,
        lockOrder: createShuffledOrder(word.length),
        unlockOrder: createShuffledOrder(word.length),
      };
    };

    const seedReducedKeywords = () => {
      const { cols, rows } = gridDimensions();
      keywordSlots.fill(null);
      if (cols < 12 || rows < 14) return;
      const first: KeywordInstance = {
        word: 'KERNEL',
        col: clamp(Math.floor(cols * 0.28), 2, Math.max(2, cols - 3)),
        topRow: Math.min(rows - 2, Math.floor(rows * 0.74)),
        age: 1.2,
        emergeSec: 0.5,
        holdSec: 999,
        dissolveSec: 0.5,
        lockOrder: [0, 1, 2, 3, 4, 5],
        unlockOrder: [0, 1, 2, 3, 4, 5],
      };
      const second: KeywordInstance = {
        word: 'VAULT',
        col: clamp(Math.floor(cols * 0.71), 2, Math.max(2, cols - 3)),
        topRow: Math.min(rows - 2, Math.floor(rows * 0.64)),
        age: 1.2,
        emergeSec: 0.5,
        holdSec: 999,
        dissolveSec: 0.5,
        lockOrder: [0, 1, 2, 3, 4],
        unlockOrder: [0, 1, 2, 3, 4],
      };
      keywordSlots[0] = first;
      keywordSlots[1] = second;
    };

    const syncKeywords = (dt: number) => {
      if (!atlas) return;
      const { cols, rows } = gridDimensions();

      if (reduce) {
        if (!keywordSlots[0]) seedReducedKeywords();
      } else {
        const isWaves = settingsRef.current.shape === SHAPES.waves;
        const targetCount = isWaves
          ? clamp(Math.floor(cols / 42), 1, 3)
          : clamp(Math.floor(cols / 24), 2, 6);
        let activeCount = 0;

        for (let i = 0; i < MAX_KEYWORDS; i++) {
          const slot = keywordSlots[i];
          if (!slot) continue;
          const totalLife = slot.emergeSec + slot.holdSec + slot.dissolveSec;
          slot.age += dt;
          if (slot.age >= totalLife || slot.col >= cols - 1 || slot.topRow >= rows) {
            keywordSlots[i] = null;
          } else {
            activeCount++;
          }
        }

        spawnCooldown -= dt;
        if (activeCount < targetCount && spawnCooldown <= 0) {
          const freeIdx = keywordSlots.indexOf(null);
          if (freeIdx !== -1) {
            const created = spawnKeyword(0);
            if (created) {
              keywordSlots[freeIdx] = created;
              spawnCooldown = 0.45 + Math.random() * 1.45;
            } else {
              spawnCooldown = 0.4;
            }
          }
        }
      }

      keywordRectData.fill(0);
      keywordTexData.fill(0);

      for (let k = 0; k < MAX_KEYWORDS; k++) {
        const slot = keywordSlots[k];
        if (!slot) continue;
        keywordRectData.set([slot.col, slot.topRow, slot.word.length, 1], k * 4);

        const n = slot.word.length;
        for (let i = 0; i < n; i++) {
          const ch = slot.word[i];
          const glyphIndex = ch !== undefined ? (atlas.indexMap.get(ch) ?? 0) : 0;

          let lock = 1;
          if (!reduce) {
            if (slot.age < slot.emergeSec) {
              const orderRank = (slot.lockOrder[i] ?? i) / Math.max(1, n);
              const start = orderRank * 0.55;
              const progress = clamp((slot.age / slot.emergeSec - start) / 0.45, 0, 1);
              lock = progress * progress * (3 - 2 * progress);
            } else if (slot.age > slot.emergeSec + slot.holdSec) {
              const dAge = slot.age - (slot.emergeSec + slot.holdSec);
              const orderRank = (slot.unlockOrder[i] ?? i) / Math.max(1, n);
              const start = orderRank * 0.5;
              const decay = clamp((dAge / slot.dissolveSec - start) / 0.5, 0, 1);
              lock = 1 - decay * decay * (3 - 2 * decay);
            }
          }

          const texOffset = (k * MAX_KEYWORD_LEN + i) * 4;
          keywordTexData[texOffset] = clamp(glyphIndex, 0, 255);
          keywordTexData[texOffset + 1] = Math.round(clamp(lock, 0, 1) * 255);
          keywordTexData[texOffset + 2] = 0;
          keywordTexData[texOffset + 3] = 255;
        }
      }

      gl.activeTexture(gl.TEXTURE4);
      gl.bindTexture(gl.TEXTURE_2D, keywordTex);
      gl.texSubImage2D(
        gl.TEXTURE_2D,
        0,
        0,
        0,
        MAX_KEYWORD_LEN,
        MAX_KEYWORDS,
        gl.RGBA,
        gl.UNSIGNED_BYTE,
        keywordTexData,
      );
    };

    const linked = (): boolean =>
      !parallel ||
      programs.every((item) =>
        Boolean(gl.getProgramParameter(item.program, parallel.COMPLETION_STATUS_KHR)),
      );

    const release = () => {
      if (gl.isContextLost()) return;
      if (!ready && !linked()) {
        requestAnimationFrame(release);
        return;
      }
      programs.forEach((item) => gl.deleteProgram(item.program));
    };

    const syncAtlas = () => {
      const s = settingsRef.current;
      const key = `${s.fontFamily}|${s.characters}`;
      if (key === atlasKey && atlas) return;
      atlasKey = key;
      if (atlas) gl.deleteTexture(atlas.texture);
      atlas = buildAtlas(gl, s.characters, s.fontFamily);
      document.fonts?.load?.(`300 64px ${s.fontFamily}`, `${s.characters}${EXTENDED_POOL}`).then(
        () => {
          if (disposed || atlasKey !== key) return;
          if (atlas) gl.deleteTexture(atlas.texture);
          atlas = buildAtlas(gl, s.characters, s.fontFamily);
          syncKeywords(0);
          draw();
        },
        () => {},
      );
    };

    const syncPalette = () => {
      const s = settingsRef.current;
      const key = s.colors.join(',');
      if (key === paletteKey) return;
      paletteKey = key;
      s.colors.forEach((color, i) => ramp.set(toLab(parse(color)), i * 3));
    };

    const bindGlyphs = (program: ShaderProgram, width: number, height: number) => {
      const fieldTex = fieldTarget.textures[0];
      const auxTex = fieldTarget.textures[1];
      if (!atlas || !fieldTex || !auxTex) return;
      const s = settingsRef.current;
      const u = program.uniforms;
      const cellH = s.cellSize * view.ratio;
      const cellW = cellH * (ATLAS_CELL_W / ATLAS_CELL_H);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, fieldTex);
      gl.uniform1i(u.uField ?? null, 0);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, auxTex);
      gl.uniform1i(u.uAux ?? null, 1);
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, atlas.texture);
      gl.uniform1i(u.uAtlas ?? null, 2);
      gl.activeTexture(gl.TEXTURE4);
      gl.bindTexture(gl.TEXTURE_2D, keywordTex);
      gl.uniform1i(u.uKeywordTex ?? null, 4);
      gl.uniform4fv(u.uKeywordRects ?? null, keywordRectData);
      gl.uniform2f(u.uResolution ?? null, width, height);
      gl.uniform2f(u.uCell ?? null, cellW, cellH);
      gl.uniform2f(
        u.uOffset ?? null,
        (width - Math.ceil(width / cellW) * cellW) / 2,
        (height - Math.ceil(height / cellH) * cellH) / 2,
      );
      gl.uniform2f(u.uAtlasGrid ?? null, atlas.grid[0], atlas.grid[1]);
      gl.uniform1f(u.uCount ?? null, atlas.count);
      gl.uniform1f(u.uRampCount ?? null, atlas.rampCount);
      gl.uniform1f(u.uDensity ?? null, s.density);
      gl.uniform1f(u.uOpacity ?? null, s.glyphOpacity);
      gl.uniform1f(u.uFlicker ?? null, reduce ? 0 : s.flicker);
      gl.uniform1f(u.uDepth ?? null, s.depthOfField);
      gl.uniform1f(u.uGlyphTime ?? null, glyphTime);
      gl.uniform1f(u.uSeedValue ?? null, s.variation);
      gl.uniform1f(u.uLight ?? null, s.lightMode ? 1 : 0);
      gl.uniform1f(u.uReduced ?? null, reduce ? 1 : 0);
    };

    const draw = () => {
      if (!ready || disposed || gl.isContextLost()) return;
      const haloATex = haloA.textures[0];
      const haloBTex = haloB.textures[0];
      if (!haloATex || !haloBTex) return;

      const s = settingsRef.current;
      const aspect = view.width / view.height;
      syncAtlas();
      syncPalette();
      gl.bindVertexArray(vao);
      gl.disable(gl.BLEND);

      gl.bindFramebuffer(gl.FRAMEBUFFER, fieldTarget.framebuffer);
      gl.drawBuffers([gl.COLOR_ATTACHMENT0, gl.COLOR_ATTACHMENT1]);
      gl.viewport(0, 0, fieldTarget.width, fieldTarget.height);
      gl.useProgram(field.program);
      const fu = field.uniforms;
      gl.uniform1f(fu.uAspect ?? null, aspect);
      gl.uniform1f(fu.uTime ?? null, time);
      gl.uniform1i(fu.uShape ?? null, s.shape);
      gl.uniform3fv(fu.uRamp ?? null, ramp);
      gl.uniform1i(fu.uCount ?? null, s.colors.length);
      gl.uniform1f(fu.uScale ?? null, s.scale);
      gl.uniform1f(fu.uSoftness ?? null, s.softness);
      gl.uniform1f(fu.uFlow ?? null, s.flow);
      gl.uniform2f(fu.uSeed ?? null, s.variation * 3.17, s.variation * 1.91);
      gl.uniform4fv(fu.uTrail ?? null, trailData);
      gl.uniform1f(fu.uRadius ?? null, s.scrambleRadius);
      gl.uniform4fv(fu.uClicks ?? null, clickData);
      gl.uniform1i(fu.uClickEffect ?? null, s.clickEffect);
      gl.uniform1f(fu.uIntro ?? null, introClock);
      gl.uniform1f(fu.uFrame ?? null, frameSeed);
      gl.drawArrays(gl.TRIANGLES, 0, 3);

      const glowing = s.glow > 0.001;
      if (glowing) {
        gl.bindFramebuffer(gl.FRAMEBUFFER, haloA.framebuffer);
        gl.drawBuffers([gl.COLOR_ATTACHMENT0]);
        gl.viewport(0, 0, haloA.width, haloA.height);
        gl.useProgram(halo.program);
        bindGlyphs(halo, canvas.width, canvas.height);
        gl.uniform1f(halo.uniforms.uDownscale ?? null, canvas.width / haloA.width);
        gl.drawArrays(gl.TRIANGLES, 0, 3);

        gl.useProgram(blur.program);
        gl.activeTexture(gl.TEXTURE0);
        gl.uniform1i(blur.uniforms.uSource ?? null, 0);
        gl.bindFramebuffer(gl.FRAMEBUFFER, haloB.framebuffer);
        gl.bindTexture(gl.TEXTURE_2D, haloATex);
        gl.uniform2f(blur.uniforms.uStep ?? null, 1 / haloA.width, 0);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        gl.bindFramebuffer(gl.FRAMEBUFFER, haloA.framebuffer);
        gl.bindTexture(gl.TEXTURE_2D, haloBTex);
        gl.uniform2f(blur.uniforms.uStep ?? null, 0, 1 / haloA.height);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
      }

      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.useProgram(composite.program);
      bindGlyphs(composite, canvas.width, canvas.height);
      const cu = composite.uniforms;
      gl.activeTexture(gl.TEXTURE3);
      gl.bindTexture(gl.TEXTURE_2D, haloATex);
      gl.uniform1i(cu.uHalo ?? null, 3);
      gl.uniform1f(cu.uGlow ?? null, glowing ? s.glow : 0);
      gl.uniform1f(cu.uGradient ?? null, s.gradientOpacity);
      gl.uniform1f(cu.uGrain ?? null, s.grain);
      gl.uniform1f(cu.uFrame ?? null, frameSeed);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };

    const resize = () => {
      const s = settingsRef.current;
      view.width = Math.max(1, container.clientWidth);
      view.height = Math.max(1, container.clientHeight);
      view.ratio = Math.min(s.dpr || window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.round(view.width * view.ratio));
      canvas.height = Math.max(1, Math.round(view.height * view.ratio));
      sizeTarget(
        gl,
        fieldTarget,
        Math.max(1, Math.round(canvas.width / 2)),
        Math.max(1, Math.round(canvas.height / 2)),
      );
      const haloWidth = Math.max(1, Math.round(canvas.width / 4));
      const haloHeight = Math.max(1, Math.round(canvas.height / 4));
      sizeTarget(gl, haloA, haloWidth, haloHeight);
      sizeTarget(gl, haloB, haloWidth, haloHeight);
      syncAtlas();
      if (reduce) {
        seedReducedKeywords();
      } else if (!keywordSlots.some(Boolean)) {
        const preSeedCount = 2;
        for (let i = 0; i < preSeedCount; i++) {
          keywordSlots[i] = spawnKeyword(i * 0.4);
        }
      }
      syncKeywords(0);
      draw();
      wake();
    };

    const updateInput = (dt: number) => {
      trail.forEach((point) => {
        point.age += dt;
      });
      while (trail.length > 0) {
        const lastPoint = trail[trail.length - 1];
        if (!lastPoint || lastPoint.age <= TRAIL_LIFE) break;
        trail.pop();
      }
      for (let i = 0; i < MAX_TRAIL; i++) {
        const point = trail[i];
        if (!point) {
          trailData[i * 4 + 2] = 0;
          continue;
        }
        const k = 1 - point.age / TRAIL_LIFE;
        trailData.set([point.x, point.y, k * k, 0], i * 4);
      }
      clicks.forEach((click) => {
        click.age += dt;
      });
      while (clicks.length > 0) {
        const lastClick = clicks[clicks.length - 1];
        if (!lastClick || lastClick.age <= CLICK_LIFE) break;
        clicks.pop();
      }
      for (let i = 0; i < MAX_CLICKS; i++) {
        const click = clicks[i];
        if (!click) {
          clickData[i * 4 + 3] = 0;
          continue;
        }
        const k = click.age / CLICK_LIFE;
        const envelope = Math.min(1, click.age / 0.08) * (1 - k) * (1 - k);
        clickData.set([click.x, click.y, click.age, envelope], i * 4);
      }
    };

    const frame = (now: number) => {
      raf = 0;
      if (disposed || !visible || document.hidden) return;
      if (!ready) {
        if (!gl.isContextLost() && !linked()) {
          raf = requestAnimationFrame(frame);
          return;
        }
        if (!programs.every((item) => resolve(gl, item))) {
          setWebglUnavailable(true);
          dispose();
          return;
        }
        ready = true;
      }
      const s = settingsRef.current;
      const dt = last ? clamp((now - last) / 1000, 0.001, 0.05) : 1 / 60;
      last = now;
      if (!reduce) {
        time += dt * s.speed * 0.5;
        glyphTime += dt * Math.max(s.speed, 0.15);
      }
      if (introClock < 1) introClock = Math.min(1, introClock + dt / INTRO_SECONDS);
      grainClock += dt;
      if (!reduce && grainClock > 1 / 24) {
        grainClock = 0;
        frameSeed = (frameSeed + 1) % 97;
      }
      updateInput(dt);
      syncKeywords(reduce ? 0 : dt);
      draw();
      const busy = !reduce || introClock < 1 || clicks.length > 0 || trail.length > 0;
      if (busy) raf = requestAnimationFrame(frame);
      else last = 0;
    };

    function wake() {
      if (!raf && !disposed && visible && !document.hidden) raf = requestAnimationFrame(frame);
    }

    const locate = (event: PointerEvent) => {
      const rect = container.getBoundingClientRect();
      const x = (event.clientX - rect.left) / Math.max(1, rect.width);
      const y = 1 - (event.clientY - rect.top) / Math.max(1, rect.height);
      const aspect = rect.width / Math.max(1, rect.height);
      pointer.inside = x >= 0 && x <= 1 && y >= 0 && y <= 1;
      pointer.x = (x - 0.5) * aspect;
      pointer.y = y - 0.5;
    };

    const onPointerMove = (event: PointerEvent) => {
      if (!visible && settingsRef.current.shape === SHAPES.waves) return;
      locate(event);
      const s = settingsRef.current;
      if (!pointer.inside || !s.mouseInteraction || reduce) return;
      const head = trail[0];
      const gap = head ? Math.hypot(pointer.x - head.x, pointer.y - head.y) : Infinity;
      if (gap < TRAIL_STEP) return;
      if (head && head.age < 0.1) {
        const steps = Math.min(6, Math.floor(gap / (TRAIL_STEP * 2)));
        for (let i = 1; i <= steps; i++) {
          const k = i / (steps + 1);
          trail.unshift({
            x: head.x + (pointer.x - head.x) * k,
            y: head.y + (pointer.y - head.y) * k,
            age: 0,
          });
        }
      }
      trail.unshift({ x: pointer.x, y: pointer.y, age: 0 });
      trail.length = Math.min(trail.length, MAX_TRAIL);
      wake();
    };

    const onPointerDown = (event: PointerEvent) => {
      if (!visible && settingsRef.current.shape === SHAPES.waves) return;
      locate(event);
      const s = settingsRef.current;
      if (!pointer.inside || !s.clickEffect || reduce) return;
      clicks.unshift({ x: pointer.x, y: pointer.y, age: 0 });
      if (clicks.length > MAX_CLICKS) clicks.pop();
      wake();
    };

    const onVisibility = () => {
      last = 0;
      wake();
    };

    const onMotionChange = (event: MediaQueryListEvent) => {
      reduce = event.matches;
      if (reduce) {
        trail.length = 0;
        clicks.length = 0;
        introClock = 1;
        seedReducedKeywords();
        syncKeywords(0);
        draw();
      } else {
        keywordSlots.fill(null);
        spawnCooldown = 0.2;
        last = 0;
        wake();
      }
    };

    const onContextLost = (event: Event) => {
      event.preventDefault();
      setWebglUnavailable(true);
    };

    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(container);
    const intersection = new IntersectionObserver((entries) => {
      visible = entries.some((entry) => entry.isIntersecting);
      if (visible) {
        last = 0;
        wake();
      }
    });
    intersection.observe(container);
    window.addEventListener('pointermove', onPointerMove, { passive: true });
    window.addEventListener('pointerdown', onPointerDown, { passive: true });
    document.addEventListener('visibilitychange', onVisibility);
    canvas.addEventListener('webglcontextlost', onContextLost);
    motionQuery?.addEventListener?.('change', onMotionChange);
    resize();
    wakeRef.current = wake;

    const dispose = () => {
      if (disposed) return;
      disposed = true;
      cancelAnimationFrame(raf);
      wakeRef.current = null;
      resizeObserver.disconnect();
      intersection.disconnect();
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('visibilitychange', onVisibility);
      canvas.removeEventListener('webglcontextlost', onContextLost);
      motionQuery?.removeEventListener?.('change', onMotionChange);
      [fieldTarget, haloA, haloB].forEach((target) => {
        target.textures.forEach((texture) => gl.deleteTexture(texture));
        gl.deleteFramebuffer(target.framebuffer);
      });
      if (atlas) gl.deleteTexture(atlas.texture);
      gl.deleteTexture(keywordTex);
      gl.deleteVertexArray(vao);
      if (canvas.isConnected) {
        release();
      } else {
        programs.forEach((item) => gl.deleteProgram(item.program));
        gl.getExtension('WEBGL_lose_context')?.loseContext();
      }
    };

    return dispose;
  }, []);

  return (
    <div
      ref={containerRef}
      className={`gradient-ascii-container${className ? ` ${className}` : ''}`}
      style={style}
      {...rest}
    >
      {webglUnavailable ? (
        <div className="gradient-ascii-fallback" aria-hidden="true" />
      ) : (
        <canvas ref={canvasRef} className="gradient-ascii-canvas" aria-hidden="true" />
      )}
    </div>
  );
}

export default GradientASCII;
