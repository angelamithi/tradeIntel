import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { money } from "@/features/research/labels";
import { today } from "@/features/purchasing/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { MONEY, TYPES, useAccounts } from "./labels";

type Account = Schemas["LedgerAccountOut"];
const COSTS = ["expense", "cost_of_sales", "asset", "liability", "other"] as const;

export function Form({
  action,
  submit,
  children,
}: {
  action: { mutate: (v: undefined) => void; isPending: boolean; error: unknown };
  submit: string;
  children: ReactNode;
}) {
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        action.mutate(undefined);
      }}
    >
      {children}
      <FormError error={action.error} />
      <Button type="submit" className="justify-self-start" pending={action.isPending}>
        {submit}
      </Button>
    </form>
  );
}

/** Accounts by kind. Shows nothing until the books were started. */
export function AccountSelect({
  only,
  empty,
  ...props
}: { only: (a: Account) => boolean; empty?: string } & Omit<React.ComponentProps<typeof Select>, "children">) {
  const accounts = (useAccounts().data ?? []).filter((a) => a.is_active && only(a));
  const kinds = [...new Set(accounts.map((a) => a.type))].sort((a, b) => COSTS.indexOf(a as never) - COSTS.indexOf(b as never));
  return (
    <Select {...props}>
      <option value="">{empty ?? "Choose"}</option>
      {kinds.map((k) => (
        <optgroup key={k} label={TYPES[k]}>
          {accounts
            .filter((a) => a.type === k)
            .map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
        </optgroup>
      ))}
    </Select>
  );
}
export const isMoney = (a: Account) => a.is_money;
export const isCost = (a: Account) => !a.is_control && !a.is_money && a.type !== "income" && a.type !== "equity";

/** Which account the money goes to or comes from. Hidden while there are no books. */
export function MoneyField({ value, onChange, optional }: { value: string; onChange: (id: string) => void; optional?: boolean }) {
  const can = useCan();
  const accounts = useAccounts();
  const allowed = ["accounting:read", "expense:create", "payment:record", "receivable:record"].some((p) => can(p));
  if (!allowed || !accounts.data?.length) return null;
  return (
    <Field label={optional ? "Account (optional)" : "Account"} hint={optional ? "Otherwise the usual one for this kind" : undefined}>
      <AccountSelect
        required={!optional}
        only={isMoney}
        empty={optional ? "The usual one" : undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </Field>
  );
}

export function ExpenseForm({ onDone }: { onDone: () => void }) {
  const { base_currency: base } = useTenant();
  const can = useCan();
  const scope = useScope();
  const branches = useQuery({
    queryKey: scope("branch-list"),
    queryFn: () => call(api.GET("/api/v1/branches", { params: { query: { limit: 100 } } })),
    enabled: can("branch:read_all"),
  });
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({
    account_id: "", payee: "", description: "", reference: "", expense_on: today(), due_on: "", net: "", tax: "0",
    branch_id: "",
  });
  const set = (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF((v) => ({ ...v, [name]: e.target.value }));
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/expenses", {
          params: { header: { "Idempotency-Key": key } },
          body: { ...f, due_on: f.due_on || null, branch_id: f.branch_id || null },
        }),
      ),
    "Expense sent for approval",
    onDone,
  );
  return (
    <Form action={save} submit="Send for approval">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Paid to">
          <Input required minLength={2} maxLength={120} value={f.payee} onChange={set("payee")} />
        </Field>
        <Field label="Kind of cost">
          <AccountSelect required only={isCost} value={f.account_id} onChange={set("account_id")} />
        </Field>
      </div>
      <Field label="What for">
        <Input required minLength={3} maxLength={200} value={f.description} onChange={set("description")} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={`Amount, ${base}`} hint="With any tax that you cannot claim back">
          <Input required inputMode="decimal" pattern={MONEY} value={f.net} onChange={set("net")} />
        </Field>
        <Field label={`Tax to claim back, ${base}`} hint="Ask your accountant when unsure">
          <Input required inputMode="decimal" pattern={MONEY} value={f.tax} onChange={set("tax")} />
        </Field>
        <Field label="Date of the bill">
          <Input type="date" required max={today()} value={f.expense_on} onChange={set("expense_on")} />
        </Field>
        <Field label="Due (optional)">
          <Input type="date" min={f.expense_on} value={f.due_on} onChange={set("due_on")} />
        </Field>
        <Field label="Number of the bill (optional)" hint="Stops the same bill from being entered twice">
          <Input maxLength={60} value={f.reference} onChange={set("reference")} />
        </Field>
        <Field label="Branch (optional)">
          <Select value={f.branch_id} onChange={set("branch_id")}>
            <option value="">Whole organisation</option>
            {branches.data?.items.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </Select>
        </Field>
      </div>
    </Form>
  );
}

export function PayForm({ p, onDone }: { p: Schemas["PayableOut"]; onDone: () => void }) {
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({ amount: p.open, exchange_rate: "", money_account_id: "", paid_on: today(), reference: "" });
  const set = (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [name]: e.target.value });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/disbursements", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            ...f,
            exchange_rate: f.exchange_rate || null,
            expense_id: p.kind === "expense" ? p.id : null,
            cost_id: p.kind === "cost" ? p.id : null,
          },
        }),
      ),
    "Payment recorded",
    onDone,
  );
  return (
    <Form action={save} submit="Record payment">
      <p className="text-muted">
        Open: {money(p.open, p.currency)}. This records money you already paid. TradeIntel sends none.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={`Amount, ${p.currency}`}>
          <Input required inputMode="decimal" pattern={MONEY} value={f.amount} onChange={set("amount")} />
        </Field>
        <Field label="Paid on">
          <Input type="date" required max={today()} value={f.paid_on} onChange={set("paid_on")} />
        </Field>
        {p.currency !== base && (
          <Field label={`${base} for one ${p.currency}`} hint="What the bank charged. Otherwise the recorded rate">
            <Input inputMode="decimal" pattern={"\\d{1,10}(\\.\\d{1,8})?"} value={f.exchange_rate} onChange={set("exchange_rate")} />
          </Field>
        )}
        <MoneyField value={f.money_account_id} onChange={(id) => setF({ ...f, money_account_id: id })} />
        <Field label="Reference (optional)">
          <Input maxLength={60} value={f.reference} onChange={set("reference")} />
        </Field>
      </div>
    </Form>
  );
}

export function RefundForm({ payment, onDone }: { payment: Schemas["CustomerPaymentOut"]; onDone: () => void }) {
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({ amount: payment.unallocated, money_account_id: "", paid_on: today(), reference: "", reason: "" });
  const set = (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setF({ ...f, [name]: e.target.value });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/customer-refunds", {
          params: { header: { "Idempotency-Key": key } },
          body: { ...f, payment_id: payment.id },
        }),
      ),
    "Sent for approval",
    onDone,
  );
  return (
    <Form action={save} submit="Send for approval">
      <p className="text-muted">
        Not used for an invoice: {money(payment.unallocated, base)}. Somebody else has to approve. TradeIntel sends no money.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={`Amount, ${base}`}>
          <Input required inputMode="decimal" pattern={MONEY} value={f.amount} onChange={set("amount")} />
        </Field>
        <Field label="Paid back on">
          <Input type="date" required max={today()} value={f.paid_on} onChange={set("paid_on")} />
        </Field>
        <MoneyField value={f.money_account_id} onChange={(id) => setF({ ...f, money_account_id: id })} />
        <Field label="Reference (optional)">
          <Input maxLength={60} value={f.reference} onChange={set("reference")} />
        </Field>
      </div>
      <Field label="Reason">
        <Textarea required minLength={3} maxLength={500} value={f.reason} onChange={set("reason")} />
      </Field>
    </Form>
  );
}

interface Line {
  account_id: string;
  debit: string;
  credit: string;
}
const EMPTY: Line = { account_id: "", debit: "", credit: "" };
const cents = (v: string) => Math.round(Number(v || 0) * 100);

export function JournalForm({ onDone }: { onDone: () => void }) {
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({ entry_on: today(), description: "" });
  const [lines, setLines] = useState<Line[]>([EMPTY, EMPTY]);
  const change = (i: number, part: Partial<Line>) => setLines(lines.map((x, n) => (n === i ? { ...x, ...part } : x)));
  const difference = lines.reduce((s, x) => s + cents(x.debit) - cents(x.credit), 0);
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/journals", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            ...f,
            lines: lines.map((x) => ({
              account_id: x.account_id,
              amount: ((cents(x.debit) - cents(x.credit)) / 100).toFixed(2),
            })),
          },
        }),
      ),
    "Entry sent for approval",
    onDone,
  );
  return (
    <Form action={save} submit="Send for approval">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Date">
          <Input type="date" required max={today()} value={f.entry_on} onChange={(e) => setF({ ...f, entry_on: e.target.value })} />
        </Field>
        <Field label="What happened">
          <Input
            required
            minLength={3}
            maxLength={200}
            value={f.description}
            onChange={(e) => setF({ ...f, description: e.target.value })}
          />
        </Field>
      </div>
      {lines.map((x, i) => (
        <fieldset key={i} className="grid gap-3 border-t pt-3 sm:grid-cols-[1fr_8rem_8rem]">
          <legend className="sr-only">Line {i + 1}</legend>
          <Field label="Account">
            <AccountSelect
              required
              only={(a) => !a.is_control}
              value={x.account_id}
              onChange={(e) => change(i, { account_id: e.target.value })}
            />
          </Field>
          <Field label={`Debit, ${base}`}>
            <Input
              inputMode="decimal"
              pattern={MONEY}
              required={!x.credit}
              value={x.debit}
              onChange={(e) => change(i, { debit: e.target.value, credit: "" })}
            />
          </Field>
          <Field label={`Credit, ${base}`}>
            <Input
              inputMode="decimal"
              pattern={MONEY}
              required={!x.debit}
              value={x.credit}
              onChange={(e) => change(i, { credit: e.target.value, debit: "" })}
            />
          </Field>
        </fieldset>
      ))}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="secondary" size="sm" onClick={() => setLines([...lines, EMPTY])}>
          Add line
        </Button>
        {lines.length > 2 && (
          <Button type="button" variant="ghost" size="sm" onClick={() => setLines(lines.slice(0, -1))}>
            Remove last line
          </Button>
        )}
        <span role="status" className={difference ? "text-red" : "text-muted"}>
          {difference ? `Debit and credit differ by ${money((difference / 100).toFixed(2), base)}` : "Debit equals credit"}
        </span>
      </div>
    </Form>
  );
}

export function AccountForm({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ code: "", name: "", type: "expense" as Account["type"], is_money: false });
  const save = useAction(() => call(api.POST("/api/v1/accounts", { body: f })), "Account added", onDone);
  return (
    <Form action={save} submit="Add account">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Number" hint="3 to 8 digits">
          <Input required pattern="[0-9]{3,8}" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} />
        </Field>
        <Field label="Name">
          <Input required minLength={2} maxLength={120} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        </Field>
        <Field label="Kind">
          <Select
            value={f.type}
            onChange={(e) => setF({ ...f, type: e.target.value as Account["type"], is_money: false })}
          >
            {Object.entries(TYPES).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {f.type === "asset" && (
        <label className="flex items-start gap-3">
          <input
            type="checkbox"
            className="mt-0.5 size-5 shrink-0 accent-teal"
            checked={f.is_money}
            onChange={(e) => setF({ ...f, is_money: e.target.checked })}
          />
          Holds money, such as a bank account, a till or an M-Pesa line
        </label>
      )}
    </Form>
  );
}

