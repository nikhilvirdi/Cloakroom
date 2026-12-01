import {
  createColumnHelper,
  createSortedRowModel,
  rowSortingFeature,
  sortFn_alphanumeric,
  sortFn_basic,
  sortFn_text,
  tableFeatures,
  useTable,
} from '@tanstack/react-table';
import { ArrowDown, ArrowRight, ArrowUp, ArrowUpDown, RotateCcw } from 'lucide-react';
import { useMemo } from 'react';
import { Link } from 'react-router';
import { SectionPanel } from '@/components/common/SectionPanel';
import { RiskClassPill, TransactionStatusPill } from '@/components/common/StatusBadge';
import { TruncatedValue } from '@/components/common/TruncatedValue';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/cn';
import { formatUtcShort, formatUtcTime, truncateIdentifier } from '@/lib/format';
import type { TransactionRecord } from '@/types';

const txFeatures = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: {
    alphanumeric: sortFn_alphanumeric,
    text: sortFn_text,
    basic: sortFn_basic,
  },
});

const columnHelper = createColumnHelper<typeof txFeatures, TransactionRecord>();

function SortIcon({ direction }: { readonly direction: false | 'asc' | 'desc' }) {
  if (direction === 'asc') {
    return <ArrowUp className="h-3 w-3 text-text-primary" />;
  }
  if (direction === 'desc') {
    return <ArrowDown className="h-3 w-3 text-text-primary" />;
  }
  return <ArrowUpDown className="h-3 w-3 opacity-45" />;
}

export interface RecentTransactionsTableProps {
  readonly rows: readonly TransactionRecord[];
  readonly loading: boolean;
  readonly disconnected: boolean;
  readonly selectedTransactionId: string | null;
  readonly onSelectTransaction: (tx: TransactionRecord) => void;
}

export function RecentTransactionsTable({
  rows,
  loading,
  disconnected,
  selectedTransactionId,
  onSelectTransaction,
}: RecentTransactionsTableProps) {
  const columns = useMemo(
    () =>
      columnHelper.columns([
        columnHelper.accessor('seqNo', {
          id: 'seqNo',
          header: 'Transaction',
          sortFn: 'basic',
          cell: (info) => {
            const record = info.row.original;
            return (
              <div className="flex items-center gap-2">
                <span className="font-mono text-[11px] text-text-subtle tabular-nums">
                  #{record.seqNo}
                </span>
                <TruncatedValue
                  value={record.txId}
                  display={truncateIdentifier(record.txId, 8, 4)}
                  className="text-text-primary"
                />
              </div>
            );
          },
        }),
        columnHelper.accessor('toolName', {
          id: 'toolName',
          header: 'Operation',
          sortFn: 'alphanumeric',
          cell: (info) => {
            const record = info.row.original;
            return (
              <div className="flex items-center gap-2">
                <span className="font-mono text-[12px] font-medium text-text-primary">
                  {record.toolName}
                </span>
                <span className="font-mono text-[11px] text-text-muted">({record.serverId})</span>
              </div>
            );
          },
        }),
        columnHelper.accessor('reversibility', {
          id: 'reversibility',
          header: 'Reversibility',
          sortFn: 'text',
          cell: (info) => <RiskClassPill reversibility={info.getValue()} />,
        }),
        columnHelper.accessor('status', {
          id: 'status',
          header: 'Status',
          sortFn: 'text',
          cell: (info) => <TransactionStatusPill status={info.getValue()} />,
        }),
        columnHelper.accessor('timestamp', {
          id: 'timestamp',
          header: 'Timestamp',
          sortFn: 'text',
          cell: (info) => {
            const iso = info.getValue();
            return (
              <Tooltip>
                <TooltipTrigger asChild>
                  <span className="font-mono text-[11.5px] text-text-muted tabular-nums">
                    {formatUtcTime(iso)}
                  </span>
                </TooltipTrigger>
                <TooltipContent>{formatUtcShort(iso)}</TooltipContent>
              </Tooltip>
            );
          },
        }),
        columnHelper.accessor('undoEligibilityLabel', {
          id: 'undoEligibilityLabel',
          header: 'Undo availability',
          sortFn: 'text',
          cell: (info) => {
            const record = info.row.original;
            return (
              <Tooltip>
                <TooltipTrigger asChild>
                  <span
                    className={cn(
                      'inline-flex items-center gap-1 font-mono text-[11.5px]',
                      record.undoAvailable ? 'text-restored' : 'text-text-muted',
                    )}
                  >
                    {record.undoAvailable ? <RotateCcw className="h-3 w-3" /> : null}
                    <span>{record.undoEligibilityLabel}</span>
                  </span>
                </TooltipTrigger>
                <TooltipContent>{record.undoReason}</TooltipContent>
              </Tooltip>
            );
          },
        }),
      ]),
    [],
  );

  const tableData = useMemo(() => [...rows], [rows]);

  const table = useTable(
    {
      features: txFeatures,
      columns,
      data: tableData,
      initialState: {
        sorting: [{ id: 'seqNo', desc: true }],
      },
    },
    (state) => ({ sorting: state.sorting }),
  );

  const tableRows = table.getSortedRowModel().rows;

  return (
    <SectionPanel
      title="Recent transactions"
      subtitle="Signed WAL execution ledger — select a row to inspect checksums and rollback eligibility"
      action={
        <Link
          to="/transactions"
          className="inline-flex items-center gap-1 font-mono text-[11px] text-text-secondary transition-colors hover:text-text-primary"
        >
          <span>View all transactions</span>
          <ArrowRight className="h-3 w-3" />
        </Link>
      }
    >
      {loading ? (
        <div className="divide-y divide-border-subtle">
          {[0, 1, 2, 3].map((idx) => (
            <div key={idx} className="flex items-center justify-between gap-4 px-3.5 py-2.5">
              <Skeleton className="h-4 w-28" />
              <Skeleton className="h-4 w-48" />
              <Skeleton className="h-4 w-20" />
              <Skeleton className="h-4 w-24" />
            </div>
          ))}
        </div>
      ) : disconnected ? (
        <div className="px-4 py-10 text-center font-mono text-xs text-text-muted">
          Transaction WAL ledger unreachable while kernel telemetry is disconnected.
        </div>
      ) : tableRows.length === 0 ? (
        <div className="px-4 py-10 text-center font-mono text-xs text-text-muted">
          No committed or pending WAL transactions recorded yet.
        </div>
      ) : (
        <Table>
          <TableHeader>
            {table.getHeaderGroups().map((headerGroup) => (
              <TableRow key={headerGroup.id} className="hover:bg-transparent">
                {headerGroup.headers.map((header) => {
                  const canSort = header.column.getCanSort();
                  return (
                    <TableHead key={header.id}>
                      {canSort ? (
                        <button
                          type="button"
                          onClick={header.column.getToggleSortingHandler()}
                          className="inline-flex cursor-pointer items-center gap-1 transition-colors hover:text-text-primary"
                        >
                          <table.FlexRender header={header} />
                          <SortIcon direction={header.column.getIsSorted()} />
                        </button>
                      ) : (
                        <table.FlexRender header={header} />
                      )}
                    </TableHead>
                  );
                })}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {tableRows.map((row) => {
              const record = row.original;
              const selected = selectedTransactionId === record.id;
              return (
                <TableRow
                  key={row.id}
                  tabIndex={0}
                  aria-selected={selected}
                  onClick={() => onSelectTransaction(record)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      onSelectTransaction(record);
                    }
                  }}
                  className={cn(
                    'cursor-pointer focus-visible:bg-hover focus-visible:outline-none',
                    selected && 'bg-active hover:bg-active',
                  )}
                >
                  {row.getAllCells().map((cell) => (
                    <TableCell key={cell.id}>
                      <table.FlexRender cell={cell} />
                    </TableCell>
                  ))}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </SectionPanel>
  );
}
