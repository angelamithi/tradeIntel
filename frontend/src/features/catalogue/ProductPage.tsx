import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { toast } from "sonner";
import { Documents } from "@/components/Documents";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { quantity } from "@/features/research/labels";
import { useCan, useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { ApiError, errorMessage } from "@/services/errors";
import { useCategories } from "./CataloguePage";

type Variant = Schemas["VariantOut"];
type Attribute = Schemas["AttributeOut"];

export default function ProductPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("product", id),
    queryFn: () => call(api.GET("/api/v1/products/{product_id}", { params: { path: { product_id: id } }, }),),
  });
  return (
    <>
      <Link to="/catalogue" className="mb-3 inline-block text-teal underline underline-offset-3">
        All products
      </Link>
      <QueryState query={query}>{query.data && <Detail product={query.data} />}</QueryState>
    </>
  );
}

function Detail({ product }: { product: Schemas["ProductOut"] }) {
  const can = useCan();
  const scope = useScope();
  const categories = useCategories();
  const [editing, setEditing] = useState<Variant | "new">();
  const attributes = categories.data?.find((c) => c.id === product.category_id)?.attributes ?? [];
  const query = useQuery({
    queryKey: scope("variants", product.id),
    queryFn: () => call(api.GET("/api/v1/variants", { params: { query: { product_id: product.id } }, }),),
  });
  const describe = (v: Variant) =>
    attributes
      .filter((a) => v.attributes[a.code] !== undefined)
      .map((a) => {
        const value = v.attributes[a.code];
        const text = typeof value === "boolean" ? (value ? "yes" : "no") : String(value);
        return `${a.label} ${text}${a.unit_label ? ` ${a.unit_label}` : ""}`;
      })
      .join(", ");
  return (
    <>
      <PageHeader
        title={product.name}
        description={product.description || product.category_name}
        action={can("catalogue:manage") && <Button onClick={() => setEditing("new")}>Add variant</Button>}
      />
      <QueryState
        query={query}
        isEmpty={query.data?.length === 0}
        empty="No variants yet. Add one for each size or version that is priced separately."
      >
        <DataTable
          caption="Variants"
          rows={query.data ?? []}
          rowKey={(v) => v.id}
          columns={[
            {
              header: "Variant",
              cell: (v) => (
                <>
                  <strong>{v.name}</strong> {!v.is_active && <Badge>Archived</Badge>}
                  <span className="block text-muted">{v.sku}</span>
                </>
              ),
            },
            { header: "Attributes", cell: (v) => describe(v), className: "md:max-w-80", },
            {
              header: "Packs",
              cell: (v) =>
                v.packs.length === 0 ? (
                  <span className="text-muted">Sold by {v.base_unit_code}</span>
                ) : (
                  v.packs.map((p) => (
                    <span key={p.unit_code} className="block">
                      1 {p.unit_code} = {quantity(String(p.factor))} {v.base_unit_code}
                    </span>
                  ))
                ),
            },
            {
              header: "Actions",
              cell: (v) =>
                can("catalogue:manage") && (
                  <Button variant="link" aria-label={`Edit ${v.name}`} onClick={() => setEditing(v)}>
                    Edit
                  </Button>
                ),
            },
          ]}
        />
      </QueryState>
      <section className="mt-10">
        <h2 className="mb-3 text-lg">Files</h2>
        <Documents owner="product" id={product.id} editable={can("catalogue:manage")} />
      </section>
      <Dialog
        open={!!editing}
        onOpenChange={() => setEditing(undefined)}
        title={editing === "new" ? "Add variant" : "Edit variant"}
      >
        {editing && (
          <VariantForm
            productId={product.id}
            variant={editing === "new" ? undefined : editing}
            attributes={attributes}
            onDone={() => setEditing(undefined)}
          />
        )}
      </Dialog>
    </>
  );
}

function VariantForm({
  productId,
  variant,
  attributes,
  onDone,
}: {
  productId: string;
  variant?: Variant;
  attributes: Attribute[];
  onDone: () => void;
}) {
  const client = useQueryClient();
  const scope = useScope();
  const units = useQuery({
    queryKey: scope("units"),
    queryFn: () => call(api.GET("/api/v1/units")),
    staleTime: Infinity,
  });
  const [form, setForm] = useState({
    name: variant?.name ?? "",
    sku: variant?.sku ?? "",
    base_unit_code: variant?.base_unit_code ?? "piece",
    barcodes: variant?.barcodes.join(", ") ?? "",
    brand_id: variant?.brand_id ?? "",
    hs_code: variant?.hs_code ?? "",
    is_active: variant?.is_active ?? true,
  });
  const brands = useQuery({
    queryKey: scope("brands"),
    queryFn: () => call(api.GET("/api/v1/brands")),
  });
  const [newBrand, setNewBrand] = useState("");
  const addBrand = useMutation({
    mutationFn: () => call(api.POST("/api/v1/brands", { body: { name: newBrand } })),
    onSuccess: async (b) => {
      await client.invalidateQueries({ queryKey: scope("brands") });
      set({ brand_id: b.id });
      setNewBrand("");
    },
  });
  const [values, setValues] = useState<Record<string, unknown>>(variant?.attributes ?? {});
  const [packs, setPacks] = useState(
    () => variant?.packs.map((p) => ({ unit_code: p.unit_code, factor: quantity(String(p.factor)).replaceAll(",", ""), })) ?? [],
  );
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: form.name,
        sku: form.sku,
        base_unit_code: form.base_unit_code,
        brand_id: form.brand_id || null,
        hs_code: form.hs_code || null,
        attributes: values,
        barcodes: form.barcodes.split(",").map((b) => b.trim()).filter(Boolean),
        packs,
      };
      return variant
        ? call(
            api.PUT("/api/v1/variants/{variant_id}", {
              params: { path: { variant_id: variant.id } },
              body: { ...body, is_active: form.is_active, version: variant.version, },
            }),
          )
        : call(api.POST("/api/v1/products/{product_id}/variants", { params: { path: { product_id: productId } }, body, }),);
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("variants") });
      await client.invalidateQueries({ queryKey: scope("product", productId) });
      toast.success(variant ? "Variant saved" : "Variant added");
      onDone();
    },
  });
  const fieldError = (code: string) =>
    save.error instanceof ApiError ? save.error.fields.find((f) => f.field === `attributes.${code}`)?.message : undefined;
  const setValue = (code: string, value: unknown) =>
    setValues((all) => {
      const next = { ...all };
      if (value === "" || value === undefined) delete next[code];
      else next[code] = value;
      return next;
    });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name" hint="Such as 40 x 40 cm, 300 GSM">
          <Input required minLength={2} maxLength={120} value={form.name} onChange={(e) => set({ name: e.target.value })} />
        </Field>
        <Field label="SKU" hint="Your own code">
          <Input
            required
            pattern="[A-Za-z0-9._\/\-]{2,40}"
            maxLength={40}
            value={form.sku}
            onChange={(e) => set({ sku: e.target.value })}
          />
        </Field>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Brand (optional)">
          <Select value={form.brand_id} onChange={(e) => set({ brand_id: e.target.value })}>
            <option value="">No brand</option>
            {brands.data?.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="New brand (optional)" error={addBrand.error ? errorMessage(addBrand.error) : undefined}>
          <Input maxLength={120} value={newBrand} onChange={(e) => setNewBrand(e.target.value)} />
        </Field>
        {newBrand.trim().length > 1 && (
          <Button
            variant="secondary"
            size="sm"
            className="justify-self-start sm:col-start-2"
            pending={addBrand.isPending}
            onClick={() => addBrand.mutate()}
          >
            Add {newBrand.trim()}
          </Button>
        )}
      </div>
      {attributes.length > 0 && (
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="sr-only">Attributes</legend>
          {attributes.map((a) => {
            const label = `${a.label}${a.unit_label ? ` (${a.unit_label})` : ""}${a.required ? "" : " (optional)"}`;
            const value = values[a.code];
            return (
              <Field key={a.code} label={label} error={fieldError(a.code)}>
                {a.data_type === "choice" || a.data_type === "boolean" ? (
                  <Select
                    required={a.required}
                    value={value === undefined ? "" : String(value)}
                    onChange={(e) =>
                      setValue(
                        a.code,
                        a.data_type === "boolean" && e.target.value !== "" ? e.target.value === "true" : e.target.value,
                      )
                    }
                  >
                    <option value="">Not set</option>
                    {(a.data_type === "boolean" ? ["true", "false"] : a.choices).map((c) => (
                      <option key={c} value={c}>
                        {c === "true" ? "Yes" : c === "false" ? "No" : c}
                      </option>
                    ))}
                  </Select>
                ) : (
                  <Input
                    required={a.required}
                    type={a.data_type === "number" ? "number" : "text"}
                    step="any"
                    maxLength={200}
                    value={value === undefined ? "" : String(value)}
                    onChange={(e) =>
                      setValue(
                        a.code,
                        a.data_type === "number" && e.target.value !== "" ? Number(e.target.value) : e.target.value,
                      )
                    }
                  />
                )}
              </Field>
            );
          })}
        </fieldset>
      )}
      <Field
        label="HS code (optional)"
        hint="Customs classification. Let your clearing agent decide it; a wrong code can cost money."
      >
        <Input
          inputMode="numeric"
          pattern="\d{4,12}"
          value={form.hs_code}
          onChange={(e) => set({ hs_code: e.target.value })}
        />
      </Field>
      <Field label="Counted in" hint={variant ? "Cannot be changed, because prices are recorded in it" : undefined}>
        <Select disabled={!!variant} value={form.base_unit_code} onChange={(e) => set({ base_unit_code: e.target.value })}>
          {units.data?.map((u) => (
            <option key={u.code} value={u.code}>
              {u.name}
            </option>
          ))}
        </Select>
      </Field>
      <fieldset className="grid gap-2">
        <legend className="mb-1.5 font-medium">Packs</legend>
        {packs.map((p, n) => (
          // Rows have no identity of their own, and the controls are fully controlled.
          <div key={n} className="flex items-center gap-2">
            <span>1</span>
            <Select
              aria-label={`Pack ${n + 1}`}
              value={p.unit_code}
              onChange={(e) => setPacks((all) => all.map((x, i) => (i === n ? { ...x, unit_code: e.target.value } : x)))}
            >
              {units.data
                ?.filter((u) => u.code !== form.base_unit_code)
                .map((u) => (
                  <option key={u.code} value={u.code}>
                    {u.name}
                  </option>
                ))}
            </Select>
            <span>=</span>
            <Input
              required
              aria-label={`How many in pack ${n + 1}`}
              inputMode="decimal"
              pattern="\d+(\.\d{1,6})?"
              value={p.factor}
              onChange={(e) => setPacks((all) => all.map((x, i) => (i === n ? { ...x, factor: e.target.value } : x)))}
            />
            <Button
              variant="ghost"
              size="icon"
              className="text-red"
              aria-label={`Remove pack ${n + 1}`}
              onClick={() => setPacks((all) => all.filter((_, i) => i !== n))}
            >
              <Trash2 />
            </Button>
          </div>
        ))}
        <Button
          variant="ghost"
          size="sm"
          className="justify-self-start"
          onClick={() => setPacks((all) => [...all, { unit_code: "carton", factor: "" }])}
        >
          <Plus /> Add pack
        </Button>
      </fieldset>
      <Field label="Barcodes, separated by commas (optional)">
        <Input value={form.barcodes} onChange={(e) => set({ barcodes: e.target.value })} />
      </Field>
      {variant && (
        <label className="flex min-h-10 items-center gap-3">
          <input
            type="checkbox"
            className="size-5 accent-teal"
            checked={form.is_active}
            onChange={(e) => set({ is_active: e.target.checked })}
          />
          Offer in new surveys
        </label>
      )}
      <FormError error={save.error} />
      <Button type="submit" pending={save.isPending}>
        {variant ? "Save variant" : "Add variant"}
      </Button>
    </form>
  );
}
