import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import { Field, Select } from "@/components/ui/form";
import { useCan, useScope } from "@/security/session";
import { api, call } from "@/services/api";

const PERIODS = [
  [30, "30 days"],
  [90, "90 days"],
  [180, "6 months"],
  [365, "12 months"],
] as const;

export interface Filters {
  days: number;
  category_id?: string;
  branch_id?: string;
}

/** Kept in the address, so that a filtered view survives a reload and going back. */
export function useFilters(defaultDays: number): [Filters, React.ReactNode] {
  const [params, setParams] = useSearchParams();
  const scope = useScope();
  const can = useCan();
  const days = Number(params.get("days"));
  const filters: Filters = {
    days: PERIODS.some(([d]) => d === days) ? days : defaultDays,
    category_id: params.get("category") ?? undefined,
    branch_id: params.get("branch") ?? undefined,
  };
  const categories = useQuery({
    queryKey: scope("categories"),
    queryFn: () => call(api.GET("/api/v1/categories")),
    enabled: can("catalogue:read_all"),
  });
  const branches = useQuery({
    queryKey: scope("branches", "filter"),
    queryFn: () => call(api.GET("/api/v1/branches", { params: { query: { include_inactive: false, limit: 100 } } })),
    enabled: can("branch:read_all"),
  });
  const set = (name: string, value: string) =>
    setParams(
      (p) => {
        if (value) p.set(name, value);
        else p.delete(name);
        return p;
      },
      { replace: true },
    );
  const row = (
    <div className="mb-6 grid max-w-3xl gap-4 sm:grid-cols-3">
      <Field label="Visits in the last">
        <Select value={filters.days} onChange={(e) => set("days", e.target.value)}>
          {PERIODS.map(([d, label]) => (
            <option key={d} value={d}>
              {label}
            </option>
          ))}
        </Select>
      </Field>
      {categories.data && (
        <Field label="Category">
          <Select value={filters.category_id ?? ""} onChange={(e) => set("category", e.target.value)}>
            <option value="">All categories</option>
            {categories.data.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {branches.data && branches.data.items.length > 0 && (
        <Field label="Branch">
          <Select value={filters.branch_id ?? ""} onChange={(e) => set("branch", e.target.value)}>
            <option value="">All branches</option>
            {branches.data.items.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </Select>
        </Field>
      )}
    </div>
  );
  return [filters, row];
}
