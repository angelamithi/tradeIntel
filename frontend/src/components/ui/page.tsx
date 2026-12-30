import type { ReactNode } from "react";
import { errorMessage } from "@/services/errors";
import { cn } from "../utils";
import { Button } from "./button";

export function PageHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-[1.75rem] leading-tight">{title}</h1>
        {description && <p className="mt-1 max-w-[65ch] text-muted">{description}</p>}
      </div>
      {action}
    </header>
  );
}

const TONES = {
  good: "bg-teal-tint text-teal-dark",
  warn: "bg-amber-tint text-amber",
  bad: "bg-red-tint text-red",
  plain: "bg-mist text-muted",
} as const;

export function Badge({ tone = "plain", children }: { tone?: keyof typeof TONES; children: ReactNode }) {
  return (
    <span className={cn("inline-block rounded px-2 py-0.5 text-sm font-medium", TONES[tone])}>{children}</span>
  );
}

const STATUS_TONES: Record<string, keyof typeof TONES> = {
  active: "good",
  accepted: "good",
  success: "good",
  approved: "good",
  submitted: "warn",
  rejected: "bad",
  trial: "warn",
  pending: "warn",
  suspended: "bad",
  denied: "bad",
  failure: "bad",
};

export const StatusBadge = ({ status }: { status: string }) => (
  <Badge tone={STATUS_TONES[status]}>{status.charAt(0).toUpperCase() + status.slice(1)}</Badge>
);

/** Loading, error and empty states in one place, so that no screen forgets one. */
export function QueryState({
  query,
  empty,
  isEmpty,
  children,
}: {
  query: { isPending: boolean; error: unknown; refetch: () => unknown };
  isEmpty?: boolean;
  empty?: ReactNode;
  children: ReactNode;
}) {
  if (query.isPending) {
    return (
      <p role="status" className="py-10 text-muted">
        Loading
      </p>
    );
  }
  if (query.error) {
    return (
      <div role="alert" className="rounded-md bg-red-tint p-4 text-red">
        <p className="mb-3">{errorMessage(query.error)}</p>
        <Button variant="secondary" size="sm" onClick={() => query.refetch()}>
          Try again
        </Button>
      </div>
    );
  }
  if (isEmpty) return <div className="rounded-md bg-mist px-5 py-8 text-muted">{empty}</div>;
  return children;
}

export interface Column<T> {
  header: string;
  cell: (row: T) => ReactNode;
  className?: string;
}

/** A table on wide screens and labelled blocks on phones, from the same markup. */
export function DataTable<T>({
  rows,
  columns,
  rowKey,
  caption,
}: {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string;
  caption: string;
}) {
  return (
    <table className="block w-full border-t text-left md:table">
      <caption className="sr-only">{caption}</caption>
      <thead className="hidden md:table-header-group">
        <tr className="border-b">
          {columns.map((c) => (
            <th key={c.header} scope="col" className="py-2.5 pr-4 text-sm font-medium text-muted">
              {c.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="block md:table-row-group">
        {rows.map((row) => (
          <tr key={rowKey(row)} className="block border-b py-3 md:table-row md:py-0">
            {columns.map((c, i) => (
              <td
                key={c.header}
                className={cn(
                  "py-1 empty:hidden md:table-cell md:py-3 md:pr-4 md:align-top",
                  i === 0 ? "block" : "grid grid-cols-[8.5rem_1fr]",
                  c.className,
                )}
              >
                {i > 0 && <span className="text-sm leading-6 text-muted md:hidden">{c.header}</span>}
                <div>{c.cell(row)}</div>
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function LoadMore({
  query,
}: {
  query: { hasNextPage: boolean; isFetchingNextPage: boolean; fetchNextPage: () => unknown };
}) {
  if (!query.hasNextPage) return null;
  return (
    <div className="pt-4">
      <Button variant="secondary" pending={query.isFetchingNextPage} onClick={() => query.fetchNextPage()}>
        Show more
      </Button>
    </div>
  );
}
