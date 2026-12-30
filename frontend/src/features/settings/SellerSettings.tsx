import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { DataTable, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { today } from "@/features/purchasing/labels";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";

type Rate = Schemas["TaxRateOut"];

/** Who sells, which taxes are charged and how documents are numbered. */
export function SellerSettings() {
  const scope = useScope();
  const settings = useQuery({ queryKey: scope("sales-settings"), queryFn: () => call(api.GET("/api/v1/sales-settings")) });
  const rates = useQuery({ queryKey: scope("sales-tax-rates"), queryFn: () => call(api.GET("/api/v1/sales-tax-rates")) });
  return (
    <section className="mt-12 max-w-3xl border-t pt-8">
      <h2 className="mb-2 text-xl">Invoices and tax</h2>
      <p className="mb-6 text-muted">
        TradeIntel supplies no tax rates and is not connected to KRA eTIMS or another tax authority. Only a sandbox exists. Agree what you enter
        here with your accountant, and issue tax invoices there as the law requires.
      </p>
      <QueryState query={rates}>{rates.data && <Rates rows={rates.data} />}</QueryState>
      <h3 className="mt-9 mb-3 text-lg">Printed on your documents</h3>
      <QueryState query={settings}>
        {settings.data && <SellerForm key={settings.data.version} s={settings.data} rates={rates.data ?? []} />}
      </QueryState>
    </section>
  );
}

function Rates({ rows }: { rows: Rate[] }) {
  const [adding, setAdding] = useState(false);
  const [ending, setEnding] = useState<Rate>();
  const withdraw = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/sales-tax-rates/{rate_id}/withdraw", {
          params: { path: { rate_id: ending?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Rate withdrawn",
    () => setEnding(undefined),
  );
  return (
    <>
      <h3 className="mb-3 text-lg">Sales tax rates</h3>
      {rows.length === 0 ? (
        <p className="mb-3 text-muted">None entered.</p>
      ) : (
        <DataTable
          caption="Sales tax rates"
          rows={rows}
          rowKey={(r) => r.id}
          columns={[
            {
              header: "Code",
              cell: (r) => (
                <>
                  <strong className="font-medium">{r.code}</strong>, {r.name}
                </>
              ),
            },
            { header: "Rate", cell: (r) => `${plain(r.percent)}%` },
            { header: "From", cell: (r) => formatDate(r.effective_from) },
            { header: "Source", cell: (r) => r.source },
            {
              header: "",
              cell: (r) =>
                r.withdrawn_at ? (
                  <span className="text-muted">Withdrawn</span>
                ) : (
                  <Button variant="ghost" size="sm" aria-label={`Withdraw ${r.code}`} onClick={() => setEnding(r)}>
                    Withdraw
                  </Button>
                ),
            },
          ]}
        />
      )}
      <Button variant="secondary" className="mt-3" onClick={() => setAdding(true)}>
        Add tax rate
      </Button>
      <Dialog
        open={adding}
        onOpenChange={setAdding}
        title="Add tax rate"
        description="A changed rate is a new entry with the same code and a later date. Issued invoices stay as they are."
      >
        <RateForm onDone={() => setAdding(false)} />
      </Dialog>
      <ReasonDialog
        open={!!ending}
        onClose={() => setEnding(undefined)}
        title={`Withdraw ${ending?.code ?? ""}`}
        description="For a rate that was entered wrongly. Issued invoices stay as they are."
        confirm="Withdraw rate"
        danger
        action={withdraw}
      />
    </>
  );
}

function RateForm({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ code: "", name: "", percent: "", effective_from: today(), source: "" });
  const save = useAction(() => call(api.POST("/api/v1/sales-tax-rates", { body: f })), "Tax rate added", onDone);
  const set = (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [name]: e.target.value });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Code" hint="Letters and digits, printed on each line">
          <Input required pattern="[A-Za-z0-9]{1,10}" value={f.code} onChange={set("code")} />
        </Field>
        <Field label="Rate, %">
          <Input required inputMode="decimal" pattern={"\\d{1,3}(\\.\\d{1,3})?"} value={f.percent} onChange={set("percent")} />
        </Field>
        <Field label="Name">
          <Input required minLength={2} maxLength={120} value={f.name} onChange={set("name")} />
        </Field>
        <Field label="Valid from">
          <Input type="date" required value={f.effective_from} onChange={set("effective_from")} />
        </Field>
      </div>
      <Field label="Source" hint="The law, notice or adviser that this rate comes from">
        <Input required minLength={5} maxLength={300} value={f.source} onChange={set("source")} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Add rate
      </Button>
    </form>
  );
}

function SellerForm({ s, rates }: { s: Schemas["SettingsOut"]; rates: Rate[] }) {
  const [f, setF] = useState({
    legal_name: s.legal_name,
    address: s.address ?? "",
    tax_pin: s.tax_pin ?? "",
    phone: s.phone ?? "",
    email: s.email ?? "",
    payment_details: s.payment_details ?? "",
    footer: s.footer ?? "",
    charges_tax: s.charges_tax ?? false,
    default_tax_code: s.default_tax_code ?? "",
    max_discount_percent: plain(s.max_discount_percent ?? "0"),
    quote_days: String(s.quote_days ?? 14),
    invoice_prefix: s.invoice_prefix ?? "INV",
    credit_prefix: s.credit_prefix ?? "CRN",
  });
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/sales-settings", {
          body: {
            ...f,
            default_tax_code: f.default_tax_code || null,
            quote_days: Number(f.quote_days),
            version: s.version,
          },
        }),
      ),
    "Settings saved",
  );
  const set =
    (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
      setF({ ...f, [name]: e.target.value });
  const codes = [...new Set(rates.filter((r) => !r.withdrawn_at).map((r) => r.code))];
  return (
    <form
      className="grid max-w-xl gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      <Field label="Legal name of the seller">
        <Input required minLength={2} maxLength={120} value={f.legal_name} onChange={set("legal_name")} />
      </Field>
      <Field label="Address">
        <Textarea maxLength={500} value={f.address} onChange={set("address")} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Phone">
          <Input maxLength={200} value={f.phone} onChange={set("phone")} />
        </Field>
        <Field label="Email">
          <Input type="email" maxLength={200} value={f.email} onChange={set("email")} />
        </Field>
      </div>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          className="mt-0.5 size-5 shrink-0 accent-teal"
          checked={f.charges_tax}
          onChange={(e) => setF({ ...f, charges_tax: e.target.checked })}
        />
        We charge sales tax
      </label>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={f.charges_tax ? "Tax PIN" : "Tax PIN (optional)"}>
          <Input required={f.charges_tax} maxLength={30} value={f.tax_pin} onChange={set("tax_pin")} />
        </Field>
        <Field label="Standard tax code" hint="For products without their own">
          <Select value={f.default_tax_code} onChange={set("default_tax_code")}>
            <option value="">None</option>
            {codes.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </Select>
        </Field>
      </div>
      <Field label="How to pay" hint="Printed on invoices. Check it twice: customers send money there.">
        <Textarea maxLength={500} value={f.payment_details} onChange={set("payment_details")} />
      </Field>
      <Field label="Terms on invoices (optional)">
        <Textarea maxLength={500} value={f.footer} onChange={set("footer")} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Invoice numbers start with">
          <Input required pattern="[A-Za-z0-9]{1,8}" value={f.invoice_prefix} onChange={set("invoice_prefix")} />
        </Field>
        <Field label="Credit notes start with">
          <Input required pattern="[A-Za-z0-9]{1,8}" value={f.credit_prefix} onChange={set("credit_prefix")} />
        </Field>
        <Field label="Discount without approval, %" hint="Below the price list">
          <Input
            required
            inputMode="decimal"
            pattern={"\\d{1,3}(\\.\\d{1,3})?"}
            value={f.max_discount_percent}
            onChange={set("max_discount_percent")}
          />
        </Field>
        <Field label="Quotations are valid for, days">
          <Input required type="number" min={1} max={365} value={f.quote_days} onChange={set("quote_days")} />
        </Field>
      </div>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save invoice settings
      </Button>
    </form>
  );
}
