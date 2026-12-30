import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Documents } from "@/components/Documents";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, LoadMore, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { today } from "@/features/purchasing/labels";
import { useCan, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { InspectionForm } from "./InspectionForm";

type Sample = Schemas["SampleOut"];
const STATUS: Record<Sample["status"], [string, "good" | "warn" | "bad" | "plain"]> = {
  requested: ["Requested", "warn"],
  received: ["To be checked", "warn"],
  passed: ["Good enough", "good"],
  failed: ["Not good enough", "bad"],
  cancelled: ["Cancelled", "plain"],
};
const KEYS = ["samples"];

export function Samples({ supplierId }: { supplierId?: string }) {
  const scope = useScope();
  const can = useCan();
  const record = can("quality:record");
  const [asking, setAsking] = useState(false);
  const [checking, setChecking] = useState<Sample>();
  const query = usePaged(scope("samples", supplierId ?? "all"), (cursor) =>
    call(
      api.GET("/api/v1/samples", {
        params: { query: { cursor, supplier_id: supplierId } },
      }),
    ),
  );
  const path = (s: Sample) => ({ params: { path: { sample_id: s.id } } });
  const receive = useAction(
    (s: Sample) =>
      call(
        api.POST("/api/v1/samples/{sample_id}/receive", {
          ...path(s),
          body: { received_on: today() },
        }),
      ),
    "Sample received",
    undefined,
    KEYS,
  );
  const cancel = useAction(
    (s: Sample) => call(api.POST("/api/v1/samples/{sample_id}/cancel", path(s))),
    "Sample cancelled",
    undefined,
    KEYS,
  );
  return (
    <>
      <FormError error={receive.error ?? cancel.error} />
      <QueryState
        query={query}
        isEmpty={query.rows.length === 0}
        empty="No samples yet. Check one before you order a large quantity."
      >
        <ul className="border-t">
          {query.rows.map((s) => (
            <li key={s.id} className="border-b py-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <span>
                  <strong className="font-medium">{s.product}</strong>{" "}
                  <Badge tone={STATUS[s.status][1]}>{STATUS[s.status][0]}</Badge>
                  <span className="block text-sm text-muted">
                    {!supplierId && `${s.supplier_name}, `}requested {formatDate(s.requested_on)}
                    {s.received_on && `, received ${formatDate(s.received_on)}`}
                    {s.note && `. ${s.note}`}
                  </span>
                </span>
                {record && (
                  <span className="flex flex-wrap gap-2">
                    {s.status === "requested" && (
                      <>
                        <Button
                          size="sm"
                          variant="secondary"
                          pending={receive.isPending}
                          onClick={() => receive.mutate(s)}
                        >
                          It arrived today
                        </Button>
                        <Button size="sm" variant="ghost" onClick={() => cancel.mutate(s)}>
                          Cancel
                        </Button>
                      </>
                    )}
                    {["received", "passed", "failed"].includes(s.status) && (
                      <Button size="sm" variant="secondary" onClick={() => setChecking(s)}>
                        Record check
                      </Button>
                    )}
                  </span>
                )}
              </div>
              {s.inspections.map((i) => (
                <div key={i.id} className="mt-3 border-l-3 pl-3">
                  <p>
                    {i.result === "passed" ? "Good enough" : "Not good enough"}, {i.defective_units} of{" "}
                    {i.checked_units} defective. {i.note}
                  </p>
                  {i.measurements.map((m) => (
                    <p key={m.code} className="text-sm text-muted">
                      {m.label}: measured {m.measured}
                      {m.unit_label && ` ${m.unit_label}`},{" "}
                      {m.expected ? `catalogue ${m.expected}` : "not in the catalogue"}
                    </p>
                  ))}
                  <p className="text-sm text-muted">
                    {i.inspected_by_name}, {formatDate(i.checked_on)}
                  </p>
                </div>
              ))}
              {s.status !== "requested" && s.status !== "cancelled" && (
                <details className="mt-2">
                  <summary className="cursor-pointer text-sm text-teal">Files</summary>
                  <div className="mt-2">
                    <Documents owner="sample" id={s.id} editable={record} />
                  </div>
                </details>
              )}
            </li>
          ))}
        </ul>
        <LoadMore query={query} />
      </QueryState>
      {record && (
        <Button variant="secondary" className="mt-3" onClick={() => setAsking(true)}>
          Request sample
        </Button>
      )}
      <Dialog
        open={asking}
        onOpenChange={setAsking}
        title="Request sample"
        description="Records that you asked. Nothing is sent to the supplier."
      >
        <SampleForm supplierId={supplierId} onDone={() => setAsking(false)} />
      </Dialog>
      <Dialog
        open={!!checking}
        onOpenChange={() => setChecking(undefined)}
        title="Check sample"
        description={checking?.product}
      >
        {checking && (
          <InspectionForm
            sampleId={checking.id}
            variantId={checking.variant_id}
            onDone={() => setChecking(undefined)}
          />
        )}
      </Dialog>
    </>
  );
}

function SampleForm({ supplierId, onDone }: { supplierId?: string; onDone: () => void }) {
  const scope = useScope();
  const can = useCan();
  const [f, setF] = useState({
    supplier: supplierId ?? "",
    variant: "",
    day: today(),
    note: "",
  });
  const suppliers = useQuery({
    queryKey: scope("suppliers", "active"),
    queryFn: () =>
      call(
        api.GET("/api/v1/suppliers", {
          params: { query: { active_only: true, limit: 100 } },
        }),
      ),
    enabled: !supplierId && can("supplier:read_cost"),
  });
  const variants = useQuery({
    queryKey: scope("variants", "all"),
    queryFn: () => call(api.GET("/api/v1/variants")),
  });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/samples", {
          body: {
            supplier_id: f.supplier,
            variant_id: f.variant,
            requested_on: f.day,
            note: f.note,
          },
        }),
      ),
    "Sample requested",
    onDone,
    KEYS,
  );
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {!supplierId && (
        <Field label="Supplier">
          <Select required value={f.supplier} onChange={(e) => setF({ ...f, supplier: e.target.value })}>
            <option value="" disabled>
              Choose a supplier
            </option>
            {suppliers.data?.items.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Select>
        </Field>
      )}
      <Field label="Product">
        <Select required value={f.variant} onChange={(e) => setF({ ...f, variant: e.target.value })}>
          <option value="" disabled>
            Choose a product
          </option>
          {variants.data?.map((v) => (
            <option key={v.id} value={v.id}>
              {v.product_name}, {v.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Requested on">
        <Input type="date" required max={today()} value={f.day} onChange={(e) => setF({ ...f, day: e.target.value })} />
      </Field>
      <Field label="Note (optional)">
        <Input maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Record request
      </Button>
    </form>
  );
}
