// @vitest-environment node
import "fake-indexeddb/auto";
import { DatabaseSync } from "node:sqlite";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/native/platform", () => ({ isNative: false, apiOrigin: "http://localhost:5173" }));

import { draftFromSurvey, findProblems, newDraft, needsPackSize, toSubmission } from "@/offline/draft";
import { NativeDraftStore, type SqlConnection } from "@/offline/nativeStore";
import { type Transport, syncDrafts } from "@/offline/sync";
import type { Draft, DraftStore, FieldData, Owner } from "@/offline/types";
import { WebDraftStore } from "@/offline/webStore";
import type { Schemas } from "@/services/api";
import { ApiError } from "@/services/errors";

const ann: Owner = { userId: "ann", tenantId: "t-a" };
const annElsewhere: Owner = { userId: "ann", tenantId: "t-b" };
const bob: Owner = { userId: "bob", tenantId: "t-a" };
const bytes = (...n: number[]) => Uint8Array.from(n);

/** The plugin's interface on top of a real SQLite engine. */
function sqlite(): SqlConnection {
  const db = new DatabaseSync(":memory:");
  type Value = string | number | null;
  return {
    execute: async (sql) => db.exec(sql),
    run: async (sql, values = []) => ({ changes: { changes: Number(db.prepare(sql).run(...(values as Value[])).changes) } }),
    query: async (sql, values = []) => ({ values: db.prepare(sql).all(...(values as Value[])) as Record<string, unknown>[] }),
  };
}

function ready(owner: Owner, change: Partial<Draft> = {}): Draft {
  const d = newDraft(owner, "KES");
  d.data.customer_id = "c-1";
  d.data.customer_label = "Mama Njeri Shop";
  Object.assign(d.data.items[0]!, { category_id: "cat", variant_id: "v", buying_price: "50" });
  return { ...d, status: "ready", ...change };
}

const stores: [string, () => Promise<DraftStore>][] = [
  [
    "browser (IndexedDB)",
    async () => {
      const store = await WebDraftStore.open();
      await store.clearAll();
      return WebDraftStore.open();
    },
  ],
  ["native (SQLite)", async () => new NativeDraftStore(sqlite()).init()],
];

describe.each(stores)("%s", (_, open) => {
  let store: DraftStore;
  beforeEach(async () => {
    store = await open();
  });

  it("keeps drafts and photos, and overwrites a draft in place", async () => {
    const d = ready(ann);
    await store.saveDraft(d);
    await store.addPhoto(ann, { id: "p1", draftId: d.id, bytes: bytes(0, 255, 7) });
    await store.saveDraft({ ...d, attempts: 3 });
    expect(await store.listDrafts(ann)).toEqual([{ ...d, attempts: 3 }]);
    expect(await store.listPhotos(ann, d.id)).toEqual([{ id: "p1", draftId: d.id, bytes: bytes(0, 255, 7) }]);
  });

  it("never shows or removes the drafts of another person or organisation", async () => {
    const d = ready(ann);
    await store.saveDraft(d);
    await store.addPhoto(ann, { id: "p1", draftId: d.id, bytes: bytes(1) });
    for (const other of [bob, annElsewhere]) {
      expect(await store.listDrafts(other)).toEqual([]);
      expect(await store.getDraft(other, d.id)).toBeUndefined();
      expect(await store.listPhotos(other, d.id)).toEqual([]);
      await store.removeDraft(other, d.id);
      await store.removePhoto(other, "p1");
      await store.clearOwner(other);
    }
    expect(await store.listPhotos(ann, d.id)).toHaveLength(1);
    await store.clearOwner(ann);
    expect(await store.listDrafts(ann)).toEqual([]);
  });

  it("removes photos together with their draft", async () => {
    const d = ready(ann);
    await store.saveDraft(d);
    await store.addPhoto(ann, { id: "p1", draftId: d.id, bytes: bytes(1) });
    await store.removeDraft(ann, d.id);
    expect(await store.listPhotos(ann, d.id)).toEqual([]);
  });

  it("deletes what nobody has touched for a long time", async () => {
    await store.saveDraft(ready(ann, { updatedAt: 1000 }));
    const recent = ready(bob);
    await store.saveDraft(recent);
    expect(await store.purge(2000)).toBe(1);
    expect(await store.listDrafts(ann)).toEqual([]);
    expect(await store.listDrafts(bob)).toEqual([recent]);
  });

  it("keeps and clears settings", async () => {
    await store.setMeta("profile", { userId: "ann" });
    expect(await store.getMeta("profile")).toEqual({ userId: "ann" });
    expect(await store.getMeta("nothing")).toBeUndefined();
  });
});

describe("browser encryption", () => {
  it("stores no readable content and an unexportable key", async () => {
    await (await WebDraftStore.open()).clearAll();
    const store = await WebDraftStore.open();
    await store.saveDraft(ready(ann));
    const raw = await new Promise<Record<string, unknown[]>>((done) => {
      const open = indexedDB.open("tradeintel-field");
      open.onsuccess = () => {
        const tx = open.result.transaction(["drafts", "keys"]);
        const drafts = tx.objectStore("drafts").getAll();
        const keys = tx.objectStore("keys").getAll();
        tx.oncomplete = () => done({ drafts: drafts.result, keys: keys.result });
      };
    });
    const record = raw.drafts![0] as { box: ArrayBuffer };
    expect(Buffer.from(record.box).toString("latin1")).not.toContain("Njeri");
    expect(JSON.stringify(raw.drafts)).not.toContain("Njeri");
    const key = raw.keys![0] as CryptoKey;
    expect(key.extractable).toBe(false);
    await expect(crypto.subtle.exportKey("raw", key)).rejects.toThrow();
  });

  it("uses one key when two tabs start together", async () => {
    await (await WebDraftStore.open()).clearAll();
    const [one, two] = await Promise.all([WebDraftStore.open(), WebDraftStore.open()]);
    const d = ready(ann);
    await one.saveDraft(d);
    expect(await two.getDraft(ann, d.id)).toEqual(d);
  });

  it("cannot read anything after sign-out", async () => {
    const store = await WebDraftStore.open();
    await store.saveDraft(ready(ann));
    await store.clearAll();
    expect(await (await WebDraftStore.open()).listDrafts(ann)).toEqual([]);
  });
});

describe("sending", () => {
  let store: DraftStore;
  let log: string[];
  let via: Transport;
  beforeEach(async () => {
    store = await new NativeDraftStore(sqlite()).init();
    log = [];
    via = {
      submit: async (b) => void log.push(`survey ${b.id}`),
      putPhoto: async (s, p) => void log.push(`photo ${s} ${p.id}`),
    };
  });
  const refuse = (status: number, code = "x") => async () => {
    throw new ApiError(status, code, `Refused: ${code}`);
  };
  const lost = async () => {
    throw new TypeError("Failed to fetch");
  };

  it("sends the survey, then its photos, then forgets it", async () => {
    const d = ready(ann, { id: "s1" });
    await store.saveDraft(d);
    await store.saveDraft(ready(ann, { id: "s2", status: "draft" }));
    await store.addPhoto(ann, { id: "p1", draftId: "s1", bytes: bytes(1) });
    expect(await syncDrafts(store, ann, via)).toEqual({ sent: 1, failed: 0, waiting: 0, stopped: null });
    expect(log).toEqual(["survey s1", "photo s1 p1"]);
    expect((await store.listDrafts(ann)).map((x) => x.id)).toEqual(["s2"]);
  });

  it("continues with the missing photo after a lost connection", async () => {
    await store.saveDraft(ready(ann, { id: "s1" }));
    await store.addPhoto(ann, { id: "p1", draftId: "s1", bytes: bytes(1) });
    await store.addPhoto(ann, { id: "p2", draftId: "s1", bytes: bytes(2) });
    const good = via.putPhoto;
    via.putPhoto = async (s, p) => (p.id === "p2" ? lost() : good(s, p));
    expect(await syncDrafts(store, ann, via)).toMatchObject({ sent: 0, waiting: 1, stopped: "offline" });
    via.putPhoto = good;
    expect(await syncDrafts(store, ann, via)).toMatchObject({ sent: 1, stopped: null });
    expect(log).toEqual(["survey s1", "photo s1 p1", "photo s1 p2"]);
  });

  it.each([
    ["offline", lost],
    ["busy", refuse(503)],
    ["busy", refuse(429)],
    ["denied", refuse(401)],
    ["denied", refuse(403, "not_a_member")],
  ] as const)("keeps everything and stops when %s", async (stopped, submit) => {
    await store.saveDraft(ready(ann, { id: "s1", createdAt: 1 }));
    await store.saveDraft(ready(ann, { id: "s2", createdAt: 2 }));
    via.submit = vi.fn(submit);
    expect(await syncDrafts(store, ann, via)).toEqual({ sent: 0, failed: 0, waiting: 2, stopped });
    expect(via.submit).toHaveBeenCalledOnce();
    expect((await store.listDrafts(ann)).map((d) => d.status)).toEqual(["ready", "ready"]);
  });

  it("sets a refused survey aside and goes on with the next", async () => {
    await store.saveDraft(ready(ann, { id: "s1", createdAt: 1 }));
    await store.saveDraft(ready(ann, { id: "s2", createdAt: 2 }));
    const good = via.submit;
    via.submit = async (b) => (b.id === "s1" ? refuse(409, "revision_conflict")() : good(b));
    expect(await syncDrafts(store, ann, via)).toEqual({ sent: 1, failed: 1, waiting: 0, stopped: null });
    const [left] = await store.listDrafts(ann);
    expect(left).toMatchObject({ id: "s1", status: "failed", error: "Refused: revision_conflict" });
  });

  it("never sends drafts of someone else", async () => {
    await store.saveDraft(ready(bob));
    await store.saveDraft(ready(annElsewhere));
    expect(await syncDrafts(store, ann, via)).toEqual({ sent: 0, failed: 0, waiting: 0, stopped: null });
    expect(log).toEqual([]);
  });
});

describe("drafts", () => {
  const field = {
    variants: [{ id: "v", category_id: "cat", label: "Cloth", base_unit_code: "piece", units: ["piece", "carton"] }],
  } as unknown as FieldData;

  it("binds the submission to its owner and leaves out empty values", () => {
    const body = toSubmission(ready(ann), "web");
    expect(body).toMatchObject({ user_id: "ann", tenant_id: "t-a", revision: 1, customer_id: "c-1", new_customer: null });
    expect(body.observations[0]).toMatchObject({ variant_id: "v", product_text: null, buying_price: "50", target_price: null });
  });

  it("reports what is missing", () => {
    const d = newDraft(ann, "KES").data;
    const key = d.items[0]!.key;
    expect(Object.keys(findProblems(d, field)).sort()).toEqual(
      ["customer", `${key}.buying_price`, `${key}.category_id`, `${key}.product`].sort(),
    );
    d.mode = "new";
    d.business.contact_phone = "0712345678";
    expect(findProblems(d, field)).toMatchObject({ name: expect.anything(), town: expect.anything(), notice: expect.anything() });
    expect(findProblems(ready(ann).data, field)).toEqual({});
  });

  it("asks for a pack size only when the catalogue does not know it", () => {
    const item = ready(ann).data.items[0]!;
    expect(needsPackSize({ ...item, unit_code: "carton" }, field)).toBe(false);
    expect(needsPackSize({ ...item, unit_code: "bale" }, field)).toBe(true);
    expect(needsPackSize({ ...item, variant_id: "", unit_code: "carton" }, field)).toBe(true);
  });

  it("turns a rejected survey into the next revision without changing figures", () => {
    const survey = {
      id: "s1", revision: 1, customer_id: "c-1", customer_name: "Shop", town: "Nyeri", visited_at: "2026-12-01T08:00:00Z", notes: "",
      observations: [{
        category_id: "cat", variant_id: "v", product: "Cloth", unit_code: "carton", units_per_pack: "200.000000", base_unit_code: "piece",
        buying_price: "8000.0000", selling_price: null, target_price: "100.5000", currency: "KES", tax_basis: "included",
        price_level: "retail", quality: null, willingness: 4, pain_points: "", commitment: "none",
      }],
    } as unknown as Schemas["SurveyDetail"];
    const body = toSubmission(draftFromSurvey(ann, survey), "web");
    expect(body).toMatchObject({ id: "s1", revision: 2 });
    expect(body.observations[0]).toMatchObject({ units_per_pack: "200", buying_price: "8000", target_price: "100.5", willingness: 4 });
  });
});
