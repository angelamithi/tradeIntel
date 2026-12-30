import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input } from "@/components/ui/form";
import { QueryState } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { useCan, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { COMPONENTS, SCENARIOS, plain } from "./labels";

type Setup = Schemas["SetupOut"];
type Part = keyof Setup["weights"];
type ScenarioName = keyof typeof SCENARIOS;

export function useSetup() {
  const scope = useScope();
  return useQuery({ queryKey: scope("setup"), queryFn: () => call(api.GET("/api/v1/opportunities/setup")) });
}

export function Assumptions() {
  const query = useSetup();
  return <QueryState query={query}>{query.data && <Form key={query.data.version} setup={query.data} />}</QueryState>;
}

const MONEY = [
  ["capital_available", "Capital available", "Products that need more are marked"],
  ["monthly_fixed_costs", "Fixed costs a month", "Used for the break-even quantity"],
  ["monthly_profit_target", "Profit target a month", "Used for the quantity to sell"],
] as const;
const ASSUMED = [
  ["share_percent", "Share of surveyed demand you win, %"],
  ["price_change_percent", "Change in selling price, %"],
  ["cost_change_percent", "Change in cost, %"],
] as const;

/** Shows decimals without trailing zeros, so that saving unchanged values reads the same. */
const text = (v: string | null) => (v === null ? "" : plain(v));

function Form({ setup }: { setup: Setup }) {
  const client = useQueryClient();
  const scope = useScope();
  const { base_currency: currency, timezone } = useTenant();
  const editable = useCan()("opportunity:manage");
  const [weights, setWeights] = useState(setup.weights);
  const [scenarios, setScenarios] = useState(setup.scenarios);
  const [values, setValues] = useState({
    sales_tax_percent: text(setup.sales_tax_percent),
    stock_days: String(setup.stock_days),
    capital_available: text(setup.capital_available),
    monthly_fixed_costs: text(setup.monthly_fixed_costs),
    monthly_profit_target: text(setup.monthly_profit_target),
  });
  const sum = Object.values(weights).reduce((a, b) => a + b, 0);
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/v1/opportunities/setup", {
          body: {
            version: setup.version,
            weights,
            scenarios,
            stock_days: Number(values.stock_days),
            sales_tax_percent: values.sales_tax_percent || null,
            capital_available: values.capital_available || null,
            monthly_fixed_costs: values.monthly_fixed_costs || null,
            monthly_profit_target: values.monthly_profit_target || null,
          },
        }),
      ),
    onSuccess: async (data) => {
      client.setQueryData(scope("setup"), data);
      await client.invalidateQueries({ queryKey: scope("opportunities") });
      toast.success("Assumptions saved");
    },
  });
  const change = (name: keyof typeof values) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setValues((v) => ({ ...v, [name]: e.target.value }));
  return (
    <form
      className="grid max-w-3xl gap-9"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <p className={setup.version === 0 ? "rounded-md bg-amber-tint px-4 py-3 text-amber" : "text-muted"}>
        {setup.version === 0
          ? "These are starting values, not facts about your business. Check them before you rely on the ranking."
          : `Version ${setup.version}, saved ${setup.changed_at ? formatDateTime(setup.changed_at, timezone) : ""}. Saving makes a new version; saved lists keep theirs.`}
      </p>
      <fieldset disabled={!editable} className="grid gap-4">
        <legend className="mb-3 text-lg font-semibold">What counts in the score</legend>
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          {(Object.keys(COMPONENTS) as Part[]).map((c) => (
            <Field key={c} label={COMPONENTS[c] ?? c}>
              <Input
                type="number"
                required
                min={0}
                max={100}
                value={weights[c]}
                onChange={(e) => setWeights((w) => ({ ...w, [c]: Number(e.target.value) }))}
              />
            </Field>
          ))}
        </div>
        <p role="status" className={sum === 100 ? "text-muted" : "font-medium text-red"}>
          Together {sum} of 100{sum !== 100 && ". The weights must add up to 100."}
        </p>
      </fieldset>
      <fieldset disabled={!editable} className="grid gap-4">
        <legend className="mb-3 text-lg font-semibold">Your business</legend>
        <div className="grid items-start gap-4 sm:grid-cols-2">
          <Field
            label="Sales tax included in prices, %"
            hint="Takes the tax out of surveyed prices. Ask your accountant. Without it, those prices are left out."
          >
            <Input inputMode="decimal" pattern="\d{1,3}(\.\d{1,3})?" value={values.sales_tax_percent} onChange={change("sales_tax_percent")} />
          </Field>
          <Field label="Days until stock is sold" hint="From arrival to the last sale">
            <Input type="number" required min={1} max={365} value={values.stock_days} onChange={change("stock_days")} />
          </Field>
          {MONEY.map(([name, label, hint]) => (
            <Field key={name} label={`${label}, ${currency}`} hint={`${hint}. Leave empty if not decided`}>
              <Input inputMode="decimal" pattern="\d{1,16}(\.\d{1,2})?" value={values[name]} onChange={change(name)} />
            </Field>
          ))}
        </div>
      </fieldset>
      <fieldset disabled={!editable} className="grid gap-5">
        <legend className="mb-3 text-lg font-semibold">Scenarios</legend>
        {(Object.keys(SCENARIOS) as ScenarioName[]).map((s) => (
          <div key={s} role="group" aria-label={SCENARIOS[s]} className="grid gap-2">
            <h3>{SCENARIOS[s]}</h3>
            <div className="grid items-end gap-4 sm:grid-cols-3">
              {ASSUMED.map(([name, label]) => (
                <Field key={name} label={label}>
                  <Input
                    type="number"
                    required
                    step="0.01"
                    min={name === "share_percent" ? 0 : -90}
                    max={name === "share_percent" ? 100 : 300}
                    value={scenarios[s][name]}
                    onChange={(e) =>
                      setScenarios((all) => ({ ...all, [s]: { ...all[s], [name]: e.target.value } }))
                    }
                  />
                </Field>
              ))}
            </div>
          </div>
        ))}
      </fieldset>
      <FormError error={save.error} />
      {editable && (
        <Button type="submit" className="justify-self-start" pending={save.isPending} disabled={sum !== 100}>
          Save assumptions
        </Button>
      )}
    </form>
  );
}
