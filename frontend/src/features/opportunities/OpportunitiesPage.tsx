import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { formatDateTime } from "@/components/utils";
import { amount, estimate } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { errorMessage } from "@/services/errors";
import { usePaged } from "@/services/paged";
import { Assumptions } from "./Assumptions";
import { ScoreBar } from "./ScoreBar";
import { type Filters, useFilters } from "./filters";
import { COMPONENTS, NOTES, plain } from "./labels";

const TABS = { ranking: "Ranking", saved: "Saved lists", assumptions: "Weights and assumptions" };

export default function OpportunitiesPage() {
  const [tab, setTab] = useTab(TABS, "ranking");
  return (
    <>
      <PageHeader
        title="Opportunities"
        description="Products worth importing, worked out from approved surveys and supplier offers. Surveyed demand is what buyers estimate, not what they ordered."
      />
      <Tabs label="Opportunities" tabs={TABS} current={tab} onChange={setTab} />
      {tab === "ranking" && <RankingTab />}
      {tab === "saved" && <Saved />}
      {tab === "assumptions" && <Assumptions />}
    </>
  );
}

export const CONFIDENCE = {
  low: ["bad", "Low confidence"],
  medium: ["warn", "Medium confidence"],
  high: ["good", "High confidence"],
} as const;

function RankingTab() {
  const { timezone } = useTenant();
  const [filters, controls] = useFilters(180);
  const scope = useScope();
  const can = useCan();
  const [saving, setSaving] = useState(false);
  const query = useQuery({
    queryKey: scope("opportunities", filters),
    queryFn: () => call(api.GET("/api/v1/opportunities", { params: { query: filters } })),
  });
  const download = useMutation({
    mutationFn: async () => {
      const csv = await call(api.GET("/api/v1/opportunities/export", { params: { query: filters }, parseAs: "text" }));
      const url = URL.createObjectURL(new Blob([csv as unknown as string], { type: "text/csv" }));
      Object.assign(document.createElement("a"), { href: url, download: "opportunities.csv" }).click();
      URL.revokeObjectURL(url);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const r = query.data;
  return (
    <>
      {controls}
      <QueryState
        query={query}
        isEmpty={r?.total === 0}
        empty="No approved surveys of catalogue products in this period. Approve surveys under Research first."
      >
        {r && (
          <>
            <div className="mb-4 flex flex-wrap items-center gap-3">
              {can("opportunity:manage") && (
                <Button variant="secondary" onClick={() => setSaving(true)}>
                  Save this list
                </Button>
              )}
              {can("opportunity:export") && (
                <Button variant="secondary" pending={download.isPending} onClick={() => download.mutate()}>
                  Export as CSV
                </Button>
              )}
              <p className="text-muted">
                {r.total > r.items.length && `The best ${r.items.length} of ${r.total} products. `}
                Worked out {formatDateTime(r.calculated_at, timezone)}
              </p>
            </div>
            <RankingTable ranking={r} />
          </>
        )}
      </QueryState>
      <Dialog
        open={saving}
        onOpenChange={setSaving}
        title="Save this list"
        description="Keeps the ranking with all its figures and assumptions as they are now."
      >
        <SaveForm filters={filters} onDone={() => setSaving(false)} />
      </Dialog>
    </>
  );
}

export function RankingTable({ ranking, linked = true }: { ranking: Schemas["Ranking"]; linked?: boolean }) {
  const { search } = useLocation();
  const currency = ranking.base_currency;
  return (
    <DataTable
      caption="Ranked products"
      rows={ranking.items}
      rowKey={(o) => o.variant_id}
      columns={[
        {
          header: "Product",
          className: "md:w-[30%]",
          cell: (o) => (
            <div className="flex gap-3">
              <span className="w-6 shrink-0 text-right text-lg leading-6 font-semibold text-muted tabular-nums">{o.rank}</span>
              <div>
                {linked ? (
                  <Link
                    to={{ pathname: `/opportunities/${o.variant_id}`, search }}
                    className="font-semibold text-teal underline underline-offset-3"
                  >
                    {o.product}
                  </Link>
                ) : (
                  <strong>{o.product}</strong>
                )}
                <span className="block text-sm text-muted">{o.category}</span>
                {o.flags.map((f) => (
                  <span key={f} className="mt-1 block text-sm text-amber">
                    {NOTES[f] ?? f}
                  </span>
                ))}
              </div>
            </div>
          ),
        },
        {
          header: "Score",
          cell: (o) => (
            <>
              <ScoreBar score={o.score} best={o.score_if_unknowns_are_perfect} />
              {o.missing.length > 0 && (
                <span className="mt-1.5 block text-sm text-muted">
                  Unknown: {o.missing.map((m) => (COMPONENTS[m] ?? m).toLowerCase()).join(", ")}
                </span>
              )}
            </>
          ),
        },
        {
          header: "Evidence",
          cell: (o) => (
            <>
              <Badge tone={CONFIDENCE[o.confidence][0]}>{CONFIDENCE[o.confidence][1]}</Badge>
              <span className="mt-1 block text-sm text-muted">
                {o.businesses} {o.businesses === 1 ? "business" : "businesses"}
              </span>
            </>
          ),
        },
        {
          header: "Margin",
          className: "tabular-nums",
          cell: (o) => (
            <>
              <strong>{plain(o.margin_percent, "%")}</strong>
              {o.net_price && (
                <span className="block text-sm text-muted">
                  Price {estimate(o.net_price, currency)}
                  {o.unit_cost && <>, cost {estimate(o.unit_cost, currency)}</>}
                </span>
              )}
            </>
          ),
        },
        {
          header: "Demand a month",
          className: "tabular-nums",
          cell: (o) => (o.monthly_demand ? amount(o.monthly_demand, o.base_unit_code) : <span className="text-muted">Not known</span>),
        },
      ]}
    />
  );
}

function SaveForm({ filters, onDone }: { filters: Filters; onDone: () => void }) {
  const client = useQueryClient();
  const scope = useScope();
  const [name, setName] = useState("");
  const [key] = useState(newIdempotencyKey);
  const save = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/opportunities/snapshots", {
          body: { name, ...filters },
          params: { header: { "Idempotency-Key": key } },
        }),
      ),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("snapshots") });
      toast.success("List saved");
      onDone();
    },
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Name" hint="For example January shortlist">
        <Input required minLength={2} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save list
      </Button>
    </form>
  );
}

function Saved() {
  const scope = useScope();
  const { timezone } = useTenant();
  const [open, setOpen] = useState<string>();
  const query = usePaged(scope("snapshots"), (cursor) =>
    call(api.GET("/api/v1/opportunities/snapshots", { params: { query: { cursor } } })),
  );
  const detail = useQuery({
    queryKey: scope("snapshot", open),
    queryFn: () =>
      call(api.GET("/api/v1/opportunities/snapshots/{snapshot_id}", { params: { path: { snapshot_id: open ?? "" } } })),
    enabled: !!open,
  });
  const s = detail.data;
  if (open)
    return (
      <>
        <Button variant="link" onClick={() => setOpen(undefined)}>
          All saved lists
        </Button>
        <QueryState query={detail}>
          {s && (
            <>
              <h2 className="mt-3 text-xl">{s.name}</h2>
              <p className="mt-1 mb-4 text-muted">
                As it was on {formatDateTime(s.created_at, timezone)}. Visits of {s.ranking.days} days, assumptions version{" "}
                {s.setup_version}. Nothing here changes any more.
              </p>
              <RankingTable ranking={s.ranking} linked={false} />
            </>
          )}
        </QueryState>
      </>
    );
  return (
    <QueryState
      query={query}
      isEmpty={query.rows.length === 0}
      empty="No saved lists. Save a ranking to compare it with later ones."
    >
      <DataTable
        caption="Saved lists"
        rows={query.rows}
        rowKey={(r) => r.id}
        columns={[
          {
            header: "Name",
            cell: (r) => (
              <Button variant="link" onClick={() => setOpen(r.id)}>
                {r.name}
              </Button>
            ),
          },
          { header: "Products", cell: (r) => r.products, className: "tabular-nums" },
          { header: "Saved by", cell: (r) => r.created_by_name },
          { header: "Saved", cell: (r) => formatDateTime(r.created_at, timezone) },
        ]}
      />
      <LoadMore query={query} />
    </QueryState>
  );
}
