import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { Form, MoneyField } from "@/features/finance/forms";
import { MONEY, problem } from "@/features/finance/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";

const CODE = "[A-Za-z0-9._-]{1,40}";

export default function ConnectionsPage() {
  const can = useCan();
  return (
    <>
      <PageHeader title="Connections" description="Tax authority and payment providers." />
      <p className="mb-8 max-w-[70ch] rounded-md bg-amber-tint px-4 py-3 text-amber">
        Only sandboxes exist today. Nothing here reaches KRA eTIMS, Safaricom or a bank, and no answer of a sandbox counts for
        tax. Keep issuing tax invoices in your eTIMS system.
      </p>
      <Fiscal />
      {can("connection:manage") && <Payments />}
    </>
  );
}

function Fiscal() {
  const can = useCan();
  const scope = useScope();
  const query = useQuery({ queryKey: scope("fiscal-connection"), queryFn: () => call(api.GET("/api/v1/fiscal-connection")) });
  const s = query.data;
  const manage = can("connection:manage");
  const toggle = useAction(
    (is_active: boolean) => call(api.PUT("/api/v1/fiscal-connection", { body: { is_active } })),
    "Connection changed",
  );
  return (
    <section>
      <h2 className="mb-3 text-xl">Tax authority</h2>
      <QueryState query={query}>
        {s && (
          <>
            <p className="mb-4 flex flex-wrap items-center gap-3">
              <Badge tone={s.is_active ? "warn" : "plain"}>{s.is_active ? "Sandbox is on" : "Off"}</Badge>
              {s.is_active
                ? "New invoices and credit notes go to the sandbox."
                : "Invoices stay in TradeIntel."}
              {manage && (s.is_active || s.can_activate) && (
                <Button size="sm" variant="secondary" pending={toggle.isPending} onClick={() => toggle.mutate(!s.is_active)}>
                  {s.is_active ? "Turn off" : "Turn the sandbox on"}
                </Button>
              )}
            </p>
            <FormError error={toggle.error} />
            {manage && <Codes s={s} />}
            <Submissions />
          </>
        )}
      </QueryState>
    </section>
  );
}

function Codes({ s }: { s: Schemas["FiscalOut"] }) {
  const [asking, setAsking] = useState<{ tax?: string; sku?: string }>();
  return (
    <div className="mb-8">
      <h3 className="mb-2 text-lg">Codes of the authority</h3>
      <p className="mb-3 max-w-[65ch] text-muted">
        An authority knows your tax codes and products by its own codes. Take them from its lists.
      </p>
      <ul className="grid max-w-xl gap-2">
        {Object.entries(s.tax_codes).map(([ours, theirs]) => (
          <li key={ours} className="flex items-center justify-between gap-3 border-b pb-2">
            <span>
              Tax code <strong>{ours}</strong>: {theirs ?? <span className="text-red">missing</span>}
            </span>
            <Button size="sm" variant="ghost" aria-label={`Set code for tax ${ours}`} onClick={() => setAsking({ tax: ours })}>
              Set
            </Button>
          </li>
        ))}
        {s.products_without_code.map((sku) => (
          <li key={sku} className="flex items-center justify-between gap-3 border-b pb-2">
            <span>
              Product <strong>{sku}</strong>: <span className="text-red">missing</span>
            </span>
            <Button size="sm" variant="ghost" aria-label={`Set code for ${sku}`} onClick={() => setAsking({ sku })}>
              Set
            </Button>
          </li>
        ))}
      </ul>
      <Dialog open={!!asking} onOpenChange={() => setAsking(undefined)} title={`Code for ${asking?.tax ?? asking?.sku ?? ""}`}>
        {asking && <CodeForm {...asking} onDone={() => setAsking(undefined)} />}
      </Dialog>
    </div>
  );
}

function CodeForm({ tax, sku, onDone }: { tax?: string; sku?: string; onDone: () => void }) {
  const [code, setCode] = useState("");
  const save = useAction(
    async () => {
      let variant_id: string | null = null;
      if (sku) {
        const found = await call(api.GET("/api/v1/variants", { params: { query: { q: sku } } }));
        variant_id = found.find((v) => v.sku === sku)?.id ?? null;
      }
      await call(api.PUT("/api/v1/fiscal-codes", { body: { tax_code: tax ?? null, variant_id, code } }));
    },
    "Code saved",
    onDone,
  );
  return (
    <Form action={save} submit="Save code">
      <Field label="Code of the authority">
        <Input required pattern={CODE} value={code} onChange={(e) => setCode(e.target.value)} />
      </Field>
    </Form>
  );
}

const SENT = { pending: ["On its way", "warn"], accepted: ["Accepted", "good"], failed: ["Not accepted", "bad"] } as const;

function Submissions() {
  const scope = useScope();
  const { timezone } = useTenant();
  const query = usePaged(scope("fiscal-submissions"), (cursor) =>
    call(api.GET("/api/v1/fiscal-submissions", { params: { query: { cursor } } })),
  );
  const retry = useAction(
    (id: string) =>
      call(api.POST("/api/v1/fiscal-submissions/{submission_id}/retry", { params: { path: { submission_id: id } } })),
    "Sent again",
  );
  if (query.rows.length === 0) return null;
  return (
    <>
      <h3 className="mb-2 text-lg">Documents sent</h3>
      <FormError error={retry.error} />
      <DataTable
        caption="Documents sent"
        rows={query.rows}
        rowKey={(r) => r.id}
        columns={[
          {
            header: "Document",
            cell: (r) => (
              <>
                <strong className="font-medium">{r.document_number}</strong>
                <span className="block text-sm text-muted">{formatDateTime(r.created_at, timezone)}</span>
              </>
            ),
          },
          {
            header: "Result",
            cell: (r) => (
              <>
                <Badge tone={SENT[r.status][1]}>{SENT[r.status][0]}</Badge>
                {r.is_sandbox && <span className="block text-sm text-muted">Sandbox, does not count for tax</span>}
              </>
            ),
          },
          {
            header: "Details",
            cell: (r) => r.reference ?? [problem(r.problem), r.missing.join(", ")].filter(Boolean).join(": "),
          },
          {
            header: "",
            cell: (r) =>
              r.status === "failed" || (r.status === "pending" && r.attempts > 5) ? (
                <Button size="sm" variant="secondary" aria-label={`Send ${r.document_number} again`} onClick={() => retry.mutate(r.id)}>
                  Send again
                </Button>
              ) : null,
          },
        ]}
      />
      <LoadMore query={query} />
    </>
  );
}

type Connection = Schemas["ConnectionOut"];

function Payments() {
  const scope = useScope();
  const [adding, setAdding] = useState(false);
  const [secret, setSecret] = useState<Schemas["ConnectionCreated"]>();
  const [closing, setClosing] = useState<Connection>();
  const [trying, setTrying] = useState<Connection>();
  const query = useQuery({
    queryKey: scope("payment-connections"),
    queryFn: () => call(api.GET("/api/v1/payment-connections")),
  });
  const close = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/payment-connections/{connection_id}/close", {
          params: { path: { connection_id: closing?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Connection closed",
    () => setClosing(undefined),
  );
  return (
    <section className="mt-12 border-t pt-8">
      <h2 className="mb-2 text-xl">Payments of customers</h2>
      <p className="mb-4 max-w-[70ch] text-muted">
        A provider reports each payment to an address of its own and signs the message. A payment that names one of your
        invoices or orders is recorded by itself. All others wait under Money, Reported payments.
      </p>
      <QueryState query={query} isEmpty={query.data?.length === 0} empty="No connection yet.">
        <DataTable
          caption="Payment connections"
          rows={query.data ?? []}
          rowKey={(c) => c.id}
          columns={[
            {
              header: "Connection",
              cell: (c) => (
                <>
                  <strong className="font-medium">{c.name}</strong> {c.is_sandbox && <Badge tone="warn">Sandbox</Badge>}{" "}
                  {!c.is_active && <Badge>Closed</Badge>}
                  <span className="block text-sm text-muted">
                    {c.created_by_name}, {formatDate(c.created_at)}
                  </span>
                </>
              ),
            },
            { header: "Address", cell: (c) => <code className="text-sm break-all">{c.address}</code> },
            {
              header: "",
              cell: (c) =>
                c.is_active ? (
                  <span className="inline-flex flex-wrap gap-2">
                    {c.is_sandbox && (
                      <Button size="sm" variant="secondary" aria-label={`Try ${c.name}`} onClick={() => setTrying(c)}>
                        Make up a payment
                      </Button>
                    )}
                    <Button size="sm" variant="ghost" aria-label={`Close ${c.name}`} onClick={() => setClosing(c)}>
                      Close
                    </Button>
                  </span>
                ) : null,
            },
          ]}
        />
      </QueryState>
      <Button className="mt-4" variant="secondary" onClick={() => setAdding(true)}>
        Add sandbox connection
      </Button>
      <Dialog open={adding} onOpenChange={setAdding} title="Add sandbox connection">
        <AddForm onDone={(c) => (setAdding(false), setSecret(c))} />
      </Dialog>
      <Dialog
        open={!!secret}
        onOpenChange={() => setSecret(undefined)}
        title="Secret of the connection"
        description="Shown this once. Whoever has it can report payments, so give it only to the provider."
      >
        <code className="block rounded-md bg-mist p-3 break-all">{secret?.secret}</code>
        <Button className="mt-4" onClick={() => setSecret(undefined)}>
          I have stored it
        </Button>
      </Dialog>
      <Dialog
        open={!!trying}
        onOpenChange={() => setTrying(undefined)}
        title="Make up a payment"
        description="It is recorded like a real one, so reverse it afterwards."
      >
        {trying && <TryForm id={trying.id} onDone={() => setTrying(undefined)} />}
      </Dialog>
      <ReasonDialog
        open={!!closing}
        onClose={() => setClosing(undefined)}
        title={`Close ${closing?.name ?? ""}`}
        description="Its messages are refused from now on. It cannot be opened again, a new one gets a new secret."
        confirm="Close connection"
        danger
        action={close}
      />
    </section>
  );
}

function AddForm({ onDone }: { onDone: (c: Schemas["ConnectionCreated"]) => void }) {
  const [name, setName] = useState("");
  const [account, setAccount] = useState("");
  const save = useAction(
    () =>
      call(api.POST("/api/v1/payment-connections", { body: { name, method: "mpesa", money_account_id: account || null } })),
    "Connection added",
    onDone,
  );
  return (
    <Form action={save} submit="Add">
      <Field label="Name" hint="Such as the number of the paybill">
        <Input required minLength={2} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <MoneyField optional value={account} onChange={setAccount} />
    </Form>
  );
}

function TryForm({ id, onDone }: { id: string; onDone: () => void }) {
  const { base_currency: base } = useTenant();
  const [f, setF] = useState({ amount: "", account_reference: "" });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/payment-connections/{connection_id}/simulate", {
          params: { path: { connection_id: id } },
          body: f,
        }),
      ),
    "Sent. It appears under Money, Reported payments",
    onDone,
  );
  return (
    <Form action={save} submit="Send">
      <Field label={`Amount, ${base}`}>
        <Input required inputMode="decimal" pattern={MONEY} value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} />
      </Field>
      <Field label="What the payer wrote" hint="An invoice or order number, or something else to see what happens">
        <Input maxLength={60} value={f.account_reference} onChange={(e) => setF({ ...f, account_reference: e.target.value })} />
      </Field>
    </Form>
  );
}
