import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { PageHeader, QueryState, StatusBadge } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { BUSINESS_TYPES } from "@/features/research/labels";
import { NoticeText } from "@/features/privacy/Notice";
import { useCan, useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { CustomerAccount } from "@/features/sales/CustomerAccount";
import { CustomerPicker } from "@/features/sales/SaleForm";
import { AssignForm } from "./CustomersPage";

type Customer = Schemas["CustomerOut"];
type Open = "edit" | "merge" | "contact" | "assign" | "erase";

export default function CustomerPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("customer", id),
    queryFn: () => call(api.GET("/api/v1/customers/{customer_id}", { params: { path: { customer_id: id } } })),
  });
  return <QueryState query={query}>{query.data && <Detail customer={query.data} />}</QueryState>;
}

function Detail({ customer: c }: { customer: Customer }) {
  const can = useCan();
  const scope = useScope();
  const [open, setOpen] = useState<Open>();
  const close = () => setOpen(undefined);
  const surveys = useQuery({
    queryKey: scope("surveys", "customer", c.id),
    queryFn: () => call(api.GET("/api/v1/surveys", { params: { query: { customer_id: c.id } } })),
    enabled: can("survey:read_own") || can("survey:read_all"),
  });
  const place = [c.town, c.area, c.landmark].filter(Boolean).join(", ");
  return (
    <div className="max-w-3xl">
      <PageHeader
        title={c.name}
        description={`${BUSINESS_TYPES[c.business_type]} in ${place}`}
        action={<StatusBadge status={c.status} />}
      />
      <div className="mb-8 flex flex-wrap gap-3">
        {can("customer:update") && (
          <Button variant="secondary" onClick={() => setOpen("edit")}>
            Edit
          </Button>
        )}
        {can("assignment:manage") && can("membership:read_all") && (
          <Button variant="secondary" onClick={() => setOpen("assign")}>
            Assign to someone
          </Button>
        )}
        {can("customer:update") && can("customer:read_all", c.branch_id ?? undefined) && c.status !== "archived" && (
          <Button variant="secondary" onClick={() => setOpen("merge")}>
            Recorded twice
          </Button>
        )}
        {can("privacy:manage") && (
          <Button variant="secondary" className="text-red" onClick={() => setOpen("erase")}>
            Erase personal details
          </Button>
        )}
      </div>
      <div className="grid gap-9">
        {can("sale:read") && <CustomerAccount id={c.id} />}
        {c.contacts && (
          <section>
            <h2 className="mb-2 text-lg">People</h2>
            {c.contacts.length === 0 ? (
              <p className="mb-3 text-muted">Nobody recorded.</p>
            ) : (
              <ul className="mb-3 border-t">
                {c.contacts.map((p) => (
                  <li key={p.id} className="border-b py-2.5">
                    <strong>{p.name ?? "Name not given"}</strong>
                    {p.job_role && <span className="text-muted">, {p.job_role}</span>}
                    {p.phone && (
                      <a href={`tel:${p.phone}`} className="block text-teal underline underline-offset-3">
                        {p.phone}
                      </a>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {c.contacts.length < 3 && (
              <Button variant="link" onClick={() => setOpen("contact")}>
                Add a person
              </Button>
            )}
          </section>
        )}
        <section>
          <h2 className="mb-2 text-lg">Location</h2>
          <p>
            {c.latitude && c.longitude ? (
              <>
                {c.latitude}, {c.longitude}
                {c.location_is_approximate && <span className="text-muted">, kept only approximately by now</span>}
              </>
            ) : (
              <span className="text-muted">Not recorded.</span>
            )}
          </p>
        </section>
        {surveys.data && (
          <section>
            <h2 className="mb-2 text-lg">Surveys</h2>
            {surveys.data.items.length === 0 ? (
              <p className="text-muted">None yet.</p>
            ) : (
              <ul className="border-t">
                {surveys.data.items.map((s) => (
                  <li key={s.id} className="flex flex-wrap justify-between gap-x-6 border-b py-2.5">
                    <Link to={`/research/${s.id}`} className="font-medium text-teal underline underline-offset-3">
                      {formatDate(s.visited_at)}, {s.marketer_name}
                    </Link>
                    <StatusBadge status={s.status} />
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
      </div>
      <Dialog open={open === "edit"} onOpenChange={close} title="Edit customer">
        <EditForm customer={c} onDone={close} />
      </Dialog>
      <Dialog open={open === "contact"} onOpenChange={close} title="Add a person">
        <ContactForm customer={c} onDone={close} />
      </Dialog>
      <Dialog open={open === "assign"} onOpenChange={close} title={`Assign ${c.name}`}>
        <AssignForm customerId={c.id} onDone={close} />
      </Dialog>
      <Dialog
        open={open === "merge"}
        onOpenChange={close}
        title={`${c.name} was recorded twice`}
        description="Choose the record to keep. Surveys, people and follow-ups move there, and this one is archived. This cannot be undone."
      >
        <MergeForm customer={c} onDone={close} />
      </Dialog>
      <Dialog
        open={open === "erase"}
        onOpenChange={close}
        title="Erase personal details"
        description="Deletes the people and the location of this customer for good. The business and its prices stay."
      >
        <EraseForm customer={c} onDone={close} />
      </Dialog>
    </div>
  );
}

function MergeForm({ customer: c, onDone }: { customer: Customer; onDone: () => void }) {
  const go = useNavigate();
  const [into, setInto] = useState("");
  const refresh = useRefresh(c.id, onDone);
  const merge = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/customers/{customer_id}/merge", {
          params: { path: { customer_id: c.id } },
          body: { into_id: into },
        }),
      ),
    onSuccess: async (kept) => {
      await refresh("Customers merged");
      go(`/customers/${kept.id}`);
    },
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        merge.mutate();
      }}
    >
      <CustomerPicker value={into} onChange={setInto} />
      <FormError error={merge.error} />
      <Button type="submit" variant="danger" className="justify-self-start" pending={merge.isPending}>
        Merge into this one
      </Button>
    </form>
  );
}

function useRefresh(id: string, onDone: () => void) {
  const client = useQueryClient();
  const scope = useScope();
  return async (message: string) => {
    await client.invalidateQueries({ queryKey: scope("customer", id) });
    await client.invalidateQueries({ queryKey: scope("customers") });
    toast.success(message);
    onDone();
  };
}

function EditForm({ customer: c, onDone }: { customer: Customer; onDone: () => void }) {
  const [form, setForm] = useState({
    name: c.name,
    business_type: c.business_type,
    town: c.town,
    area: c.area,
    landmark: c.landmark,
    status: c.status,
  });
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const refresh = useRefresh(c.id, onDone);
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PATCH("/api/v1/customers/{customer_id}", {
          params: { path: { customer_id: c.id } },
          body: { ...(form as Partial<Schemas["CustomerPatch"]>), version: c.version },
        }),
      ),
    onSuccess: () => refresh("Customer saved"),
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Business name">
        <Input required minLength={2} maxLength={120} value={form.name} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Type">
          <Select value={form.business_type} onChange={(e) => set({ business_type: e.target.value })}>
            {Object.entries(BUSINESS_TYPES).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Status">
          <Select value={form.status} onChange={(e) => set({ status: e.target.value })}>
            <option value="prospect">Prospect</option>
            <option value="active">Active</option>
            <option value="archived">Archived</option>
          </Select>
        </Field>
        <Field label="Town">
          <Input required minLength={2} maxLength={120} value={form.town} onChange={(e) => set({ town: e.target.value })} />
        </Field>
        <Field label="Area or street">
          <Input maxLength={120} value={form.area} onChange={(e) => set({ area: e.target.value })} />
        </Field>
      </div>
      <Field label="Landmark">
        <Input maxLength={120} value={form.landmark} onChange={(e) => set({ landmark: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" pending={save.isPending}>
        Save customer
      </Button>
    </form>
  );
}

function ContactForm({ customer: c, onDone }: { customer: Customer; onDone: () => void }) {
  const [form, setForm] = useState({ name: "", job_role: "", phone: "", notice_given: false });
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const refresh = useRefresh(c.id, onDone);
  const scope = useScope();
  const notices = useQuery({
    queryKey: scope("privacy-notices"),
    queryFn: () => call(api.GET("/api/v1/privacy/notices")),
  });
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/v1/customers/{customer_id}/contacts", {
          params: { path: { customer_id: c.id } },
          body: {
            contacts: [
              ...(c.contacts ?? []).map(({ name, job_role, phone }) => ({ name, job_role, phone, notice_given: true })),
              { ...form, name: form.name || null, job_role: form.job_role || null, phone: form.phone || null },
            ],
          },
        }),
      ),
    onSuccess: () => refresh("Person added"),
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Name">
        <Input required={!form.phone} maxLength={120} value={form.name} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <Field label="Role (optional)">
        <Input maxLength={120} value={form.job_role} onChange={(e) => set({ job_role: e.target.value })} />
      </Field>
      <Field label="Phone (optional)">
        <Input type="tel" minLength={7} maxLength={20} value={form.phone} onChange={(e) => set({ phone: e.target.value })} />
      </Field>
      <NoticeText notices={notices.data} />
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          required
          className="mt-0.5 size-5 shrink-0 accent-teal"
          checked={form.notice_given}
          onChange={(e) => set({ notice_given: e.target.checked })}
        />
        They were told who keeps their details, why, and that they can ask to have them deleted
      </label>
      <FormError error={save.error} />
      <Button type="submit" pending={save.isPending}>
        Add person
      </Button>
    </form>
  );
}

function EraseForm({ customer: c, onDone }: { customer: Customer; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const refresh = useRefresh(c.id, onDone);
  const erase = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/privacy/customers/{customer_id}/erase-people", {
          params: { path: { customer_id: c.id } },
          body: { reason },
        }),
      ),
    onSuccess: () => refresh("Personal details erased"),
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        erase.mutate();
      }}
    >
      <Field label="Reason" hint="Kept in the activity log. Do not write a person's name here.">
        <Textarea required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <FormError error={erase.error} />
      <Button type="submit" variant="danger" pending={erase.isPending}>
        Erase for good
      </Button>
    </form>
  );
}
