import { Camera, MapPin, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { toast } from "sonner";
import { LocalPhoto } from "@/components/Photo";
import { Button } from "@/components/ui/button";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { PageHeader } from "@/components/ui/page";
import { BUSINESS_TYPES, COMMITMENTS, FREQUENCIES, LEVELS, TAX, TERMS, willingness } from "@/features/research/labels";
import { currentPosition } from "@/native/position";
import { type Problems, draftTitle, findProblems, needsPackSize, newItem } from "@/offline/draft";
import { useField } from "@/offline/FieldContext";
import { shrinkPhoto } from "@/offline/photo";
import { getStore } from "@/offline/store";
import { NoticeText } from "@/features/privacy/Notice";
import type { Draft, DraftData, DraftItem, DraftPhoto, FieldData, NewBusiness } from "@/offline/types";

/** Often quoted in the region. Without an exchange rate the server marks such prices as not comparable. */
const CURRENCIES = ["KES", "UGX", "TZS", "USD", "EUR"];
const MAX_PHOTOS = 6;

/**
 * The page is built anew when the connection returns, because the surrounding layout changes. The new one waits for
 * the last save of the old one, so that the most recent keystrokes are not lost.
 */
let lastSave: Promise<void> = Promise.resolve();

export default function SurveyPage() {
  const id = useParams().id ?? "";
  const { profile } = useField();
  const [draft, setDraft] = useState<Draft | null>();
  useEffect(() => {
    void lastSave
      .then(getStore)
      .then((s) => s.getDraft(profile, id))
      .then((d) => setDraft(d ?? null));
  }, [id, profile]);
  if (draft === undefined) return null;
  if (draft === null) {
    return (
      <>
        <PageHeader
          title="This survey is not on this device"
          description="It was sent, deleted, or started elsewhere."
        />
        <Button asChild>
          <Link to="/field">Back to surveys</Link>
        </Button>
      </>
    );
  }
  return <Editor key={draft.id} initial={draft} />;
}

function Editor({ initial }: { initial: Draft }) {
  const { data: field, profile, reload, sync } = useField();
  const navigate = useNavigate();
  const [data, setData] = useState(initial.data);
  const [photos, setPhotos] = useState<DraftPhoto[]>([]);
  const [problems, setProblems] = useState<Problems>({});
  const [saved, setSaved] = useState(true);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // Once the server has the survey, only its photos are still to be sent and the content is fixed.
  const locked = initial.surveySent;
  const latest = useRef(data);
  const dirty = useRef(false);

  const save = useCallback(
    async (status: Draft["status"] = "draft") => {
      const draft: Draft = {
        ...initial,
        status,
        error: "",
        data: latest.current,
        updatedAt: Date.now(),
      };
      dirty.current = false;
      lastSave = lastSave.catch(() => undefined).then(async () => (await getStore()).saveDraft(draft));
      await lastSave;
      setSaved(true);
    },
    [initial],
  );
  const change = (patch: Partial<DraftData>) => {
    latest.current = { ...latest.current, ...patch };
    dirty.current = true;
    setData(latest.current);
    setSaved(false);
  };

  useEffect(() => {
    void getStore()
      .then((s) => s.listPhotos(profile, initial.id))
      .then(setPhotos);
  }, [initial.id, profile]);

  // Phones close pages without warning, so save shortly after each change and whenever the page is hidden.
  useEffect(() => {
    if (saved || locked) return;
    const timer = setTimeout(() => void save(), 400);
    const now = () => document.visibilityState === "hidden" && void save();
    document.addEventListener("visibilitychange", now);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", now);
    };
  }, [saved, locked, save, data]);

  useEffect(
    () => () => {
      if (dirty.current) void save();
    },
    [save],
  );

  async function finish() {
    const found = locked ? {} : findProblems(data, field);
    setProblems(found);
    if (Object.keys(found).length > 0) {
      requestAnimationFrame(() => document.querySelector<HTMLElement>("[aria-invalid=true], [data-problem]")?.focus());
      return;
    }
    await save("ready");
    await reload();
    await navigate("/field");
    void sync(true);
  }

  async function addPhotos(files: File[]) {
    const store = await getStore();
    for (const file of files.slice(0, MAX_PHOTOS - photos.length)) {
      try {
        const photo = {
          id: crypto.randomUUID(),
          draftId: initial.id,
          bytes: await shrinkPhoto(file),
        };
        await store.addPhoto(profile, photo);
        setPhotos((p) => [...p, photo]);
      } catch (e) {
        toast.error(e instanceof Error ? e.message : "This photo could not be added");
      }
    }
  }

  const setItem = (key: string, patch: Partial<DraftItem>) =>
    change({
      items: latest.current.items.map((i) => (i.key === key ? { ...i, ...patch } : i)),
    });

  return (
    <div className="max-w-3xl">
      <PageHeader
        title={initial.revision > 1 ? "Correct survey" : "Survey"}
        description={
          <span role="status">
            {draftTitle(data)}. {saved ? "Saved on this device." : "Saving"}
          </span>
        }
      />
      {initial.error && (
        <p role="alert" className="mb-5 rounded-md bg-red-tint px-4 py-3 text-red">
          The server refused this survey: {initial.error}
        </p>
      )}
      <form
        noValidate
        className="grid gap-9"
        onSubmit={(e) => {
          e.preventDefault();
          void finish();
        }}
      >
        <fieldset disabled={locked} className="grid min-w-0 gap-9">
          <Business data={data} change={change} field={field} problems={problems} fixed={initial.revision > 1} />
          <section>
            <h2 className="mb-1 text-lg">Products</h2>
            <p className="mb-3 text-muted">Record prices as the buyer says them. They are compared later.</p>
            {problems.items && (
              <p tabIndex={-1} data-problem className="mb-3 text-red">
                {problems.items}
              </p>
            )}
            <div className="grid gap-5">
              {data.items.map((item, n) => (
                <Item
                  key={item.key}
                  item={item}
                  number={n + 1}
                  field={field}
                  problems={problems}
                  set={(patch) => setItem(item.key, patch)}
                  remove={
                    data.items.length > 1
                      ? () =>
                          change({
                            items: data.items.filter((i) => i.key !== item.key),
                          })
                      : undefined
                  }
                />
              ))}
            </div>
            <Button
              variant="secondary"
              className="mt-4"
              disabled={data.items.length >= 30}
              onClick={() =>
                change({
                  items: [...data.items, newItem(profile.baseCurrency)],
                })
              }
            >
              <Plus /> Add another product
            </Button>
          </section>
        </fieldset>

        <section>
          <h2 className="mb-1 text-lg">Photos</h2>
          <p className="mb-3 text-muted">Products, labels and price lists. Avoid people. Up to {MAX_PHOTOS}.</p>
          <div className="mb-3 grid grid-cols-3 gap-3 sm:grid-cols-6">
            {photos.map((p, n) => (
              <div key={p.id} className="relative">
                <LocalPhoto bytes={p.bytes} alt={`Photo ${n + 1}`} />
                <button
                  type="button"
                  aria-label={`Remove photo ${n + 1}`}
                  className="absolute top-1 right-1 cursor-pointer rounded-full bg-white p-2 text-red shadow"
                  onClick={async () => {
                    await (await getStore()).removePhoto(profile, p.id);
                    setPhotos((all) => all.filter((x) => x.id !== p.id));
                  }}
                >
                  <Trash2 className="size-4" aria-hidden />
                </button>
              </div>
            ))}
          </div>
          {photos.length < MAX_PHOTOS && (
            <label className="inline-flex min-h-10 cursor-pointer items-center gap-2 rounded-md border px-4 font-semibold hover:bg-mist has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-teal">
              <Camera className="size-4" aria-hidden /> Add photos
              <input
                type="file"
                accept="image/*"
                multiple
                className="sr-only"
                onChange={(e) => {
                  // Copied now: clearing the input below also empties its list.
                  void addPhotos(Array.from(e.target.files ?? []));
                  e.target.value = "";
                }}
              />
            </label>
          )}
        </section>

        <fieldset disabled={locked} className="grid min-w-0 gap-4">
          <h2 className="text-lg">Next steps</h2>
          <Field label="Notes (optional)">
            <Textarea maxLength={1000} value={data.notes} onChange={(e) => change({ notes: e.target.value })} />
          </Field>
          {initial.revision === 1 && (
            <div className="grid gap-4 sm:grid-cols-[12rem_1fr]">
              <Field label="Follow up on (optional)">
                <Input
                  type="date"
                  value={data.follow_up_on}
                  onChange={(e) => change({ follow_up_on: e.target.value })}
                />
              </Field>
              {data.follow_up_on && (
                <Field label="What about?">
                  <Input
                    maxLength={1000}
                    value={data.follow_up_note}
                    onChange={(e) => change({ follow_up_note: e.target.value })}
                  />
                </Field>
              )}
            </div>
          )}
        </fieldset>

        {Object.keys(problems).length > 0 && (
          <p role="alert" className="text-red">
            Some answers are missing. They are marked above.
          </p>
        )}
        <div className="flex flex-wrap justify-between gap-3 border-t pt-5">
          <Button type="submit">Finish and send</Button>
          {confirmDelete ? (
            <Button
              variant="danger"
              onClick={async () => {
                dirty.current = false;
                await lastSave;
                await (await getStore()).removeDraft(profile, initial.id);
                await reload();
                await navigate("/field", { replace: true });
              }}
            >
              Yes, delete it
            </Button>
          ) : (
            <Button variant="secondary" className="text-red" onClick={() => setConfirmDelete(true)}>
              Delete from this device
            </Button>
          )}
        </div>
      </form>
    </div>
  );
}

function Business({
  data,
  change,
  field,
  problems,
  fixed,
}: {
  data: DraftData;
  change: (p: Partial<DraftData>) => void;
  field: FieldData | undefined;
  problems: Problems;
  fixed: boolean;
}) {
  const [search, setSearch] = useState("");
  const [locating, setLocating] = useState(false);
  const b = data.business;
  const set = (patch: Partial<NewBusiness>) => change({ business: { ...b, ...patch } });
  const matches = useMemo(() => {
    const q = search.trim().toLowerCase();
    const all = field?.customers ?? [];
    return (q ? all.filter((c) => `${c.name} ${c.town} ${c.area}`.toLowerCase().includes(q)) : all).slice(0, 8);
  }, [search, field]);

  if (fixed) return null;
  return (
    <section>
      <h2 className="mb-3 text-lg">Business</h2>
      <div className="mb-4 flex flex-wrap gap-x-6 gap-y-2">
        {(["existing", "new"] as const).map((mode) => (
          <label key={mode} className="flex min-h-10 items-center gap-2.5">
            <input
              type="radio"
              name="mode"
              className="size-5 accent-teal"
              checked={data.mode === mode}
              onChange={() => change({ mode })}
            />
            {mode === "existing" ? "On my list" : "New business"}
          </label>
        ))}
      </div>
      {data.mode === "existing" ? (
        data.customer_id ? (
          <p className="flex flex-wrap items-center gap-x-4">
            <strong>{data.customer_label}</strong>
            <Button variant="link" onClick={() => change({ customer_id: "", customer_label: "" })}>
              Choose another
            </Button>
          </p>
        ) : (
          <>
            <Field label="Find by name or place" error={problems.customer}>
              <Input type="search" value={search} onChange={(e) => setSearch(e.target.value)} />
            </Field>
            <ul className="mt-2 border-t">
              {matches.map((c) => (
                <li key={c.id} className="border-b">
                  <button
                    type="button"
                    className="min-h-11 w-full cursor-pointer py-2 text-left hover:bg-mist"
                    onClick={() =>
                      change({
                        customer_id: c.id,
                        customer_label: `${c.name}, ${c.town}`,
                      })
                    }
                  >
                    <strong>{c.name}</strong>
                    <span className="text-muted">
                      , {c.town}
                      {c.area && `, ${c.area}`}
                    </span>
                  </button>
                </li>
              ))}
              {matches.length === 0 && <li className="py-3 text-muted">None found. Add it as a new business.</li>}
            </ul>
          </>
        )
      ) : (
        <div className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Business name" error={problems.name}>
              <Input maxLength={120} value={b.name} onChange={(e) => set({ name: e.target.value })} />
            </Field>
            <Field label="Type">
              <Select value={b.business_type} onChange={(e) => set({ business_type: e.target.value })}>
                {Object.entries(BUSINESS_TYPES).map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Town" error={problems.town}>
              <Input maxLength={120} value={b.town} onChange={(e) => set({ town: e.target.value })} />
            </Field>
            <Field label="Area or street (optional)">
              <Input maxLength={120} value={b.area} onChange={(e) => set({ area: e.target.value })} />
            </Field>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            {b.location ? (
              <>
                <span>Location added</span>
                <Button variant="link" onClick={() => set({ location: null })}>
                  Remove location
                </Button>
              </>
            ) : (
              <Button
                variant="secondary"
                size="sm"
                pending={locating}
                onClick={async () => {
                  setLocating(true);
                  try {
                    set({ location: await currentPosition() });
                  } catch {
                    toast.error("The location is not available. You can go on without it.");
                  } finally {
                    setLocating(false);
                  }
                }}
              >
                <MapPin /> Add location, if they agree
              </Button>
            )}
          </div>
          <fieldset className="grid gap-4 border-t pt-4">
            <legend className="sr-only">Contact person</legend>
            <p className="text-muted">Contact person, only if a follow-up is wanted</p>
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label="Name (optional)" error={problems.contact}>
                <Input maxLength={120} value={b.contact_name} onChange={(e) => set({ contact_name: e.target.value })} />
              </Field>
              <Field label="Role (optional)">
                <Input maxLength={120} value={b.contact_role} onChange={(e) => set({ contact_role: e.target.value })} />
              </Field>
              <Field label="Phone (optional)">
                <Input
                  type="tel"
                  maxLength={20}
                  value={b.contact_phone}
                  onChange={(e) => set({ contact_phone: e.target.value })}
                />
              </Field>
            </div>
            {(b.contact_name || b.contact_phone) && (
              <div className="grid gap-3">
                <NoticeText notices={field?.notices} />
                <label className="flex items-start gap-3">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-5 shrink-0 accent-teal"
                    aria-invalid={problems.notice ? true : undefined}
                    checked={b.notice_given}
                    onChange={(e) => set({ notice_given: e.target.checked })}
                  />
                  I told them who keeps their details, that it is for follow-up about these products, and that they can
                  ask to have them deleted
                </label>
                {problems.notice && <p className="mt-1 text-sm text-red">{problems.notice}</p>}
              </div>
            )}
          </fieldset>
        </div>
      )}
    </section>
  );
}

const OTHER = "other";

function Item({
  item,
  number,
  field,
  problems,
  set,
  remove,
}: {
  item: DraftItem;
  number: number;
  field: FieldData | undefined;
  problems: Problems;
  set: (p: Partial<DraftItem>) => void;
  remove?: () => void;
}) {
  const at = (name: string) => problems[`${item.key}.${name}`];
  const variants = field?.variants.filter((v) => v.category_id === item.category_id) ?? [];
  const variant = variants.find((v) => v.id === item.variant_id);
  const [described, setDescribed] = useState(item.product_text !== "");
  const unitName = (code: string) => field?.units.find((u) => u.code === code)?.name.toLowerCase() ?? code;
  const base = variant?.base_unit_code ?? item.base_unit_code;
  const price = (name: "buying_price" | "selling_price" | "target_price", label: string) => (
    <Field label={label} error={at(name)}>
      <Input
        inputMode="decimal"
        value={item[name]}
        onChange={(e) => set({ [name]: e.target.value.replace(/[,\s]/g, "") })}
      />
    </Field>
  );
  return (
    <fieldset className="grid gap-4 rounded-md border p-4">
      <legend className="px-1 font-semibold">Product {number}</legend>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Category" error={at("category_id")}>
          <Select value={item.category_id} onChange={(e) => set({ category_id: e.target.value, variant_id: "" })}>
            <option value="" disabled>
              Choose
            </option>
            {field?.categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Product" error={described ? undefined : at("product")}>
          <Select
            disabled={!item.category_id}
            value={described ? OTHER : item.variant_id}
            onChange={(e) => {
              const id = e.target.value;
              const chosen = variants.find((v) => v.id === id);
              setDescribed(id === OTHER);
              set(
                chosen
                  ? {
                      variant_id: id,
                      product_text: "",
                      unit_code: chosen.base_unit_code,
                      units_per_pack: "",
                    }
                  : { variant_id: "" },
              );
            }}
          >
            <option value="" disabled>
              Choose
            </option>
            {variants.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
            <option value={OTHER}>Not on the list</option>
          </Select>
        </Field>
        {described && (
          <>
            <Field label="Describe the product" hint="Size, weight, material" error={at("product")}>
              <Input
                maxLength={200}
                value={item.product_text}
                onChange={(e) => set({ product_text: e.target.value })}
              />
            </Field>
            <Field label="Counted in">
              <Select value={item.base_unit_code} onChange={(e) => set({ base_unit_code: e.target.value })}>
                {field?.units.map((u) => (
                  <option key={u.code} value={u.code}>
                    {u.name}
                  </option>
                ))}
              </Select>
            </Field>
          </>
        )}
        <Field label="Price is for one">
          <Select value={item.unit_code} onChange={(e) => set({ unit_code: e.target.value })}>
            {field?.units.map((u) => (
              <option key={u.code} value={u.code}>
                {u.name}
              </option>
            ))}
          </Select>
        </Field>
        {(needsPackSize(item, field) || item.units_per_pack) && (
          <Field label={`How many ${unitName(base)} in one ${unitName(item.unit_code)}?`} error={at("units_per_pack")}>
            <Input
              inputMode="decimal"
              value={item.units_per_pack}
              onChange={(e) => set({ units_per_pack: e.target.value })}
            />
          </Field>
        )}
      </div>
      <div className="max-w-60">
        <Field label="Currency of the prices">
          <Select value={item.currency} onChange={(e) => set({ currency: e.target.value })}>
            {[...new Set([field?.base_currency ?? item.currency, item.currency, ...CURRENCIES])].map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        {price("buying_price", `They pay (${item.currency})`)}
        {price("selling_price", `They sell at (${item.currency})`)}
        {price("target_price", `They would pay (${item.currency})`)}
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Tax">
          <Select value={item.tax_basis} onChange={(e) => set({ tax_basis: e.target.value as DraftItem["tax_basis"] })}>
            {Object.entries(TAX).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Buys at">
          <Select
            value={item.price_level}
            onChange={(e) => set({ price_level: e.target.value as DraftItem["price_level"] })}
          >
            {Object.entries(LEVELS).map(([v, l]) => (
              <option key={v} value={v}>
                {l} price
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label="Estimated need per month"
          hint={`In ${unitName(item.unit_code)}, optional`}
          error={at("monthly_demand")}
        >
          <Input
            inputMode="decimal"
            value={item.monthly_demand}
            onChange={(e) => set({ monthly_demand: e.target.value.replace(/[,\s]/g, "") })}
          />
        </Field>
      </div>
      <details>
        <summary className="min-h-10 cursor-pointer py-2 text-teal">Supplier, quality and interest</summary>
        <div className="mt-2 grid gap-4 sm:grid-cols-2">
          <Field label="Brand">
            <Input maxLength={120} value={item.brand_text} onChange={(e) => set({ brand_text: e.target.value })} />
          </Field>
          <Field label="Current supplier">
            <Input
              maxLength={120}
              value={item.supplier_text}
              onChange={(e) => set({ supplier_text: e.target.value })}
            />
          </Field>
          <Choice
            label="How often they buy"
            value={item.purchase_frequency}
            options={FREQUENCIES}
            set={(v) => set({ purchase_frequency: v })}
          />
          <Choice
            label="How they pay"
            value={item.payment_terms}
            options={TERMS}
            set={(v) => set({ payment_terms: v })}
          />
          <Choice
            label="Quality they get today"
            value={item.quality}
            options={{
              1: "1, poor",
              2: "2",
              3: "3, acceptable",
              4: "4",
              5: "5, very good",
            }}
            set={(v) => set({ quality: v })}
          />
          <Choice
            label="Would they switch supplier?"
            value={item.willingness}
            options={Object.fromEntries([1, 2, 3, 4, 5].map((n) => [n, willingness(n)]))}
            set={(v) => set({ willingness: v })}
          />
          <Field label="Commitment">
            <Select
              value={item.commitment}
              onChange={(e) => set({ commitment: e.target.value as DraftItem["commitment"] })}
            >
              {Object.entries(COMMITMENTS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </Select>
          </Field>
          {item.commitment !== "none" && (
            <Field label="What exactly?">
              <Input
                maxLength={120}
                value={item.commitment_note}
                onChange={(e) => set({ commitment_note: e.target.value })}
              />
            </Field>
          )}
        </div>
        <div className="mt-4">
          <Field label="Problems with what they buy today">
            <Textarea
              maxLength={1000}
              value={item.pain_points}
              onChange={(e) => set({ pain_points: e.target.value })}
            />
          </Field>
        </div>
      </details>
      {remove && (
        <Button variant="ghost" size="sm" className="justify-self-start text-red" onClick={remove}>
          <Trash2 /> Remove product {number}
        </Button>
      )}
    </fieldset>
  );
}

function Choice({
  label,
  value,
  options,
  set,
}: {
  label: string;
  value: string;
  options: Record<string, string>;
  set: (v: string) => void;
}) {
  return (
    <Field label={label}>
      <Select value={value} onChange={(e) => set(e.target.value)}>
        <option value="">Not asked</option>
        {Object.entries(options).map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </Select>
    </Field>
  );
}
