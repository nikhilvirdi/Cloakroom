export type ParticlePhaseId =
  'original' | 'snapshot' | 'mutate' | 'commit' | 'verify' | 'rollback' | 'restored';

export interface LifecycleStageMeta {
  readonly id: ParticlePhaseId;
  readonly label: string;
  readonly summary: string;
  readonly durationMs: number;
}

export interface ParticleSpec {
  readonly index: number;
  readonly col: number;
  readonly row: number;
  readonly kind: 'core' | 'inserted';
  readonly group: 0 | 1 | 2 | 3;
  readonly baseTone: string;
  readonly mutatedCol: number;
  readonly mutatedRow: number;
  readonly mutatesVia: 'none' | 'move' | 'disappear' | 'appear' | 'shift';
}

export const MATRIX_COLS = 22;
export const MATRIX_ROWS = 12;

export const LIFECYCLE_STAGES: readonly LifecycleStageMeta[] = [
  {
    id: 'original',
    label: 'Original state',
    summary: 'Structured local R2 resource prior to execution.',
    durationMs: 1650,
  },
  {
    id: 'snapshot',
    label: 'Snapshot captured',
    summary: 'Pre-state image copied aside into snapshots/ before mutation.',
    durationMs: 2100,
  },
  {
    id: 'mutate',
    label: 'Executing mutation',
    summary: 'Three local R2 record groups modify, remove, and append entries.',
    durationMs: 3600,
  },
  {
    id: 'commit',
    label: 'Committed',
    summary: 'Active resource holds committed state while preserved snapshot stays intact.',
    durationMs: 2600,
  },
  {
    id: 'verify',
    label: 'Verifying state',
    summary: 'Comparing live resource checksum against recorded post-state receipt.',
    durationMs: 1850,
  },
  {
    id: 'rollback',
    label: 'Rolling back in reverse',
    summary: 'Reconstructing affected records in reverse mutation order (3, 2, 1).',
    durationMs: 3600,
  },
  {
    id: 'restored',
    label: 'Verified restoration',
    summary: 'Restored resource matches the preserved pre-state snapshot identically.',
    durationMs: 3200,
  },
] as const;

export const STAGE_START_TIMES_MS: Readonly<Record<ParticlePhaseId, number>> = (() => {
  const map = {} as Record<ParticlePhaseId, number>;
  let cursor = 0;
  for (const stage of LIFECYCLE_STAGES) {
    map[stage.id] = cursor;
    cursor += stage.durationMs;
  }
  return map;
})();

export const TOTAL_CYCLE_MS = LIFECYCLE_STAGES.reduce((acc, s) => acc + s.durationMs, 0);

const BASE_PALETTE = ['#e4e4e7', '#b4b4bd', '#71717a', '#3f3f46'] as const;

function deterministicHash(col: number, row: number): number {
  const n = Math.sin(col * 12.9898 + row * 78.233) * 43758.5453;
  return n - Math.floor(n);
}

/**
 * Generates the deterministic 22x12 local resource lattice plus 18 transient
 * appended particles representing R2 mutations that reverse cleanly in LIFO order.
 */
export function buildParticleSpecs(): readonly ParticleSpec[] {
  const specs: ParticleSpec[] = [];
  let idx = 0;

  for (let r = 0; r < MATRIX_ROWS; r += 1) {
    for (let c = 0; c < MATRIX_COLS; c += 1) {
      // Carve clean internal page separator gaps so resource looks structured, not an empty solid wall.
      if ((c === 10 || c === 11) && r >= 2 && r <= 9 && r !== 5) {
        continue;
      }

      const h = deterministicHash(c, r);
      const toneIndex = r === 0 ? 0 : h > 0.72 ? 0 : h > 0.42 ? 1 : h > 0.16 ? 2 : 3;
      const baseTone = BASE_PALETTE[toneIndex] ?? '#a1a1aa';

      // Group 1: Upper-left block displaces cleanly into empty center channel + right shift.
      if (r >= 1 && r <= 4 && c >= 2 && c <= 7) {
        specs.push({
          index: idx++,
          col: c,
          row: r,
          kind: 'core',
          group: 1,
          baseTone,
          mutatedCol: c + 3.2,
          mutatedRow: r - 0.6,
          mutatesVia: 'move',
        });
        continue;
      }

      // Group 2 (deletes): Mid-right sector disappears cleanly during Mutation 2.
      if (r >= 4 && r <= 7 && c >= 14 && c <= 19) {
        specs.push({
          index: idx++,
          col: c,
          row: r,
          kind: 'core',
          group: 2,
          baseTone,
          mutatedCol: c,
          mutatedRow: r,
          mutatesVia: 'disappear',
        });
        continue;
      }

      // Group 3: Lower-left block shifts downward and right during Mutation 3.
      if (r >= 8 && r <= 10 && c >= 2 && c <= 8) {
        specs.push({
          index: idx++,
          col: c,
          row: r,
          kind: 'core',
          group: 3,
          baseTone,
          mutatedCol: c + 4.4,
          mutatedRow: r + 1.5,
          mutatesVia: 'shift',
        });
        continue;
      }

      specs.push({
        index: idx++,
        col: c,
        row: r,
        kind: 'core',
        group: 0,
        baseTone,
        mutatedCol: c,
        mutatedRow: r,
        mutatesVia: 'none',
      });
    }
  }

  // Group 2 (appends): 18 new entries materialized to the right flank during Mutation 2.
  for (let i = 0; i < 18; i += 1) {
    const colOffset = i % 3;
    const rowOffset = Math.floor(i / 3);
    specs.push({
      index: idx++,
      col: MATRIX_COLS + 1.2 + colOffset,
      row: 2.5 + rowOffset,
      kind: 'inserted',
      group: 2,
      baseTone: '#a5d8ff',
      mutatedCol: MATRIX_COLS + 1.2 + colOffset,
      mutatedRow: 2.5 + rowOffset,
      mutatesVia: 'appear',
    });
  }

  return specs;
}

export const PARTICLE_SPECS: readonly ParticleSpec[] = buildParticleSpecs();

export function resolvePhaseAtTime(elapsedMs: number): {
  readonly stage: LifecycleStageMeta;
  readonly localProgress: number;
} {
  const wrapped = ((elapsedMs % TOTAL_CYCLE_MS) + TOTAL_CYCLE_MS) % TOTAL_CYCLE_MS;
  let cursor = 0;
  for (const stage of LIFECYCLE_STAGES) {
    if (wrapped < cursor + stage.durationMs) {
      return {
        stage,
        localProgress: Math.max(0, Math.min(1, (wrapped - cursor) / stage.durationMs)),
      };
    }
    cursor += stage.durationMs;
  }
  const fallback: LifecycleStageMeta = LIFECYCLE_STAGES[LIFECYCLE_STAGES.length - 1] ?? {
    id: 'original',
    label: 'Original state',
    summary: 'Structured local R2 resource prior to execution.',
    durationMs: 1650,
  };
  return {
    stage: fallback,
    localProgress: 1,
  };
}
