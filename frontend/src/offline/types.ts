import type { Schemas } from "@/services/api";

export type FieldData = Schemas["FieldData"];

/** Whose drafts these are. Every stored record carries both IDs, and reads are always limited to one owner. */
export interface Owner {
  userId: string;
  tenantId: string;
}

/** Just enough to record a survey without a connection. Holds no rights: the server checks those when sending. */
export interface OfflineProfile extends Owner {
  userName: string;
  tenantName: string;
  baseCurrency: string;
  savedAt: number;
}

export interface DraftItem {
  key: string;
  category_id: string;
  /** A catalogue variant, or empty when the product is described in words. */
  variant_id: string;
  product_text: string;
  base_unit_code: string;
  brand_text: string;
  supplier_text: string;
  price_level: "retail" | "wholesale";
  tax_basis: "included" | "excluded" | "unknown";
  unit_code: string;
  units_per_pack: string;
  currency: string;
  buying_price: string;
  selling_price: string;
  target_price: string;
  monthly_demand: string;
  purchase_frequency: string;
  payment_terms: string;
  quality: string;
  willingness: string;
  pain_points: string;
  commitment: "none" | "verbal" | "written" | "deposit";
  commitment_note: string;
}

export interface NewBusiness {
  id: string;
  name: string;
  business_type: string;
  town: string;
  area: string;
  landmark: string;
  contact_name: string;
  contact_role: string;
  contact_phone: string;
  notice_given: boolean;
  location: { latitude: string; longitude: string } | null;
}

export interface DraftData {
  mode: "existing" | "new";
  customer_id: string;
  customer_label: string;
  business: NewBusiness;
  visited_at: string;
  notes: string;
  items: DraftItem[];
  follow_up_on: string;
  follow_up_note: string;
}

/**
 * draft: still being edited. ready: waiting to be sent. failed: the server refused it, and a person has to look.
 * There is no "sent": a survey leaves the device once the server has confirmed it and all its photos.
 */
export type DraftStatus = "draft" | "ready" | "failed";

export interface Draft extends Owner {
  id: string;
  revision: number;
  status: DraftStatus;
  error: string;
  /** Set once the server has the survey but some photos are still to be sent. */
  surveySent: boolean;
  attempts: number;
  createdAt: number;
  updatedAt: number;
  data: DraftData;
}

export interface DraftPhoto {
  id: string;
  draftId: string;
  bytes: Uint8Array<ArrayBuffer>;
}

/** Kept small, so that the browser and the native implementation can be checked with the same tests. */
export interface DraftStore {
  saveDraft(draft: Draft): Promise<void>;
  getDraft(owner: Owner, id: string): Promise<Draft | undefined>;
  listDrafts(owner: Owner): Promise<Draft[]>;
  removeDraft(owner: Owner, id: string): Promise<void>;
  addPhoto(owner: Owner, photo: DraftPhoto): Promise<void>;
  listPhotos(owner: Owner, draftId: string): Promise<DraftPhoto[]>;
  removePhoto(owner: Owner, id: string): Promise<void>;
  setMeta(key: string, value: unknown): Promise<void>;
  getMeta<T>(key: string): Promise<T | undefined>;
  /** Everything of one person and organisation. */
  clearOwner(owner: Owner): Promise<void>;
  /** Everything on this device, including the encryption key. */
  clearAll(): Promise<void>;
  /** Drafts and photos of anyone that were not touched since `before`. */
  purge(before: number): Promise<number>;
}
