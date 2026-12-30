/**
 * Browser storage: IndexedDB, with every record encrypted by AES-GCM.
 *
 * The key is generated on the device and cannot be exported by scripts, but it is stored in the same browser. So
 * this protects against someone who copies or searches the profile's files, not against somebody who can use the
 * unlocked browser, nor against malicious script in this page. That is why drafts hold as little as possible, are
 * removed after sending and expire (ADR-0014).
 */
import { type DBSchema, type IDBPDatabase, openDB } from "idb";
import type { Draft, DraftPhoto, DraftStore, Owner } from "./types";

interface Sealed {
  id: string;
  owner: string;
  draftId: string;
  updatedAt: number;
  iv: Uint8Array<ArrayBuffer>;
  box: ArrayBuffer;
}

interface Schema extends DBSchema {
  keys: { key: string; value: CryptoKey };
  meta: { key: string; value: Sealed };
  drafts: { key: string; value: Sealed; indexes: { owner: string } };
  photos: { key: string; value: Sealed; indexes: { owner: string; draftId: string } };
}

export const ownerKey = (o: Owner) => `${o.userId}/${o.tenantId}`;
const NAME = "tradeintel-field";
const encoder = new TextEncoder();
const decoder = new TextDecoder();

export class WebDraftStore implements DraftStore {
  private constructor(
    private readonly db: IDBPDatabase<Schema>,
    private readonly key: CryptoKey,
  ) {}

  static async open(): Promise<WebDraftStore> {
    const db = await openDB<Schema>(NAME, 1, {
      upgrade(d) {
        d.createObjectStore("keys");
        d.createObjectStore("meta", { keyPath: "id" });
        d.createObjectStore("drafts", { keyPath: "id" }).createIndex("owner", "owner");
        const photos = d.createObjectStore("photos", { keyPath: "id" });
        photos.createIndex("owner", "owner");
        photos.createIndex("draftId", "draftId");
      },
      blocking: (_from, _to, event) => (event.target as IDBDatabase).close(),
    });
    const fresh = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
    // Two tabs may open for the first time together. The first key to arrive wins, inside one transaction.
    const tx = db.transaction("keys", "readwrite");
    const key = (await tx.store.get("k1")) ?? fresh;
    if (key === fresh) await tx.store.put(fresh, "k1");
    await tx.done;
    return new WebDraftStore(db, key);
  }

  /** The ID and owner are authenticated with the content, so records cannot be swapped between owners. */
  private async seal(id: string, owner: string, draftId: string, updatedAt: number, plain: Uint8Array<ArrayBuffer>) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const additionalData = encoder.encode(`${id}|${owner}|${draftId}`);
    const box = await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData }, this.key, plain);
    return { id, owner, draftId, updatedAt, iv, box } satisfies Sealed;
  }

  private async open(s: Sealed): Promise<Uint8Array<ArrayBuffer>> {
    const additionalData = encoder.encode(`${s.id}|${s.owner}|${s.draftId}`);
    return new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: s.iv, additionalData }, this.key, s.box));
  }

  private async openJson<T>(s: Sealed): Promise<T> {
    return JSON.parse(decoder.decode(await this.open(s))) as T;
  }

  async saveDraft(draft: Draft) {
    const plain = encoder.encode(JSON.stringify(draft));
    await this.db.put("drafts", await this.seal(draft.id, ownerKey(draft), draft.id, draft.updatedAt, plain));
  }

  async getDraft(owner: Owner, id: string) {
    const s = await this.db.get("drafts", id);
    return s?.owner === ownerKey(owner) ? this.openJson<Draft>(s) : undefined;
  }

  async listDrafts(owner: Owner) {
    const sealed = await this.db.getAllFromIndex("drafts", "owner", ownerKey(owner));
    const drafts = await Promise.all(sealed.map((s) => this.openJson<Draft>(s)));
    return drafts.sort((a, b) => a.createdAt - b.createdAt);
  }

  async removeDraft(owner: Owner, id: string) {
    const tx = this.db.transaction(["drafts", "photos"], "readwrite");
    const s = await tx.objectStore("drafts").get(id);
    if (s?.owner === ownerKey(owner)) {
      await tx.objectStore("drafts").delete(id);
      for (const key of await tx.objectStore("photos").index("draftId").getAllKeys(id)) {
        await tx.objectStore("photos").delete(key);
      }
    }
    await tx.done;
  }

  async addPhoto(owner: Owner, photo: DraftPhoto) {
    await this.db.put("photos", await this.seal(photo.id, ownerKey(owner), photo.draftId, Date.now(), photo.bytes));
  }

  async listPhotos(owner: Owner, draftId: string) {
    const sealed = (await this.db.getAllFromIndex("photos", "draftId", draftId)).filter(
      (s) => s.owner === ownerKey(owner),
    );
    sealed.sort((a, b) => a.updatedAt - b.updatedAt);
    return Promise.all(sealed.map(async (s) => ({ id: s.id, draftId, bytes: await this.open(s) })));
  }

  async removePhoto(owner: Owner, id: string) {
    const s = await this.db.get("photos", id);
    if (s?.owner === ownerKey(owner)) await this.db.delete("photos", id);
  }

  async setMeta(key: string, value: unknown) {
    await this.db.put("meta", await this.seal(key, "", "", Date.now(), encoder.encode(JSON.stringify(value))));
  }

  async getMeta<T>(key: string) {
    const s = await this.db.get("meta", key);
    return s ? this.openJson<T>(s) : undefined;
  }

  async clearOwner(owner: Owner) {
    const tx = this.db.transaction(["drafts", "photos"], "readwrite");
    for (const name of ["drafts", "photos"] as const) {
      const store = tx.objectStore(name);
      for (const key of await store.index("owner").getAllKeys(ownerKey(owner))) await store.delete(key);
    }
    await tx.done;
  }

  async clearAll() {
    const tx = this.db.transaction(["keys", "meta", "drafts", "photos"], "readwrite");
    await Promise.all((["keys", "meta", "drafts", "photos"] as const).map((n) => tx.objectStore(n).clear()));
    await tx.done;
    this.db.close();
  }

  async purge(before: number) {
    const tx = this.db.transaction(["drafts", "photos"], "readwrite");
    let removed = 0;
    for (const s of await tx.objectStore("drafts").getAll()) {
      if (s.updatedAt >= before) continue;
      await tx.objectStore("drafts").delete(s.id);
      for (const key of await tx.objectStore("photos").index("draftId").getAllKeys(s.id)) {
        await tx.objectStore("photos").delete(key);
      }
      removed += 1;
    }
    await tx.done;
    return removed;
  }
}
