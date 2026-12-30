import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { useScope, useTenant } from "@/security/session";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { ApiError } from "@/services/errors";

export

const TERMS: Record<Schemas["QuoteIn"]["incoterm"], string> = {
  LOCAL: "Bought locally",
  EXW: "EXW, collected at their works",
  FCA: "FCA, handed to your carrier",
  FAS: "FAS, beside the ship",
  FOB: "FOB, loaded on the ship",
  CFR: "CFR, freight paid",
  CIF: "CIF, freight and insurance paid",
  CPT: "CPT, carriage paid",
  CIP: "CIP, carriage and insurance paid",
  DAP: "DAP, delivered, duty not paid",
  DPU: "DPU, delivered and unloaded",
  DDP: "DDP, delivered, duty paid",
};
const DECIMAL = "\\d{1,14}(\\.\\d{1,4})?";
const today = () => new Date().toLocaleDateString("en-CA");

export function QuoteForm({ onDone }: { onDone: () => void }) {
  const client = useQueryClient();
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({
    supplier_id: "", variant_id: "", quoted_on: today(), valid_until: "", currency: base, unit_code: "", units_per_pack: "",
    unit_price: "", minimum_order: "", incoterm: "LOCAL" as keyof typeof TERMS, named_place: "", lead_time_days: "",
    payment_terms: "", extra: "", extra_cost_note: "", spec: "",
  }); // prettier-ignore
  const set = (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF((v) => ({ ...v, [name]: e.target.value }));
  const suppliers = useQuery({
    queryKey: scope("suppliers", "active"),
    queryFn: () => call(api.GET("/api/v1/suppliers", { params: { query: { active_only: true, limit: 100 } }, }),),
  });
  const variants = useQuery({ queryKey: scope("variants", "all"), queryFn: () => call(api.GET("/api/v1/variants")), });
  const units = useQuery({ queryKey: scope("units"), queryFn: () => call(api.GET("/api/v1/units")), });
  const variant = variants.data?.find((v) => v.id === f.variant_id);
  const unit = f.unit_code || variant?.base_unit_code || "";
  const save = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/supplier-quotes", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            supplier_id: f.supplier_id,
            variant_id: f.variant_id,
            quoted_on: f.quoted_on,
            valid_until: f.valid_until || null,
            currency: f.currency,
            unit_code: unit,
            units_per_pack: f.units_per_pack || null,
            unit_price: f.unit_price,
            minimum_order: f.minimum_order,
            incoterm: f.incoterm,
            named_place: f.named_place,
            lead_time_days: Number(f.lead_time_days),
            payment_terms: f.payment_terms,
            extra_cost_per_unit: f.extra || null,
            extra_cost_note: f.extra_cost_note,
            meets_specification: f.spec === "" ? null : f.spec === "yes",
          },
        }),
      ),
    onSuccess: async () => {
      for (const k of ["quotes", "comparison", "suppliers", "opportunities"]) await client.invalidateQueries({ queryKey: scope(k) });
      toast.success("Offer added");
      onDone();
    },
  });
  const packNeeded = save.error instanceof ApiError && save.error.code === "pack_size_required";
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Supplier" hint={suppliers.data?.items.length === 0 ? "Add a supplier first." : undefined}>
        <Select required value={f.supplier_id} onChange={set("supplier_id")}>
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
      <Field label="Product">
        <Select required value={f.variant_id} onChange={(e) => setF((v) => ({ ...v, variant_id: e.target.value, unit_code: "" }))}>
          <option value="" disabled>
            Choose a product
          </option>
          {variants.data
            ?.filter((v) => v.is_active)
            .map((v) => (
              <option key={v.id} value={v.id}>
                {v.product_name}, {v.name}
              </option>
            ))}
        </Select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Price">
          <Input required inputMode="decimal" pattern={DECIMAL} value={f.unit_price} onChange={set("unit_price")} />
        </Field>
        <Field label="Currency">
          <Input required maxLength={3} pattern="[A-Z]{3}" value={f.currency} onChange={(e) => setF((v) => ({ ...v, currency: e.target.value.toUpperCase() }))} />
        </Field>
        <Field label="Per">
          <Select required value={unit} onChange={set("unit_code")}>
            {units.data?.map((u) => (
              <option key={u.code} value={u.code}>
                {u.name}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {variant && unit !== variant.base_unit_code && (
        <Field
          label={`${variant.base_unit_code} in one ${unit}`}
          hint="Leave empty to use the catalogue"
          error={packNeeded ? "The catalogue does not say. Enter it here." : undefined}
        >
          <Input inputMode="decimal" pattern={DECIMAL} value={f.units_per_pack} onChange={set("units_per_pack")} />
        </Field>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={`Smallest order, in ${unit || "units"}`}>
          <Input required inputMode="decimal" pattern={DECIMAL} value={f.minimum_order} onChange={set("minimum_order")} />
        </Field>
        <Field label="Days until delivery">
          <Input required type="number" min={0} max={365} value={f.lead_time_days} onChange={set("lead_time_days")} />
        </Field>
        <Field label="Delivery terms">
          <Select value={f.incoterm} onChange={set("incoterm")}>
            {Object.entries(TERMS).map(([code, text]) => (
              <option key={code} value={code}>
                {text}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Named place">
          <Input required={f.incoterm !== "LOCAL"} maxLength={200} value={f.named_place} onChange={set("named_place")} />
        </Field>
      </div>
      <Field
        label={`Other costs per ${variant?.base_unit_code ?? "unit"}, ${base}`}
        hint="Everything the price does not cover: freight, insurance, duty, clearance, transport. Enter 0 if nothing is added. Leave empty if you do not know yet."
      >
        <Input inputMode="decimal" pattern="\d{1,12}(\.\d{1,6})?" value={f.extra} onChange={set("extra")} />
      </Field>
      <Field label="How you estimated them (optional)">
        <Input maxLength={200} value={f.extra_cost_note} onChange={set("extra_cost_note")} />
      </Field>
      <Field label="Does it meet your specification?">
        <Select value={f.spec} onChange={set("spec")}>
          <option value="">Not checked yet</option>
          <option value="yes">Yes</option>
          <option value="no">No</option>
        </Select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Offered on">
          <Input required type="date" max={today()} value={f.quoted_on} onChange={set("quoted_on")} />
        </Field>
        <Field label="Valid until (optional)">
          <Input type="date" min={f.quoted_on} value={f.valid_until} onChange={set("valid_until")} />
        </Field>
      </div>
      <Field label="Payment terms (optional)">
        <Input maxLength={200} value={f.payment_terms} onChange={set("payment_terms")} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Add offer
      </Button>
    </form>
  );
}
