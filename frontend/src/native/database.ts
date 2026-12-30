/** Opens the encrypted database on a device. Not yet run on one: see docs/runbooks/native-app.md. */
import { CapacitorSQLite, SQLiteConnection } from "@capacitor-community/sqlite";
import { NativeDraftStore } from "@/offline/nativeStore";

const NAME = "field";

export async function openNativeStore(): Promise<NativeDraftStore> {
  const sqlite = new SQLiteConnection(CapacitorSQLite);
  if (!(await sqlite.isSecretStored()).result) {
    const random = crypto.getRandomValues(new Uint8Array(32));
    await sqlite.setEncryptionSecret(Array.from(random, (b) => b.toString(16).padStart(2, "0")).join(""));
  }
  const db = await sqlite.createConnection(NAME, true, "secret", 1, false);
  await db.open();
  return new NativeDraftStore(db).init();
}
