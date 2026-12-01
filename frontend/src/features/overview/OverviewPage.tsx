import { useState } from 'react';
import { StateBanner } from '@/components/common/StateBanner';
import { useControlRoomShell } from '@/components/layout/ShellContext';
import type { ExecutionRecord, PendingApprovalRecord, TransactionRecord } from '@/types';
import {
  ApprovalInspectorDrawer,
  ExecutionInspectorDrawer,
  TransactionInspectorDrawer,
} from './DetailDrawers';
import { ExecutionActivityChart } from './ExecutionActivityChart';
import { OperationalSummaryStrip } from './OperationalSummaryStrip';
import { PendingApprovalsList } from './PendingApprovalsList';
import { RecentActivityTable } from './RecentActivityTable';
import { RecentTransactionsTable } from './RecentTransactionsTable';
import { SecurityOverviewPanel } from './SecurityOverviewPanel';
import { SystemHealthStrip } from './SystemHealthStrip';

export function OverviewPage() {
  const { overview, scenario, setScenario, timeRange } = useControlRoomShell();

  const [selectedApproval, setSelectedApproval] = useState<PendingApprovalRecord | null>(null);
  const [selectedExecution, setSelectedExecution] = useState<ExecutionRecord | null>(null);
  const [selectedTransaction, setSelectedTransaction] = useState<TransactionRecord | null>(null);

  const loading = scenario === 'loading';
  const disconnected = scenario === 'disconnected';

  return (
    <div className="space-y-4">
      <StateBanner
        scenario={scenario}
        lastSyncAt={overview.lastSyncAt}
        errorMessage={overview.errorMessage}
        onResetScenario={() => setScenario('nominal')}
      />

      {/* Row 1: Operational Summary KPI strip */}
      <OperationalSummaryStrip
        metrics={overview.metrics}
        timeRange={timeRange}
        loading={loading}
        disconnected={disconnected}
      />

      {/* Row 2: Execution Activity chart + Pending Approvals queue */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.65fr)_minmax(340px,1fr)]">
        <ExecutionActivityChart
          series={overview.activitySeries}
          timeRange={timeRange}
          loading={loading}
          disconnected={disconnected}
        />
        <PendingApprovalsList
          approvals={overview.pendingApprovals}
          loading={loading}
          disconnected={disconnected}
          selectedApprovalId={selectedApproval?.id ?? null}
          onReviewApproval={(item) => {
            setSelectedExecution(null);
            setSelectedTransaction(null);
            setSelectedApproval(item);
          }}
        />
      </div>

      {/* Row 3: Recent Activity sortable table + Security Overview */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.65fr)_minmax(340px,1fr)]">
        <RecentActivityTable
          rows={overview.recentActivity}
          loading={loading}
          disconnected={disconnected}
          selectedExecutionId={selectedExecution?.id ?? null}
          onSelectExecution={(item) => {
            setSelectedApproval(null);
            setSelectedTransaction(null);
            setSelectedExecution(item);
          }}
        />
        <SecurityOverviewPanel
          security={overview.securityOverview}
          loading={loading}
          disconnected={disconnected}
        />
      </div>

      {/* Row 4: Full-width Recent Transactions WAL ledger */}
      <RecentTransactionsTable
        rows={overview.recentTransactions}
        loading={loading}
        disconnected={disconnected}
        selectedTransactionId={selectedTransaction?.id ?? null}
        onSelectTransaction={(tx) => {
          setSelectedApproval(null);
          setSelectedExecution(null);
          setSelectedTransaction(tx);
        }}
      />

      {/* Row 5: System Health infrastructure strip */}
      <SystemHealthStrip items={overview.systemHealth} loading={loading} />

      {/* Contextual inspection drawers */}
      <ApprovalInspectorDrawer
        approval={selectedApproval}
        onClose={() => setSelectedApproval(null)}
      />
      <ExecutionInspectorDrawer
        execution={selectedExecution}
        onClose={() => setSelectedExecution(null)}
      />
      <TransactionInspectorDrawer
        transaction={selectedTransaction}
        onClose={() => setSelectedTransaction(null)}
      />
    </div>
  );
}
