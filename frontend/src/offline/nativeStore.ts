/**
 * Native storage: an encrypted SQLite database (SQLCipher, through @capacitor-community/sqlite). The passphrase is
 * random, created on the device and kept by the plugin in the Keychain or Keystore.
 *
 * The SQL is tested against a real SQLite engine. The plugin and its encryption have NOT been run on a device yet.
 */
import type { Draft, DraftPhoto, DraftStore, Owner } from "./types";

/** The part of the plugin's connection that is used here. */
export interface SqlConnection {
  execute(statements: string): Promise<unknown>;
  run(statement: string, values?: unknown[]): Promise<{ changes?: { changes?: number } }>;
  query(statement: string, values?: unknown[]): Promise<{ values?: Record<string, unknown>[] }>;
}

const TABLES = `
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS photos (
  id TEXT PRIMARY KEY, draft_id TEXT NOT NULL, user_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
  created_at INTEGER NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS photos_draft ON photos (draft_id);
`;

function toBase64(bytes: Uint8Array): string {
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}
const fromBase64 = (text: string) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

export class NativeDraftStore implements DraftStore {
  constructor(private readonly db: SqlConnection) {}

  async init(): Promise<this> {
    await this.db.execute(TABLES);
    return this;
  }

  private async rows(sql: string, values: unknown[]): Promise<Record<string, unknown>[]> {
    return (await this.db.query(sql, values)).values ?? [];
  }

  async saveDraft(d: Draft) {
    await this.db.run(
      `INSERT INTO drafts (id, user_id, tenant_id, created_at, updated_at, body) VALUES (?, ?, ?, ?, ?, ?)
       ON CONFLICT (id) DO UPDATE SET updated_at = excluded.updated_at, body = excluded.body
       WHERE user_id = excluded.user_id AND tenant_id = excluded.tenant_id`,
      [d.id, d.userId, d.tenantId, d.createdAt, d.updatedAt, JSON.stringify(d)],
    );
  }

  async getDraft(o: Owner, id: string) {
    const [row] = await this.rows("SELECT body FROM drafts WHERE id = ? AND user_id = ? AND tenant_id = ?", [
      id,
      o.userId,
      o.tenantId,
    ]);
    return row && (JSON.parse(String(row.body)) as Draft);
  }

  async listDrafts(o: Owner) {
    const rows = await this.rows(
      "SELECT body FROM drafts WHERE user_id = ? AND tenant_id = ? ORDER BY created_at, id",
      [o.userId, o.tenantId],
    );
    return rows.map((r) => JSON.parse(String(r.body)) as Draft);
  }

  async removeDraft(o: Owner, id: string) {
    const values = [id, o.userId, o.tenantId];
    await this.db.run("DELETE FROM photos WHERE draft_id = ? AND user_id = ? AND tenant_id = ?", values);
    await this.db.run("DELETE FROM drafts WHERE id = ? AND user_id = ? AND tenant_id = ?", values);
  }

  async addPhoto(o: Owner, p: DraftPhoto) {
    await this.db.run(
      "INSERT OR REPLACE INTO photos (id, draft_id, user_id, tenant_id, created_at, body) VALUES (?, ?, ?, ?, ?, ?)",
      [p.id, p.draftId, o.userId, o.tenantId, Date.now(), toBase64(p.bytes)],
    );
  }

  async listPhotos(o: Owner, draftId: string) {
    const rows = await this.rows(
      "SELECT id, body FROM photos WHERE draft_id = ? AND user_id = ? AND tenant_id = ? ORDER BY created_at, rowid",
      [draftId, o.userId, o.tenantId],
    );
    return rows.map((r) => ({ id: String(r.id), draftId, bytes: fromBase64(String(r.body)) }));
  }

  async removePhoto(o: Owner, id: string) {
    await this.db.run("DELETE FROM photos WHERE id = ? AND user_id = ? AND tenant_id = ?", [id, o.userId, o.tenantId]);
  }

  async setMeta(key: string, value: unknown) {
    await this.db.run("INSERT OR REPLACE INTO meta (key, body) VALUES (?, ?)", [key, JSON.stringify(value)]);
  }

  async getMeta<T>(key: string) {
    const [row] = await this.rows("SELECT body FROM meta WHERE key = ?", [key]);
    return row && (JSON.parse(String(row.body)) as T);
  }

  async clearOwner(o: Owner) {
    for (const table of ["photos", "drafts"]) {
      await this.db.run(`DELETE FROM ${table} WHERE user_id = ? AND tenant_id = ?`, [o.userId, o.tenantId]);
    }
  }

  async clearAll() {
    await this.db.execute("DELETE FROM photos; DELETE FROM drafts; DELETE FROM meta; VACUUM;");
  }

  async purge(before: number) {
    const old = await this.rows("SELECT id FROM drafts WHERE updated_at < ?", [before]);
    for (const { id } of old) {
      await this.db.run("DELETE FROM photos WHERE draft_id = ?", [id]);
      await this.db.run("DELETE FROM drafts WHERE id = ?", [id]);
    }
    return old.length;
  }
}
