import type { LucideIcon } from 'lucide-react';
import { Activity, Gauge, KeyRound, ScrollText, ShieldCheck } from 'lucide-react';

export interface RouteDefinition {
  readonly id: 'live' | 'approvals' | 'vault' | 'catalog' | 'audit';
  readonly path: string;
  readonly label: string;
  readonly shortLabel: string;
  readonly title: string;
  readonly description: string;
  readonly moduleBoundary: string;
  readonly plannedCapabilities: readonly string[];
  readonly icon: LucideIcon;
}

export const CONTROL_ROOM_ROUTES: readonly RouteDefinition[] = [
  {
    id: 'live',
    path: '/live',
    label: 'Live View',
    shortLabel: 'Live',
    title: 'Live Traffic & Dual-Channel View',
    description:
      'Side-by-side inspection of cloaked cloud payloads versus masked local context with gated provenance reveal.',
    moduleBoundary: 'controlroom.sse / cloakroom.cloak',
    plannedCapabilities: [
      'Real-time SSE gateway stream filtering by tool, decision, and session',
      'Synchronized Cloud vs. Local dual-column diff inspector',
      'Explicit per-record reveal toggle with permanent [SECRET_*] lockout',
    ],
    icon: Activity,
  },
  {
    id: 'approvals',
    path: '/approvals',
    label: 'Approvals',
    shortLabel: 'Approvals',
    title: 'Approval Gate & DriftWatch Pins',
    description:
      'Digest-bound human authorization queue for external side-effects, tainted flows, and schema pin drift.',
    moduleBoundary: 'cloakroom.policy / cloakroom.registry / cloakroom.ledger',
    plannedCapabilities: [
      'SHA-256 hydrated payload preview with expiry countdown',
      'Unknown domain, homoglyph, and taint lineage provenance badges',
      'Tier 1/Tier 2 DriftWatch pin diff inspection and explicit accept/deny controls',
    ],
    icon: ShieldCheck,
  },
  {
    id: 'vault',
    path: '/vault',
    label: 'Vault & Policy',
    shortLabel: 'Vault',
    title: 'Vault Custody & Privacy Policy',
    description:
      'Encrypted session handle inventory, mandatory identifier masking, contextual/analytical tiers, and key lifecycle.',
    moduleBoundary: 'cloakroom.vault / cloakroom.configuration',
    plannedCapabilities: [
      'Key custody seal verification, generation counter, rotate and wipe workflows',
      'Privacy tier controls (mandatory identifiers, contextual, analytical)',
      'Server-scoped field policies and gazetteer source diagnostics',
    ],
    icon: KeyRound,
  },
  {
    id: 'catalog',
    path: '/catalog',
    label: 'Catalog Meter',
    shortLabel: 'Catalog',
    title: 'Tool Catalog & Surface Meter',
    description:
      'Active MCP tool exposure budget, reversibility classification (R0-R4), sink bounds, and pin attestation status.',
    moduleBoundary: 'cloakroom.discovery / cloakroom.registry',
    plannedCapabilities: [
      'Exposed vs. total catalog ratio and approximate schema token footprint',
      'Filterable binding matrix with reversibility and sink classification',
      'Structural schema hash and DriftWatch quarantine indicators',
    ],
    icon: Gauge,
  },
  {
    id: 'audit',
    path: '/audit',
    label: 'Audit Log',
    shortLabel: 'Audit',
    title: 'Signed WAL Ledger & Snapshots',
    description:
      'Append-only hash-chained execution log with R2 pre/post state checksums and verified LIFO undo inspection.',
    moduleBoundary: 'cloakroom.ledger / cloakroom.snapshots',
    plannedCapabilities: [
      'Chronological WAL sequence verification and previous-hash continuity view',
      'Searchable execution status, withheld payloads, and compensation records',
      'Three-way conflict inspection and verified LIFO rollback controls',
    ],
    icon: ScrollText,
  },
] as const;

export function findRouteByPath(pathname: string): RouteDefinition | undefined {
  return CONTROL_ROOM_ROUTES.find(
    (route) => pathname === route.path || pathname.startsWith(`${route.path}/`),
  );
}
