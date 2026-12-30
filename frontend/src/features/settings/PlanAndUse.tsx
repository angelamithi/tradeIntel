import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { Badge, DataTable, LoadMore, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { CHARGE, MODULES, type Module, size } from "@/features/platform/labels";
import { Row, Usage } from "@/features/platform/parts";
import { money } from "@/features/research/labels";
import { useCan, useScope } from "@/security/session";
import { api, call } from "@/services/api";
import { usePaged } from "@/services/paged";

export function PlanAndUse() {
  const can = useCan();
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("subscription"),
    queryFn: () => call(api.GET("/api/v1/tenants/current/subscription")),
  });
  const s = query.data;
  return (
    <>
      <QueryState query={query}>
        {s && (
          <dl className="max-w-2xl border-t">
            <Row label="Plan">{s.plan_name}</Row>
            {s.trial_ends_at && <Row label="Trial ends">{formatDate(s.trial_ends_at)}</Row>}
            <Row label="Seats">
              <Usage used={s.seats_used} limit={s.seat_limit} />
            </Row>
            <Row label="Files">
              <Usage used={s.storage_used_bytes} limit={s.storage_mb * 1024 * 1024} show={size} />
            </Row>
            <Row label="Assistant tokens this month">
              <Usage used={s.ai_tokens_used} limit={s.ai_monthly_tokens} />
            </Row>
            {s.modules_off.length > 0 && (
              <Row label="Not in your plan">{s.modules_off.map((m) => MODULES[m as Module] ?? m).join(", ")}</Row>
            )}
          </dl>
        )}
      </QueryState>
      <p className="mt-3 max-w-prose text-muted">To change the plan, contact TradeIntel.</p>
      <OwnCharges />
      {can("tenant:export") && (
        <section className="mt-10 max-w-2xl">
          <h2 className="text-lg">Your records</h2>
          <p className="mt-1 max-w-prose text-muted">
            Take a copy of everything that was recorded here{can("tenant:close") && ", or close the organisation"}.
          </p>
          <Link to="/leaving" className="mt-2 inline-block text-teal underline underline-offset-3">
            {can("tenant:close") ? "Take a copy or close" : "Take a copy"}
          </Link>
        </section>
      )}
    </>
  );
}

function OwnCharges() {
  const scope = useScope();
  const query = usePaged(scope("own-charges"), (cursor) =>
    call(api.GET("/api/v1/tenants/current/charges", { params: { query: { cursor } } })),
  );
  return (
    <section className="mt-10 max-w-3xl">
      <h2 className="mb-3 text-lg">What you owe for TradeIntel</h2>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="Nothing was charged yet.">
        <DataTable
          caption="Charges"
          rows={query.rows}
          rowKey={(c) => c.id}
          columns={[
            {
              header: "Charge",
              cell: (c) => (
                <>
                  <strong>{c.number}</strong>
                  <span className="block text-sm text-muted">{c.description}</span>
                </>
              ),
            },
            { header: "Amount", cell: (c) => money(c.amount, c.currency) },
            { header: "Due on", cell: (c) => formatDate(c.due_on) },
            { header: "Status", cell: (c) => <Badge tone={CHARGE[c.status][1]}>{CHARGE[c.status][0]}</Badge> },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
    </section>
  );
}
