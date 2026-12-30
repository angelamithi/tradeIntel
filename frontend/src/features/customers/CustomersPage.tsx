import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { DataTable, LoadMore, PageHeader, QueryState, StatusBadge } from "@/components/ui/page";
import { cn, formatDate } from "@/components/utils";
import { BUSINESS_TYPES } from "@/features/research/labels";
import { useCan, useScope } from "@/security/session";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { ApiError, errorMessage } from "@/services/errors";
import { usePaged } from "@/services/paged";

export default function CustomersPage() {
  const can = useCan();
  const [params, setParams] = useSearchParams();
  const [adding, setAdding] = useState(false);
  const assignments = can("assignment:read_all");
  const tab = assignments && params.get("tab") === "assignments" ? "assignments" : "customers";
  return (
    <>
      <PageHeader
        title="Customers"
        description="Businesses that buy or may buy."
        action={
          tab === "customers"
            ? can("customer:create") && <Button onClick={() => setAdding(true)}>Add customer</Button>
            : null
        }
      />
      {assignments && (
        <nav aria-label="Customers" className="mb-5 flex gap-6 border-b">
          {(["customers", "assignments"] as const).map((id) => (
            <button
              key={id}
              type="button"
              aria-current={tab === id ? "page" : undefined}
              onClick={() => setParams({ tab: id }, { replace: true })}
              className={cn(
                "-mb-px min-h-11 cursor-pointer border-b-3 border-transparent font-medium text-muted hover:text-ink",
                tab === id && "border-teal text-ink",
              )}
            >
              {id === "customers" ? "Businesses" : "Who looks after whom"}
            </button>
          ))}
        </nav>
      )}
      {tab === "customers" ? <CustomerList /> : <Assignments />}
      <Dialog open={adding} onOpenChange={setAdding} title="Add customer">
        <AddCustomer />
      </Dialog>
    </>
  );
}

function CustomerList() {
  const scope = useScope();
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const query = usePaged(scope("customers", q), (cursor) =>
    call(api.GET("/api/v1/customers", { params: { query: { cursor, q: q || undefined } } })),
  );
  return (
    <>
      <div className="mb-5 max-w-sm">
        <Field label="Search by name">
          <Input type="search" maxLength={100} value={search} onChange={(e) => setSearch(e.target.value)} />
        </Field>
      </div>
      <QueryState
        query={query}
        isEmpty={query.rows.length === 0}
        empty={q ? "No customer matches." : "No customers yet. They are added here or during a survey."}
      >
        <DataTable
          caption="Customers"
          rows={query.rows}
          rowKey={(c) => c.id}
          columns={[
            {
              header: "Name",
              cell: (c) => (
                <Link to={`/customers/${c.id}`} className="font-semibold text-teal underline underline-offset-3">
                  {c.name}
                </Link>
              ),
            },
            { header: "Type", cell: (c) => BUSINESS_TYPES[c.business_type] },
            { header: "Town", cell: (c) => (c.area ? `${c.town}, ${c.area}` : c.town) },
            { header: "Status", cell: (c) => <StatusBadge status={c.status} /> },
            { header: "Last activity", cell: (c) => formatDate(c.last_activity_at) },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}

function AddCustomer() {
  const client = useQueryClient();
  const scope = useScope();
  const navigate = useNavigate();
  const [form, setForm] = useState({ name: "", business_type: "retailer", town: "", area: "" });
  const [key, setKey] = useState(newIdempotencyKey);
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const add = useMutation({
    mutationFn: (confirm: boolean) =>
      call(
        api.POST("/api/v1/customers", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            ...form,
            business_type: form.business_type as Schemas["CustomerIn"]["business_type"],
            landmark: "",
            contacts: [],
            confirm_similar: confirm,
          },
        }),
      ),
    onSuccess: async (c) => {
      await client.invalidateQueries({ queryKey: scope("customers") });
      toast.success("Customer added");
      await navigate(`/customers/${c.id}`);
    },
    onError: (e) => e instanceof ApiError && setKey(newIdempotencyKey()),
  });
  const similar =
    add.error instanceof ApiError && add.error.code === "similar_customer"
      ? (add.error.extra.similar as { id: string; name: string; town: string }[])
      : null;
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        add.mutate(false);
      }}
    >
      <Field label="Business name">
        <Input required minLength={2} maxLength={120} value={form.name} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <Field label="Type">
        <Select value={form.business_type} onChange={(e) => set({ business_type: e.target.value })}>
          {Object.entries(BUSINESS_TYPES).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </Select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Town">
          <Input required minLength={2} maxLength={120} value={form.town} onChange={(e) => set({ town: e.target.value })} />
        </Field>
        <Field label="Area or street (optional)">
          <Input maxLength={120} value={form.area} onChange={(e) => set({ area: e.target.value })} />
        </Field>
      </div>
      {similar ? (
        <div role="alert" className="grid gap-3 rounded-md bg-amber-tint px-4 py-3 text-amber">
          <p>This looks like a business that is already recorded:</p>
          <ul className="font-semibold">
            {similar.map((s) => (
              <li key={s.id}>
                {s.name}, {s.town}
              </li>
            ))}
          </ul>
          <Button variant="secondary" className="justify-self-start" onClick={() => add.mutate(true)}>
            It is a different one, add it
          </Button>
        </div>
      ) : (
        <FormError error={add.error} />
      )}
      <Button type="submit" pending={add.isPending}>
        Add customer
      </Button>
    </form>
  );
}

function Assignments() {
  const scope = useScope();
  const can = useCan();
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  const query = usePaged(scope("assignments"), (cursor) =>
    call(api.GET("/api/v1/assignments", { params: { query: { cursor } } })),
  );
  const end = useMutation({
    mutationFn: (id: string) =>
      call(api.POST("/api/v1/assignments/{assignment_id}/end", { params: { path: { assignment_id: id } } })),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("assignments") });
      toast.success("Assignment ended");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      {can("assignment:manage") && can("membership:read_all") && (
        <Button className="mb-5" onClick={() => setAdding(true)}>
          Assign a town
        </Button>
      )}
      <QueryState
        query={query}
        isEmpty={query.rows.length === 0}
        empty="Nobody is assigned yet. Marketers then see only the customers they added themselves."
      >
        <DataTable
          caption="Assignments"
          rows={query.rows}
          rowKey={(a) => a.id}
          columns={[
            { header: "Person", cell: (a) => <strong>{a.member_name}</strong> },
            { header: "Looks after", cell: (a) => a.customer_name ?? `Everyone in ${a.town}` },
            { header: "Since", cell: (a) => formatDate(a.created_at) },
            {
              header: "Actions",
              cell: (a) =>
                can("assignment:manage") && (
                  <Button
                    variant="link"
                    disabled={end.isPending}
                    aria-label={`End assignment of ${a.member_name} to ${a.customer_name ?? a.town}`}
                    onClick={() => end.mutate(a.id)}
                  >
                    End
                  </Button>
                ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={adding} onOpenChange={setAdding} title="Assign a town">
        <AssignForm onDone={() => setAdding(false)} />
      </Dialog>
    </>
  );
}

export function AssignForm({ customerId, onDone }: { customerId?: string; onDone: () => void }) {
  const scope = useScope();
  const client = useQueryClient();
  const [member, setMember] = useState("");
  const [town, setTown] = useState("");
  const members = useQuery({
    queryKey: scope("members", "for-assignment"),
    queryFn: () => call(api.GET("/api/v1/memberships", { params: { query: { limit: 100 } } })),
  });
  const assign = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/assignments", {
          body: { membership_id: member, ...(customerId ? { customer_id: customerId } : { town }) },
        }),
      ),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("assignments") });
      toast.success("Assigned");
      onDone();
    },
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        assign.mutate();
      }}
    >
      <Field label="Person">
        <Select required value={member} onChange={(e) => setMember(e.target.value)}>
          <option value="" disabled>
            Choose
          </option>
          {members.data?.items
            .filter((m) => m.status === "active")
            .map((m) => (
              <option key={m.id} value={m.id}>
                {m.full_name}, {m.roles.map((r) => r.role_name).join(", ")}
              </option>
            ))}
        </Select>
      </Field>
      {!customerId && (
        <Field label="Town" hint="Includes customers added there later">
          <Input required minLength={2} maxLength={120} value={town} onChange={(e) => setTown(e.target.value)} />
        </Field>
      )}
      <FormError error={assign.error} />
      <Button type="submit" pending={assign.isPending}>
        Assign
      </Button>
    </form>
  );
}
