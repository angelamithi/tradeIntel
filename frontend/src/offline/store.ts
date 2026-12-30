import { isNative } from "@/native/platform";
import type { Draft, DraftStore, OfflineProfile, Owner } from "./types";

const DAY = 86_400_000;
/** Unsent drafts are deleted after this time without a change. */
export const DRAFT_DAYS = 14;
/** After this time without a connection, the person has to sign in again before recording more. */
export const OFFLINE_DAYS = 7;

let opened: Promise<DraftStore> | undefined;

export function getStore(): Promise<DraftStore> {
  opened ??= open().catch((error: unknown) => {
    opened = undefined;
    throw error;
  });
  return opened;
}

async function open(): Promise<DraftStore> {
  const store: DraftStore = isNative
    ? await (await import("@/native/database")).openNativeStore()
    : await (await import("./webStore")).WebDraftStore.open();
  await store.purge(Date.now() - DRAFT_DAYS * DAY);
  return store;
}

export async function saveProfile(profile: Omit<OfflineProfile, "savedAt">): Promise<void> {
  await (await getStore()).setMeta("profile", { ...profile, savedAt: Date.now() } satisfies OfflineProfile);
  // Asks the browser not to evict drafts when space runs low. It may refuse.
  await navigator.storage?.persist?.().catch(() => false);
}

export async function loadProfile(): Promise<OfflineProfile | null> {
  const p = await (await getStore()).getMeta<OfflineProfile | null>("profile");
  return p && Date.now() - p.savedAt < OFFLINE_DAYS * DAY ? p : null;
}

export async function unsentDrafts(owner: Owner): Promise<Draft[]> {
  return (await getStore()).listDrafts(owner);
}

/** On sign-out: nothing of anyone stays on this device. */
export async function wipeDevice(): Promise<void> {
  await (await getStore()).clearAll();
  opened = undefined;
}
