import { ArrowRight, Compass, Layers } from 'lucide-react';
import { Link } from 'react-router';
import {
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  CodeBlock,
  EmptyState,
  KeyValueList,
  PageHeader,
  SectionHeader,
  type KeyValueItem,
} from '@/components';
import type { RouteDefinition } from '@/config/navigation';
import { formatCount, formatDurationSeconds, truncateHash } from '@/lib/format';
import { getControlRoomSnapshot } from '@/mocks';
import type { ControlRoomSnapshot } from '@/types';

interface ScaffoldSummary {
  readonly kpis: readonly {
    readonly label: string;
    readonly value: string;
    readonly hint: string;
  }[];
  readonly metadata: readonly KeyValueItem[];
  readonly specimenLabel: string;
  readonly specimenContent: string;
}

function buildScaffoldSummary(
  routeId: RouteDefinition['id'],
  snapshot: ControlRoomSnapshot,
): ScaffoldSummary {
  switch (routeId) {
    case 'live': {
      const latest = snapshot.liveEvents[0];
      return {
        kpis: [
          {
            label: 'Buffered Events',
            value: String(snapshot.liveEvents.length),
            hint: 'Mock SSE events loaded',
          },
          {
            label: 'Entities Masked',
            value: String(snapshot.liveEvents.reduce((sum, evt) => sum + evt.entityCount, 0)),
            hint: 'Across recent calls',
          },
          {
            label: 'Tainted Calls',
            value: String(snapshot.liveEvents.filter((evt) => evt.taintSources.length > 0).length),
            hint: 'Untrusted source lineage',
          },
        ],
        metadata: [
          { label: 'Session ID', value: snapshot.system.sessionId },
          { label: 'Latest Tool', value: latest?.toolId ?? '—' },
          {
            label: 'Latest Effect / Sink',
            value: latest ? `${latest.reversibility} · ${latest.sink}` : '—',
          },
          { label: 'Cloud Decision', value: latest?.decision ?? '—' },
        ],
        specimenLabel: 'cloud_view_preview.json (cloaked placeholders)',
        specimenContent: latest?.cloudPayloadPreview ?? '{}',
      };
    }
    case 'approvals': {
      const firstPending = snapshot.approvals[0];
      return {
        kpis: [
          {
            label: 'Pending Queue',
            value: String(snapshot.approvals.filter((a) => a.status === 'pending').length),
            hint: 'Awaiting human resolution',
          },
          {
            label: 'Quarantined Pins',
            value: String(snapshot.system.quarantinedPinsCount),
            hint: 'Blocked until review',
          },
          {
            label: 'Next Expiry',
            value: firstPending ? formatDurationSeconds(firstPending.expiresInSeconds) : '—',
            hint: 'Challenge TTL window',
          },
        ],
        metadata: [
          { label: 'Approval ID', value: firstPending?.approvalId ?? '—' },
          { label: 'WAL Entry', value: firstPending?.entryId ?? '—' },
          {
            label: 'Payload Digest',
            value: firstPending ? truncateHash(firstPending.payloadSha256) : '—',
          },
          { label: 'Pin Status', value: firstPending?.pinStatus ?? '—' },
        ],
        specimenLabel: 'approval_challenge_summary.txt',
        specimenContent: firstPending?.hydratedSummary ?? 'No pending challenges.',
      };
    }
    case 'vault': {
      const vp = snapshot.vaultPolicy;
      return {
        kpis: [
          {
            label: 'Stored Entities',
            value: formatCount(vp.totalStoredEntities),
            hint: `Generation ${vp.vaultGeneration}`,
          },
          {
            label: 'Active Handles',
            value: formatCount(vp.activeSessionHandles),
            hint: 'Session-scoped bindings',
          },
          {
            label: 'Gazetteer Entries',
            value: formatCount(vp.gazetteerEntryCount),
            hint: 'Canonical exact match rules',
          },
        ],
        metadata: [
          { label: 'Custody Backend', value: vp.keyCustodyBackend },
          { label: 'Seal Status', value: vp.keyCustodyStatus },
          { label: 'Policy Revision', value: snapshot.system.policyRevision },
          { label: 'Field Rules', value: `${vp.fieldPolicies.length} active` },
        ],
        specimenLabel: 'privacy_tiers.summary',
        specimenContent: vp.tiers
          .map((t) => `${t.tier}: mode=${t.mode} editable=${String(t.editable)}`)
          .join('\n'),
      };
    }
    case 'catalog': {
      const { catalog } = snapshot.system;
      const sampleTool = snapshot.catalogTools[0];
      return {
        kpis: [
          {
            label: 'Exposed Surface',
            value: `${catalog.exposedTools} / ${catalog.totalTools}`,
            hint: 'Active BM25 tool cards',
          },
          {
            label: 'Exposed Tokens',
            value: `~${formatCount(catalog.exposedTokensApprox)}`,
            hint: `Of ~${formatCount(catalog.totalTokensApprox)} total`,
          },
          {
            label: 'Pin Quarantines',
            value: String(snapshot.catalogTools.filter((t) => t.pinStatus !== 'OK').length),
            hint: 'DriftWatch alerts',
          },
        ],
        metadata: [
          { label: 'Sample Tool', value: sampleTool?.toolId ?? '—' },
          {
            label: 'Reversibility / Sink',
            value: sampleTool ? `${sampleTool.reversibility} · ${sampleTool.sink}` : '—',
          },
          {
            label: 'Schema Digest',
            value: sampleTool ? truncateHash(sampleTool.schemaSha256) : '—',
          },
          { label: 'Pin Status', value: sampleTool?.pinStatus ?? '—' },
        ],
        specimenLabel: 'catalog_surface_sample.txt',
        specimenContent: snapshot.catalogTools
          .map(
            (t) =>
              `${t.toolId.padEnd(36)} ${t.reversibility}  ${t.sink.padEnd(18)}  ${t.pinStatus}`,
          )
          .join('\n'),
      };
    }
    case 'audit': {
      const latestWal = snapshot.walEntries[0];
      return {
        kpis: [
          {
            label: 'WAL Entries',
            value: String(snapshot.walEntries.length),
            hint: `Head seq #${latestWal?.seqNo ?? 0}`,
          },
          {
            label: 'Committed Ops',
            value: String(snapshot.walEntries.filter((w) => w.status === 'COMMITTED').length),
            hint: 'Hash-chained records',
          },
          {
            label: 'Undo Eligible (R2)',
            value: String(snapshot.walEntries.filter((w) => w.undoEligible).length),
            hint: 'Snapshot checksum verified',
          },
        ],
        metadata: [
          { label: 'Head Entry ID', value: latestWal?.entryId ?? '—' },
          { label: 'Status', value: latestWal?.status ?? '—' },
          { label: 'Prev Hash', value: latestWal ? truncateHash(latestWal.prevHash) : '—' },
          { label: 'Entry Hash', value: latestWal ? truncateHash(latestWal.entryHash) : '—' },
        ],
        specimenLabel: 'wal_chain_head.log',
        specimenContent: snapshot.walEntries
          .map((e) => `#${e.seqNo}  ${e.entryId}  ${e.status.padEnd(18)}  ${e.toolId}`)
          .join('\n'),
      };
    }
  }
}

export interface RoutePlaceholderProps {
  readonly route: RouteDefinition;
}

export function RoutePlaceholder({ route }: RoutePlaceholderProps) {
  const snapshot = getControlRoomSnapshot();
  const summary = buildScaffoldSummary(route.id, snapshot);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={route.moduleBoundary}
        title={route.title}
        description={route.description}
        actions={
          <Badge variant="outline">
            <Layers className="h-3 w-3" />
            <span>Scaffold Shell</span>
          </Badge>
        }
      />

      {/* KPI surface strip */}
      <section aria-label="Route baseline metrics" className="grid gap-3 sm:grid-cols-3">
        {summary.kpis.map((kpi) => (
          <Card key={kpi.label}>
            <CardContent className="space-y-1">
              <p className="font-mono text-[11px] tracking-[0.05em] text-text-muted uppercase">
                {kpi.label}
              </p>
              <p className="font-mono text-2xl font-medium tracking-tight text-text-primary tabular-nums">
                {kpi.value}
              </p>
              <p className="text-xs text-text-subtle">{kpi.hint}</p>
            </CardContent>
          </Card>
        ))}
      </section>

      {/* Boundary & theme verification specimens */}
      <section className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <div>
              <CardTitle>Planned Route Scope</CardTitle>
              <CardDescription>Incremental implementation targets for {route.path}</CardDescription>
            </div>
            <Badge variant="neutral">{route.shortLabel}</Badge>
          </CardHeader>
          <CardContent className="space-y-4">
            <ul className="space-y-2 text-xs text-text-secondary">
              {route.plannedCapabilities.map((item) => (
                <li key={item} className="flex items-start gap-2">
                  <span
                    className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-text-muted"
                    aria-hidden
                  />
                  <span className="leading-relaxed">{item}</span>
                </li>
              ))}
            </ul>
            <div className="pt-2">
              <SectionHeader title="Mock Boundary Snapshot" className="mb-2" />
              <KeyValueList items={summary.metadata} />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div>
              <CardTitle>Design Tokens & Safe Text Preview</CardTitle>
              <CardDescription>
                Isolated mock payload rendered without HTML interpolation
              </CardDescription>
            </div>
            <Badge variant="cloaked">[TYPE_N]</Badge>
          </CardHeader>
          <CardContent className="space-y-4">
            <CodeBlock label={summary.specimenLabel} content={summary.specimenContent} copyable />
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <Badge variant="verified">ALLOW / OK</Badge>
              <Badge variant="caution">REQUIRE_APPROVAL</Badge>
              <Badge variant="danger">HARD_DENY</Badge>
              <Badge variant="cloaked">[PERSON_1]</Badge>
              <Badge variant="neutral">R2 · LOCAL_CLOSED</Badge>
            </div>
          </CardContent>
        </Card>
      </section>
    </div>
  );
}

export function NotFoundView() {
  return (
    <EmptyState
      icon={Compass}
      title="Route not found"
      description="The requested Control Room path does not exist in the current router configuration."
      action={
        <Link
          to="/live"
          className="inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-md)] border border-border-default bg-surface px-2.5 text-xs font-medium text-text-primary transition-colors duration-150 hover:border-border-strong hover:bg-surface-hover"
        >
          <span>Return to Live View</span>
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      }
    />
  );
}
