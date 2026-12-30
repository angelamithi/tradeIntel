import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, PageHeader, QueryState } from "@/components/ui/page";
import { useCan, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { api, call } from "@/services/api";
import { type Warehouse, useWarehouses } from "./labels";

export default function WarehousesPage() {
  const can = useCan();
  const manage = can("warehouse:manage");
  const query = useWarehouses();
  const [adding, setAdding] = useState(false);
  const [binFor, setBinFor] = useState<Warehouse>();
  const active = useAction(
    (w: Warehouse) =>
      call(
        api.PATCH("/api/v1/warehouses/{warehouse_id}", {
          params: { path: { warehouse_id: w.id } },
          body: { is_active: !w.is_active, version: w.version },
        }),
      ),
    "Warehouse saved",
  );
  const toggle = useAction(
    ({ w, id, on }: { w: Warehouse; id: string; on: boolean }) =>
      call(
        api.PATCH("/api/v1/warehouses/{warehouse_id}/bins/{bin_id}", {
          params: { path: { warehouse_id: w.id, bin_id: id } },
          body: { is_active: on },
        }),
      ),
    "Bin saved",
  );
  return (
    <>
      <Link to="/stock" className="mb-3 inline-block text-teal underline underline-offset-3">
        Stock
      </Link>
      <PageHeader
        title="Warehouses"
        description="Each belongs to a branch. People whose role is limited to a branch see only its warehouses."
        action={manage && <Button onClick={() => setAdding(true)}>Add warehouse</Button>}
      />
      <FormError error={active.error ?? toggle.error} />
      <QueryState
        query={query}
        isEmpty={query.data?.length === 0}
        empty="No warehouse yet. From the first one on, received goods go into stock."
      >
        <ul className="border-t">
          {query.data?.map((w) => (
            <li key={w.id} className="border-b py-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <span>
                  <strong>{w.name}</strong> {!w.is_active && <Badge>Closed</Badge>}
                  <span className="block text-sm text-muted">
                    {w.code}, {w.branch_name}
                  </span>
                </span>
                {manage && (
                  <span className="flex gap-2">
                    {w.is_active && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setBinFor(w)}
                        aria-label={`Add bin to ${w.name}`}
                      >
                        Add bin
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => active.mutate(w)}
                      aria-label={`${w.is_active ? "Close" : "Open"} ${w.name}`}
                    >
                      {w.is_active ? "Close" : "Open again"}
                    </Button>
                  </span>
                )}
              </div>
              <ul className="mt-2 flex flex-wrap gap-2" aria-label={`Bins of ${w.name}`}>
                {w.bins.map((b) => (
                  <li key={b.id} className="flex items-center gap-2 rounded-md bg-mist px-3 py-1.5">
                    <span className={b.is_active ? "font-medium" : "text-muted line-through"}>{b.code}</span>
                    {b.is_hold && <span className="text-sm text-amber">on hold</span>}
                    {manage && w.is_active && (
                      <Button
                        variant="link"
                        className="text-sm"
                        onClick={() => toggle.mutate({ w, id: b.id, on: !b.is_active })}
                        aria-label={`${b.is_active ? "Close" : "Open"} bin ${b.code} of ${w.name}`}
                      >
                        {b.is_active ? "Close" : "Open"}
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      </QueryState>
      <Dialog
        open={adding}
        onOpenChange={setAdding}
        title="Add warehouse"
        description="It starts with a normal bin, MAIN, and one for goods on hold, HOLD."
      >
        <WarehouseForm onDone={() => setAdding(false)} />
      </Dialog>
      <Dialog open={!!binFor} onOpenChange={() => setBinFor(undefined)} title="Add bin" description={binFor?.name}>
        {binFor && <BinForm w={binFor} onDone={() => setBinFor(undefined)} />}
      </Dialog>
    </>
  );
}

function WarehouseForm({ onDone }: { onDone: () => void }) {
  const scope = useScope();
  const [f, setF] = useState({ branch: "", code: "", name: "" });
  const branches = useQuery({
    queryKey: scope("branches", "active"),
    queryFn: () => call(api.GET("/api/v1/branches", { params: { query: { include_inactive: false, limit: 100 } } })),
  });
  const save = useAction(
    () => call(api.POST("/api/v1/warehouses", { body: { branch_id: f.branch, code: f.code, name: f.name } })),
    "Warehouse added",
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
      <Field label="Branch" hint={branches.data?.items.length === 0 ? "Add a branch first, under Branches" : undefined}>
        <Select required value={f.branch} onChange={(e) => setF({ ...f, branch: e.target.value })}>
          <option value="" disabled>
            Choose a branch
          </option>
          {branches.data?.items.map((b) => (
            <option key={b.id} value={b.id}>
              {b.name}
            </option>
          ))}
        </Select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-[9rem_1fr]">
        <Field label="Code">
          <Input
            required
            pattern="[A-Za-z0-9\-]{2,12}"
            value={f.code}
            onChange={(e) => setF({ ...f, code: e.target.value })}
          />
        </Field>
        <Field label="Name">
          <Input
            required
            minLength={2}
            maxLength={120}
            value={f.name}
            onChange={(e) => setF({ ...f, name: e.target.value })}
          />
        </Field>
      </div>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Add warehouse
      </Button>
    </form>
  );
}

function BinForm({ w, onDone }: { w: Warehouse; onDone: () => void }) {
  const [code, setCode] = useState("");
  const [hold, setHold] = useState(false);
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/warehouses/{warehouse_id}/bins", {
          params: { path: { warehouse_id: w.id } },
          body: { code, is_hold: hold },
        }),
      ),
    "Bin added",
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
      <Field label="Code" hint="As written on the shelf, such as A-01">
        <Input
          required
          pattern="[A-Za-z0-9][A-Za-z0-9.\/\-]{0,19}"
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
      </Field>
      <label className="flex gap-3">
        <input
          type="checkbox"
          className="mt-0.5 size-5 shrink-0 accent-teal"
          checked={hold}
          onChange={(e) => setHold(e.target.checked)}
        />
        <span>
          For goods on hold
          <span className="block text-sm text-muted">What lies here cannot be reserved or sent.</span>
        </span>
      </label>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Add bin
      </Button>
    </form>
  );
}
