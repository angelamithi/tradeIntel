import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { PageHeader, QueryState } from "@/components/ui/page";
import { EventList } from "@/features/audit/EventList";
import { Dashboard } from "./Dashboard";
import { useCan, useMe, useScope, useTenant } from "@/security/session";
import { api, call } from "@/services/api";

/** Shows only what is really recorded. */
export default function OverviewPage() {
  const me = useMe();
  const tenant = useTenant();
  const can = useCan();
  return (
    <>
      <PageHeader title={`Welcome, ${me.user.full_name.split(" ")[0]}`} description={`You are working in ${tenant.name}.`} />
      <div className="grid gap-10">
        {(can("survey:read_all") || can("survey:read_own") || can("opportunity:read_all") ||
          can("shipment:read_all") || can("stock:read_all") || can("accounting:read")) && <Dashboard />}
        {can("subscription:read_own") && <Seats />}
        {can("invitation:read_all") && <PendingInvitations />}
        {can("branch:read_all") && <BranchList />}
        {can("audit:read_all") && <Recent />}
      </div>
    </>
  );
}

function Seats() {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("subscription"),
    queryFn: () => call(api.GET("/api/v1/tenants/current/subscription")),
  });
  const s = query.data;
  return (
    <section>
      <h2 className="mb-2 text-lg">Seats</h2>
      <QueryState query={query}>
        {s && (
          <div className="max-w-md">
            <p className="mb-2">
              <strong>{s.seats_used}</strong> of {s.seat_limit} seats in use on the {s.plan_code} plan
            </p>
            <meter
              className="h-3 w-full"
              min={0}
              max={s.seat_limit}
              high={s.seat_limit * 0.9}
              value={s.seats_used}
              aria-label="Seats in use"
            />
          </div>
        )}
      </QueryState>
    </section>
  );
}

function PendingInvitations() {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("invitations", "pending"),
    queryFn: () =>
      call(api.GET("/api/v1/invitations", { params: { query: { pending_only: true, limit: 5 } }, }),),
  });
  const items = query.data?.items ?? [];
  return (
    <section>
      <h2 className="mb-2 text-lg">Waiting to join</h2>
      <QueryState query={query} isEmpty={items.length === 0} empty="Nobody is waiting on an invitation.">
        <ul className="mb-2 border-t">
          {items.map((i) => (
            <li key={i.id} className="flex flex-wrap justify-between gap-x-6 border-b py-2.5">
              <span className="font-medium break-all">{i.email}</span>
              <span className="text-muted">{i.roles.map((r) => r.role_name).join(", ")}</span>
            </li>
          ))}
        </ul>
        <Link to="/people?tab=invitations" className="text-teal underline underline-offset-3">
          Manage invitations
        </Link>
      </QueryState>
    </section>
  );
}

function BranchList() {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("branches", "active"),
    queryFn: () => call(api.GET("/api/v1/branches", { params: { query: { include_inactive: false, limit: 10 } }, }),),
  });
  const items = query.data?.items ?? [];
  return (
    <section>
      <h2 className="mb-2 text-lg">Branches</h2>
      <QueryState query={query} isEmpty={items.length === 0} empty="No active branches yet.">
        <ul className="border-t">
          {items.map((b) => (
            <li key={b.id} className="flex gap-4 border-b py-2.5">
              <span className="w-16 font-semibold">{b.code}</span>
              <span>
                {b.name}
                {b.town && <span className="text-muted">, {b.town}</span>}
              </span>
            </li>
          ))}
        </ul>
      </QueryState>
    </section>
  );
}

function Recent() {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("audit", "recent"),
    queryFn: () => call(api.GET("/api/v1/audit-events", { params: { query: { limit: 6 } } })),
  });
  return (
    <section>
      <h2 className="mb-2 text-lg">Latest activity</h2>
      <QueryState query={query} isEmpty={query.data?.items.length === 0} empty="Nothing has happened yet.">
        <EventList events={query.data?.items ?? []} />
      </QueryState>
    </section>
  );
}
