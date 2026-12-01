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
import { ArrowDown, ArrowRight, ArrowUp, ArrowUpDown } from 'lucide-react';
import { useMemo } from 'react';
import { Link } from 'react-router';
import { SectionPanel } from '@/components/common/SectionPanel';
import { ExecutionStatusPill } from '@/components/common/StatusBadge';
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
import { formatDurationMs, formatUtcShort, formatUtcTime, truncateIdentifier } from '@/lib/format';
import type { ExecutionRecord } from '@/types';

const activityFeatures = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: {
    alphanumeric: sortFn_alphanumeric,
    text: sortFn_text,
    basic: sortFn_basic,
  },
});

const columnHelper = createColumnHelper<typeof activityFeatures, ExecutionRecord>();

function SortIcon({ direction }: { readonly direction: false | 'asc' | 'desc' }) {
  if (direction === 'asc') {
    return <ArrowUp className="h-3 w-3 text-text-primary" />;
  }
  if (direction === 'desc') {
    return <ArrowDown className="h-3 w-3 text-text-primary" />;
  }
  return <ArrowUpDown className="h-3 w-3 opacity-45" />;
}

export interface RecentActivityTableProps {
  readonly rows: readonly ExecutionRecord[];
  readonly loading: boolean;
  readonly disconnected: boolean;
  readonly selectedExecutionId: string | null;
  readonly onSelectExecution: (item: ExecutionRecord) => void;
}

export function RecentActivityTable({
  rows,
  loading,
  disconnected,
  selectedExecutionId,
  onSelectExecution,
}: RecentActivityTableProps) {
  const columns = useMemo(
    () =>
      columnHelper.columns([
        columnHelper.accessor('status', {
          id: 'status',
          header: 'Status',
          sortFn: 'text',
          cell: (info) => <ExecutionStatusPill status={info.getValue()} />,
        }),
        columnHelper.accessor('toolName', {
          id: 'toolName',
          header: 'Tool',
          sortFn: 'alphanumeric',
          cell: (info) => (
            <span className="font-mono text-[12px] font-medium text-text-primary">
              {info.getValue()}
            </span>
          ),
        }),
        columnHelper.accessor('serverId', {
          id: 'serverId',
          header: 'Server',
          sortFn: 'text',
          cell: (info) => (
            <span className="font-mono text-[12px] text-text-secondary">{info.getValue()}</span>
          ),
        }),
        columnHelper.accessor('sessionId', {
          id: 'sessionId',
          header: 'Session',
          enableSorting: false,
          cell: (info) => {
            const full = info.getValue();
            return (
              <TruncatedValue
                value={full}
                display={truncateIdentifier(full, 8, 4)}
                className="text-text-muted"
              />
            );
          },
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
        columnHelper.accessor('durationMs', {
          id: 'durationMs',
          header: 'Duration',
          sortFn: 'basic',
          cell: (info) => (
            <span className="font-mono text-[11.5px] text-text-secondary tabular-nums">
              {formatDurationMs(info.getValue())}
            </span>
          ),
        }),
      ]),
    [],
  );

  const tableData = useMemo(() => [...rows], [rows]);

  const table = useTable(
    {
      features: activityFeatures,
      columns,
      data: tableData,
      initialState: {
        sorting: [{ id: 'timestamp', desc: true }],
      },
    },
    (state) => ({ sorting: state.sorting }),
  );

  const tableRows = table.getSortedRowModel().rows;

  return (
    <SectionPanel
      title="Recent activity"
      subtitle="Select an execution row to inspect metadata"
      action={
        <Link
          to="/activity"
          className="inline-flex items-center gap-1 font-mono text-[11px] text-text-secondary transition-colors hover:text-text-primary"
        >
          <span>View all activity</span>
          <ArrowRight className="h-3 w-3" />
        </Link>
      }
    >
      {loading ? (
        <div className="divide-y divide-border-subtle">
          {[0, 1, 2, 3, 4].map((idx) => (
            <div key={idx} className="flex items-center justify-between gap-4 px-3.5 py-2.5">
              <Skeleton className="h-4 w-20" />
              <Skeleton className="h-4 w-44" />
              <Skeleton className="h-4 w-24" />
              <Skeleton className="h-4 w-16" />
            </div>
          ))}
        </div>
      ) : disconnected ? (
        <div className="px-4 py-10 text-center font-mono text-xs text-text-muted">
          Execution log unavailable while kernel telemetry is disconnected.
        </div>
      ) : tableRows.length === 0 ? (
        <div className="px-4 py-10 text-center font-mono text-xs text-text-muted">
          No tool execution records in the selected time range.
        </div>
      ) : (
        <Table>
          <TableHeader>
            {table.getHeaderGroups().map((headerGroup) => (
              <TableRow key={headerGroup.id} className="hover:bg-transparent">
                {headerGroup.headers.map((header) => {
                  const canSort = header.column.getCanSort();
                  const isNumericCol = header.id === 'durationMs';
                  return (
                    <TableHead key={header.id} className={cn(isNumericCol && 'text-right')}>
                      {canSort ? (
                        <button
                          type="button"
                          onClick={header.column.getToggleSortingHandler()}
                          className={cn(
                            'inline-flex cursor-pointer items-center gap-1 transition-colors hover:text-text-primary',
                            isNumericCol && 'ml-auto flex-row-reverse',
                          )}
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
              const item = row.original;
              const selected = selectedExecutionId === item.id;
              return (
                <TableRow
                  key={row.id}
                  tabIndex={0}
                  aria-selected={selected}
                  onClick={() => onSelectExecution(item)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      onSelectExecution(item);
                    }
                  }}
                  className={cn(
                    'cursor-pointer focus-visible:bg-hover focus-visible:outline-none',
                    selected && 'bg-active hover:bg-active',
                  )}
                >
                  {row.getAllCells().map((cell) => (
                    <TableCell
                      key={cell.id}
                      className={cn(cell.column.id === 'durationMs' && 'text-right')}
                    >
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
