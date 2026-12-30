import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { today } from "@/features/purchasing/labels";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { api, call } from "@/services/api";

/** What a person measured, beside what the catalogue asks for. */
export function InspectionForm({
  sampleId,
  receiptItemId,
  variantId,
  onDone,
}: {
  sampleId?: string;
  receiptItemId?: string;
  variantId: string;
  onDone: () => void;
}) {
  const scope = useScope();
  const [f, setF] = useState({
    result: "",
    day: today(),
    checked: "",
    defective: "0",
    note: "",
  });
  const [measured, setMeasured] = useState<Record<string, string>>({});
  const variants = useQuery({
    queryKey: scope("variants", "all"),
    queryFn: () => call(api.GET("/api/v1/variants")),
  });
  const categories = useQuery({
    queryKey: scope("categories"),
    queryFn: () => call(api.GET("/api/v1/categories")),
  });
  const variant = variants.data?.find((v) => v.id === variantId);
  const attributes = categories.data?.find((c) => c.id === variant?.category_id)?.attributes ?? [];
  const set =
    (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
      setF((v) => ({ ...v, [name]: e.target.value }));
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/inspections", {
          body: {
            sample_id: sampleId ?? null,
            receipt_item_id: receiptItemId ?? null,
            result: f.result as "passed" | "failed",
            checked_on: f.day,
            checked_units: Number(f.checked),
            defective_units: Number(f.defective),
            measurements: Object.entries(measured)
              .filter(([, v]) => v.trim())
              .map(([code, value]) => ({ code, value })),
            note: f.note,
          },
        }),
      ),
    "Check recorded",
    onDone,
    ["samples", "inspections"],
  );
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Units checked">
          <Input type="number" required min={1} value={f.checked} onChange={set("checked")} />
        </Field>
        <Field label="Of these defective">
          <Input
            type="number"
            required
            min={0}
            max={f.checked || undefined}
            value={f.defective}
            onChange={set("defective")}
          />
        </Field>
        <Field label="Checked on">
          <Input type="date" required max={today()} value={f.day} onChange={set("day")} />
        </Field>
      </div>
      {attributes.length > 0 && (
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="mb-2 font-semibold">Measured (optional)</legend>
          {attributes.map((a) => {
            const wanted = variant?.attributes[a.code];
            return (
              <Field
                key={a.code}
                label={`${a.label}${a.unit_label ? `, ${a.unit_label}` : ""}`}
                hint={wanted === undefined ? "Not in the catalogue" : `Catalogue: ${String(wanted)}`}
              >
                <Input
                  maxLength={80}
                  value={measured[a.code] ?? ""}
                  onChange={(e) => setMeasured((m) => ({ ...m, [a.code]: e.target.value }))}
                />
              </Field>
            );
          })}
        </fieldset>
      )}
      <Field label="Your decision">
        <Select required value={f.result} onChange={set("result")}>
          <option value="" disabled>
            Choose
          </option>
          <option value="passed">Good enough</option>
          <option value="failed">Not good enough</option>
        </Select>
      </Field>
      <Field label="What you found">
        <Textarea required minLength={5} maxLength={500} value={f.note} onChange={set("note")} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Record check
      </Button>
    </form>
  );
}
