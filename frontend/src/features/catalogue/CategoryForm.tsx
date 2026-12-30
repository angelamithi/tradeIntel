import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";

type Category = Schemas["CategoryOut"];
type Attribute = Schemas["AttributeIn"];
interface Row extends Omit<Attribute, "choices" | "unit_label"> {
  key: string;
  choices: string;
  unit_label: string;
}

const TYPES = { number: "Number", text: "Text", choice: "Choice from a list", boolean: "Yes or no" };

/** A stable internal name from the first label. Renaming the label later keeps it. */
function codeFrom(label: string, taken: string[]): string {
  const base = label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 34) || "attribute";
  let code = base;
  for (let n = 2; taken.includes(code); n += 1) code = `${base}_${n}`;
  return code;
}

export function CategoryForm({ category, onDone }: { category?: Category; onDone: () => void }) {
  const client = useQueryClient();
  const scope = useScope();
  const [name, setName] = useState(category?.name ?? "");
  const [active, setActive] = useState(category?.is_active ?? true);
  const [rows, setRows] = useState<Row[]>(
    () =>
      category?.attributes.map((a) => ({
        ...a,
        key: a.code,
        data_type: a.data_type as Attribute["data_type"],
        choices: a.choices.join(", "),
        unit_label: a.unit_label ?? "",
      })) ?? [],
  );
  const setRow = (key: string, patch: Partial<Row>) =>
    setRows((all) => all.map((r) => (r.key === key ? { ...r, ...patch } : r)));

  const save = useMutation({
    mutationFn: async () => {
      let c = category ?? (await call(api.POST("/api/v1/categories", { body: { name } })));
      const params = { path: { category_id: c.id } };
      if (category && (name !== c.name || active !== c.is_active)) {
        c = await call(
          api.PATCH("/api/v1/categories/{category_id}", { params, body: { name, is_active: active, version: c.version } }),
        );
      }
      const taken: string[] = rows.map((r) => r.code).filter(Boolean);
      const attributes = rows.map((r) => {
        const code = r.code || codeFrom(r.label, taken);
        taken.push(code);
        return {
          code,
          label: r.label,
          data_type: r.data_type,
          unit_label: r.unit_label || null,
          required: r.required,
          choices: r.data_type === "choice" ? r.choices.split(",").map((x) => x.trim()).filter(Boolean) : [],
        };
      });
      return call(
        api.PUT("/api/v1/categories/{category_id}/attributes", { params, body: { version: c.version, attributes } }),
      );
    },
    onSuccess: () => {
      toast.success(category ? "Category saved" : "Category added");
      onDone();
    },
    onSettled: () => client.invalidateQueries({ queryKey: scope("categories") }),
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
        <Input required minLength={2} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <fieldset className="grid gap-3">
        <legend className="mb-2 font-medium">Attributes that describe its products</legend>
        {rows.map((r, n) => (
          <div key={r.key} className="grid gap-3 rounded-md border p-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label={`Attribute ${n + 1}`}>
                <Input required maxLength={60} value={r.label} onChange={(e) => setRow(r.key, { label: e.target.value })} />
              </Field>
              <Field label="Kind">
                <Select
                  value={r.data_type}
                  onChange={(e) => setRow(r.key, { data_type: e.target.value as Attribute["data_type"] })}
                >
                  {Object.entries(TYPES).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </Select>
              </Field>
              {r.data_type === "number" && (
                <Field label="Unit (optional)">
                  <Input maxLength={20} value={r.unit_label} onChange={(e) => setRow(r.key, { unit_label: e.target.value })} />
                </Field>
              )}
              {r.data_type === "choice" && (
                <Field label="Choices, separated by commas">
                  <Input required value={r.choices} onChange={(e) => setRow(r.key, { choices: e.target.value })} />
                </Field>
              )}
            </div>
            <div className="flex items-center justify-between gap-3">
              <label className="flex min-h-10 items-center gap-3">
                <input
                  type="checkbox"
                  className="size-5 accent-teal"
                  checked={r.required}
                  onChange={(e) => setRow(r.key, { required: e.target.checked })}
                />
                Required
              </label>
              <Button
                variant="ghost"
                size="icon"
                className="text-red"
                aria-label={`Remove attribute ${n + 1}`}
                onClick={() => setRows((all) => all.filter((x) => x.key !== r.key))}
              >
                <Trash2 />
              </Button>
            </div>
          </div>
        ))}
        <Button
          variant="ghost"
          size="sm"
          className="justify-self-start"
          disabled={rows.length >= 30}
          onClick={() =>
            setRows((all) => [
              ...all,
              { key: crypto.randomUUID(), code: "", label: "", data_type: "number", unit_label: "", choices: "", required: false },
            ])
          }
        >
          <Plus /> Add attribute
        </Button>
      </fieldset>
      {category && (
        <label className="flex min-h-10 items-center gap-3">
          <input type="checkbox" className="size-5 accent-teal" checked={active} onChange={(e) => setActive(e.target.checked)} />
          Offer this category for new products and surveys
        </label>
      )}
      <FormError error={save.error} />
      <Button type="submit" pending={save.isPending}>
        {category ? "Save category" : "Add category"}
      </Button>
    </form>
  );
}
