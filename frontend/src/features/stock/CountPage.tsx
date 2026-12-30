import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { DECIMAL } from "@/features/purchasing/labels";
import { amount } from "@/features/research/labels";
import { useCan, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { COUNTS, useWarehouses } from "./labels";

type Count = Schemas["StocktakeOut"];

export default function CountPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("counts", "one", id),
    queryFn: () => call(api.GET("/api/v1/stocktakes/{stocktake_id}", { params: { path: { stocktake_id: id } } })),
  });
  return (
    <>
      <Link to="/stock?tab=counts" className="mb-3 inline-block text-teal underline underline-offset-3">
        All counts
      </Link>
      <QueryState query={query}>{query.data && <Detail c={query.data} />}</QueryState>
    </>
  );
}

function Detail({ c }: { c: Count }) {
  const can = useCan();
  const warehouse = useWarehouses().data?.find((w) => w.id === c.warehouse_id);
  const branch = warehouse?.branch_id;
  const [step, setStep] = useState<"add" | "return" | "cancel">();
  const close = () => setStep(undefined);
  const path = { params: { path: { stocktake_id: c.id } } };
  const submit = useAction(
    () => call(api.POST("/api/v1/stocktakes/{stocktake_id}/submit", path)),
    "Count sent for approval",
  );
  const approve = useAction(
    () => call(api.POST("/api/v1/stocktakes/{stocktake_id}/approve", { ...path, body: { note: "" } })),
    "Count approved and differences booked",
  );
  const again = useAction(
    (reason: string) => call(api.POST("/api/v1/stocktakes/{stocktake_id}/return", { ...path, body: { reason } })),
    "Sent back for another count",
    close,
  );
  const cancel = useAction(
    (reason: string) => call(api.POST("/api/v1/stocktakes/{stocktake_id}/cancel", { ...path, body: { reason } })),
    "Count cancelled",
    close,
  );
  const counting = c.status === "counting";
  const mayCount = counting && !!branch && can("stock:adjust", branch);
  const open = counting || c.status === "submitted";
  return (
    <>
      <PageHeader
        title={c.number}
        description={c.warehouse_name}
        action={<Badge tone={COUNTS[c.status][1]}>{COUNTS[c.status][0]}</Badge>}
      />
      <div className="flex flex-wrap gap-3">
        {mayCount && (
          <>
            <Button pending={submit.isPending} disabled={c.counted < c.lines} onClick={() => submit.mutate(undefined)}>
              Send for approval
            </Button>
            <Button variant="secondary" onClick={() => setStep("add")}>
              Found something not on the list
            </Button>
          </>
        )}
        {c.can_decide && (
          <>
            <Button pending={approve.isPending} onClick={() => approve.mutate(undefined)}>
              Approve and book differences
            </Button>
            <Button variant="secondary" onClick={() => setStep("return")}>
              Count again
            </Button>
          </>
        )}
        {open && !!branch && can("stock:approve", branch) && (
          <Button variant="ghost" onClick={() => setStep("cancel")}>
            Cancel count
          </Button>
        )}
      </div>
      <div className="mt-3 max-w-2xl">
        <FormError error={submit.error ?? approve.error} />
      </div>
      <p className="mt-4 max-w-[65ch] text-muted">
        {counting
          ? `${c.counted} of ${c.lines} lines counted. Enter zero where nothing was found. Goods may move meanwhile; each line is compared with the books at the moment you save it.`
          : c.status === "submitted" && !c.can_decide
            ? "Somebody who did not count has to decide."
            : ""}
        {c.decision_note && ` ${c.decided_by_name ? `${c.decided_by_name}: ` : "Note: "}${c.decision_note}`}
      </p>
      <div className="mt-8">{mayCount ? <Sheet c={c} /> : <Result c={c} />}</div>
      <Dialog
        open={step === "add"}
        onOpenChange={close}
        title="Found something not on the list"
        description="Goods in a bin where the books have none of that batch."
      >
        <AddLine c={c} onDone={close} />
      </Dialog>
      <ReasonDialog open={step === "return"} onClose={close} title="Count again" confirm="Send back" action={again} />
      <ReasonDialog
        open={step === "cancel"}
        onClose={close}
        title="Cancel count"
        description="Nothing is booked."
        confirm="Cancel count"
        danger
        action={cancel}
      />
    </>
  );
}

const plain = (v: string | null) => (v === null ? "" : String(Number(v)));

function Sheet({ c }: { c: Count }) {
  const [values, setValues] = useState<Record<string, string>>({});
  const changed = c.items.filter(
    (i) => values[i.id] !== undefined && values[i.id] !== "" && values[i.id] !== plain(i.counted),
  );
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/stocktakes/{stocktake_id}/counts", {
          params: { path: { stocktake_id: c.id } },
          body: { counts: changed.slice(0, 500).map((i) => ({ line_id: i.id, counted: values[i.id] ?? "" })) },
        }),
      ),
    "Counts saved",
    () => setValues({}),
  );
  const bins = [...new Set(c.items.map((i) => i.bin_code))];
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {bins.map((bin) => (
        <fieldset key={bin} className="mb-6 max-w-3xl">
          <legend className="mb-2 font-semibold">Bin {bin}</legend>
          <ul className="border-t">
            {c.items
              .filter((i) => i.bin_code === bin)
              .map((i) => (
                <li key={i.id} className="flex flex-wrap items-end justify-between gap-3 border-b py-3">
                  <span className="max-w-[45ch]">
                    <strong className="font-medium">{i.product}</strong>
                    <span className="block text-sm text-muted">
                      Batch {i.batch_number}
                      {i.lot && `, lot ${i.lot}`}
                      {i.counted_by_name && `. Counted by ${i.counted_by_name}`}
                    </span>
                  </span>
                  <span className="w-36">
                    <label className="text-sm text-muted">
                      Counted, {i.base_unit_code}
                      <Input
                        aria-label={`Counted, ${i.product}, batch ${i.batch_number}, bin ${bin}`}
                        inputMode="decimal"
                        pattern={DECIMAL}
                        value={values[i.id] ?? plain(i.counted)}
                        onChange={(e) => setValues((v) => ({ ...v, [i.id]: e.target.value }))}
                      />
                    </label>
                  </span>
                </li>
              ))}
          </ul>
        </fieldset>
      ))}
      <FormError error={save.error} />
      <Button type="submit" className="mt-3" pending={save.isPending} disabled={changed.length === 0}>
        Save counts
      </Button>
    </form>
  );
}

function Result({ c }: { c: Count }) {
  return (
    <DataTable
      caption="Counted goods"
      rows={c.items}
      rowKey={(i) => i.id}
      columns={[
        {
          header: "Product",
          cell: (i) => (
            <>
              <strong className="font-medium">{i.product}</strong>
              <span className="block text-sm text-muted">
                {i.bin_code}, batch {i.batch_number}
              </span>
            </>
          ),
        },
        {
          header: "Counted",
          className: "tabular-nums",
          cell: (i) => (
            <>
              {i.counted === null ? "Not yet" : amount(i.counted, i.base_unit_code)}
              {i.counted_by_name && <span className="block text-sm text-muted">{i.counted_by_name}</span>}
            </>
          ),
        },
        {
          header: "Books said",
          className: "tabular-nums",
          cell: (i) => (i.expected === null ? "Hidden while counting" : amount(i.expected, i.base_unit_code)),
        },
        {
          header: "Difference",
          className: "tabular-nums",
          cell: (i) =>
            i.difference === null ? null : Number(i.difference) === 0 ? (
              "None"
            ) : (
              <span className={i.difference.startsWith("-") ? "text-red" : "text-amber"}>
                {i.difference.startsWith("-")
                  ? `${amount(i.difference.slice(1), i.base_unit_code)} missing`
                  : `${amount(i.difference, i.base_unit_code)} too many`}
              </span>
            ),
        },
      ]}
    />
  );
}

function AddLine({ c, onDone }: { c: Count; onDone: () => void }) {
  const scope = useScope();
  const bins =
    useWarehouses()
      .data?.find((w) => w.id === c.warehouse_id)
      ?.bins.filter((b) => b.is_active) ?? [];
  const [f, setF] = useState({ variant: "", batch: "", bin: "" });
  const stock = useQuery({
    queryKey: scope("stock", "all-products"),
    queryFn: () => call(api.GET("/api/v1/stock", { params: { query: { limit: 100 } } })),
  });
  const detail = useQuery({
    queryKey: scope("stock", "one", f.variant),
    queryFn: () => call(api.GET("/api/v1/stock/{variant_id}", { params: { path: { variant_id: f.variant } } })),
    enabled: !!f.variant,
  });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/stocktakes/{stocktake_id}/lines", {
          params: { path: { stocktake_id: c.id } },
          body: { batch_id: f.batch, bin_id: f.bin },
        }),
      ),
    "Line added",
    onDone,
  );
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      <Field label="Product">
        <Select required value={f.variant} onChange={(e) => setF({ ...f, variant: e.target.value, batch: "" })}>
          <option value="" disabled>
            Choose a product
          </option>
          {stock.data?.items.map((s) => (
            <option key={s.variant_id} value={s.variant_id}>
              {s.product}
            </option>
          ))}
        </Select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Batch" hint="If you cannot tell, take the newest">
          <Select required value={f.batch} onChange={(e) => setF({ ...f, batch: e.target.value })}>
            <option value="" disabled>
              Choose a batch
            </option>
            {detail.data?.batches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.number}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Bin">
          <Select required value={f.bin} onChange={(e) => setF({ ...f, bin: e.target.value })}>
            <option value="" disabled>
              Choose a bin
            </option>
            {bins.map((b) => (
              <option key={b.id} value={b.id}>
                {b.code}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Add line
      </Button>
    </form>
  );
}
