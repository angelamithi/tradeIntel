import type { Schemas } from "@/services/api";
import type { Draft, DraftData, DraftItem, FieldData, Owner } from "./types";

export const newItem = (currency: string): DraftItem => ({
  key: crypto.randomUUID(),
  category_id: "",
  variant_id: "",
  product_text: "",
  base_unit_code: "piece",
  brand_text: "",
  supplier_text: "",
  price_level: "retail",
  tax_basis: "included",
  unit_code: "piece",
  units_per_pack: "",
  currency,
  buying_price: "",
  selling_price: "",
  target_price: "",
  monthly_demand: "",
  purchase_frequency: "",
  payment_terms: "",
  quality: "",
  willingness: "",
  pain_points: "",
  commitment: "none",
  commitment_note: "",
});

export function newDraft(owner: Owner, currency: string, now = Date.now()): Draft {
  return {
    ...{ userId: owner.userId, tenantId: owner.tenantId },
    id: crypto.randomUUID(),
    revision: 1,
    status: "draft",
    error: "",
    surveySent: false,
    attempts: 0,
    createdAt: now,
    updatedAt: now,
    data: {
      mode: "existing",
      customer_id: "",
      customer_label: "",
      business: {
        id: crypto.randomUUID(),
        name: "",
        business_type: "retailer",
        town: "",
        area: "",
        landmark: "",
        contact_name: "",
        contact_role: "",
        contact_phone: "",
        notice_given: false,
        location: null,
      },
      visited_at: new Date(now).toISOString(),
      notes: "",
      items: [newItem(currency)],
      follow_up_on: "",
      follow_up_note: "",
    },
  };
}

/** Start correcting a rejected survey. Photos that were already sent stay on the server. */
export function draftFromSurvey(owner: Owner, s: Schemas["SurveyDetail"]): Draft {
  const trim = (v: string | null | undefined) => (v == null ? "" : v.includes(".") ? v.replace(/\.?0+$/, "") : v);
  const base = newDraft(owner, "KES");
  return {
    ...base,
    id: s.id,
    revision: s.revision + 1,
    data: {
      ...base.data,
      customer_id: s.customer_id,
      customer_label: `${s.customer_name}, ${s.town}`,
      visited_at: s.visited_at,
      notes: s.notes,
      items: s.observations.map((o) => ({
        key: crypto.randomUUID(),
        category_id: o.category_id,
        variant_id: o.variant_id ?? "",
        product_text: o.variant_id ? "" : o.product,
        base_unit_code: o.base_unit_code,
        brand_text: o.brand_text ?? "",
        supplier_text: o.supplier_text ?? "",
        price_level: o.price_level as DraftItem["price_level"],
        tax_basis: o.tax_basis as DraftItem["tax_basis"],
        unit_code: o.unit_code,
        units_per_pack: o.unit_code === o.base_unit_code ? "" : trim(o.units_per_pack),
        currency: o.currency,
        buying_price: trim(o.buying_price),
        selling_price: trim(o.selling_price),
        target_price: trim(o.target_price),
        monthly_demand: trim(o.monthly_demand),
        purchase_frequency: o.purchase_frequency ?? "",
        payment_terms: o.payment_terms ?? "",
        quality: o.quality === null ? "" : String(o.quality),
        willingness: o.willingness === null ? "" : String(o.willingness),
        pain_points: o.pain_points,
        commitment: o.commitment as DraftItem["commitment"],
        commitment_note: o.commitment_note ?? "",
      })),
    },
  };
}

export const draftTitle = (d: DraftData) =>
  (d.mode === "new" ? d.business.name : d.customer_label) || "Business not chosen";

/** The pack size has to be asked for when neither the catalogue nor the unit itself tells it. */
export function needsPackSize(item: DraftItem, field: FieldData | undefined): boolean {
  const variant = field?.variants.find((v) => v.id === item.variant_id);
  if (item.variant_id && variant) return !variant.units.includes(item.unit_code);
  return item.unit_code !== item.base_unit_code;
}

export type Problems = Record<string, string>;

/** Check a draft before it is queued. The server checks again; this is so that people learn it in the shop. */
export function findProblems(d: DraftData, field: FieldData | undefined): Problems {
  const p: Problems = {};
  if (d.mode === "existing") {
    if (!d.customer_id) p.customer = "Choose the business you visited";
  } else {
    const b = d.business;
    if (b.name.trim().length < 2) p.name = "Enter the name of the business";
    if (b.town.trim().length < 2) p.town = "Enter the town";
    if (b.contact_role && !b.contact_name && !b.contact_phone) p.contact = "Add a name or a phone number, or clear the role";
    if ((b.contact_name || b.contact_phone) && !b.notice_given) {
      p.notice = "Tell the person who keeps their details and why, then tick this";
    }
  }
  if (d.items.length === 0) p.items = "Add at least one product";
  for (const i of d.items) {
    const at = (name: string) => `${i.key}.${name}`;
    if (!i.category_id) p[at("category_id")] = "Choose a category";
    if (!i.variant_id && i.product_text.trim().length < 2) p[at("product")] = "Choose a product or describe it";
    if (!i.buying_price && !i.selling_price && !i.target_price) p[at("buying_price")] = "Enter at least one price";
    for (const name of ["buying_price", "selling_price", "target_price"] as const) {
      if (i[name] && !/^\d{1,14}(\.\d{1,4})?$/.test(i[name])) p[at(name)] = "Use digits, such as 1250.50";
    }
    if (i.monthly_demand && !/^\d{1,12}(\.\d{1,6})?$/.test(i.monthly_demand)) p[at("monthly_demand")] = "Use digits";
    const size = i.units_per_pack;
    if (needsPackSize(i, field) && !size) p[at("units_per_pack")] = "How much does one hold?";
    else if (size && !(/^\d{1,12}(\.\d{1,6})?$/.test(size) && Number(size) > 0)) p[at("units_per_pack")] = "Use digits";
  }
  return p;
}

const orNull = (v: string) => v.trim() || null;

export function toSubmission(d: Draft, source: "web" | "native"): Schemas["SurveySubmit"] {
  const { data } = d;
  const b = data.business;
  const hasContact = b.contact_name.trim() || b.contact_phone.trim();
  return {
    id: d.id,
    tenant_id: d.tenantId,
    user_id: d.userId,
    schema_version: 1,
    revision: d.revision,
    source,
    customer_id: data.mode === "existing" ? data.customer_id : null,
    new_customer:
      data.mode === "new"
        ? {
            id: b.id,
            name: b.name.trim(),
            business_type: b.business_type as Schemas["NewCustomer"]["business_type"],
            town: b.town.trim(),
            area: b.area.trim(),
            landmark: b.landmark.trim(),
            location: b.location && { ...b.location, agreed: true },
            contacts: hasContact
              ? [
                  {
                    name: orNull(b.contact_name),
                    job_role: orNull(b.contact_role),
                    phone: orNull(b.contact_phone),
                    notice_given: b.notice_given,
                  },
                ]
              : [],
          }
        : null,
    visited_at: data.visited_at,
    notes: data.notes.trim(),
    observations: data.items.map((i) => ({
      category_id: i.category_id,
      variant_id: i.variant_id || null,
      product_text: i.variant_id ? null : i.product_text.trim(),
      base_unit_code: i.variant_id ? null : i.base_unit_code,
      brand_text: orNull(i.brand_text),
      supplier_text: orNull(i.supplier_text),
      currency: i.currency,
      tax_basis: i.tax_basis,
      price_level: i.price_level,
      unit_code: i.unit_code,
      units_per_pack: orNull(i.units_per_pack),
      buying_price: orNull(i.buying_price),
      selling_price: orNull(i.selling_price),
      target_price: orNull(i.target_price),
      monthly_demand: orNull(i.monthly_demand),
      purchase_frequency: orNull(i.purchase_frequency) as Schemas["ObservationIn"]["purchase_frequency"],
      payment_terms: orNull(i.payment_terms) as Schemas["ObservationIn"]["payment_terms"],
      quality: i.quality ? Number(i.quality) : null,
      willingness: i.willingness ? Number(i.willingness) : null,
      pain_points: i.pain_points.trim(),
      commitment: i.commitment,
      commitment_note: orNull(i.commitment_note),
    })),
    follow_up: data.follow_up_on ? { due_on: data.follow_up_on, note: data.follow_up_note.trim() } : null,
  };
}
