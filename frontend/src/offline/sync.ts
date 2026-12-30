/**
 * Sends waiting surveys. The server recognises repeats by ID and revision, so stopping at any point and starting
 * again is safe. A draft leaves the device only after the survey and all its photos were confirmed.
 */
import { isNative } from "@/native/platform";
import { type Schemas, api, call } from "@/services/api";
import { ApiError, errorMessage } from "@/services/errors";
import { toSubmission } from "./draft";
import type { DraftPhoto, DraftStore, Owner } from "./types";

export interface Transport {
  submit(body: Schemas["SurveySubmit"]): Promise<unknown>;
  putPhoto(surveyId: string, photo: DraftPhoto): Promise<unknown>;
}

export const transport: Transport = {
  submit: (body) => call(api.POST("/api/v1/surveys/submit", { body })),
  putPhoto: (survey_id, photo) =>
    call(
      api.PUT("/api/v1/surveys/{survey_id}/photos/{photo_id}", {
        params: { path: { survey_id, photo_id: photo.id } },
        body: photo.bytes as unknown as string,
        bodySerializer: (b) => b as unknown as BodyInit,
        headers: { "Content-Type": "application/octet-stream" },
      }),
    ),
};

export interface SyncResult {
  sent: number;
  failed: number;
  waiting: number;
  /** Why sending stopped early: no connection, a busy server, or no permission any more. */
  stopped: "offline" | "busy" | "denied" | null;
}

function classify(error: unknown): "offline" | "busy" | "denied" | "refused" {
  if (!(error instanceof ApiError)) return "offline";
  if (error.status >= 500 || error.status === 429) return "busy";
  // Signed out, suspended or without the right to record. Keep the drafts: access may be restored.
  if (error.status === 401 || error.status === 403) return "denied";
  return "refused";
}

export async function syncDrafts(store: DraftStore, owner: Owner, via: Transport = transport): Promise<SyncResult> {
  const run = () => syncLocked(store, owner, via);
  // One tab at a time. A second one would only repeat requests, which the server tolerates.
  return globalThis.navigator?.locks ? navigator.locks.request("ti-sync", run) : run();
}

async function syncLocked(store: DraftStore, owner: Owner, via: Transport): Promise<SyncResult> {
  const result: SyncResult = { sent: 0, failed: 0, waiting: 0, stopped: null };
  for (const listed of await store.listDrafts(owner)) {
    if (listed.status !== "ready") continue;
    if (result.stopped) {
      result.waiting += 1;
      continue;
    }
    // Read again: another tab may have sent or changed it while we waited for the lock.
    const draft = await store.getDraft(owner, listed.id);
    if (draft?.status !== "ready") continue;
    draft.attempts += 1;
    try {
      if (!draft.surveySent) {
        await via.submit(toSubmission(draft, isNative ? "native" : "web"));
        draft.surveySent = true;
        await store.saveDraft(draft);
      }
      for (const photo of await store.listPhotos(owner, draft.id)) {
        await via.putPhoto(draft.id, photo);
        await store.removePhoto(owner, photo.id);
      }
      await store.removeDraft(owner, draft.id);
      result.sent += 1;
    } catch (error) {
      const kind = classify(error);
      draft.error = errorMessage(error);
      if (kind === "refused") {
        draft.status = "failed";
        result.failed += 1;
      } else {
        result.stopped = kind;
        result.waiting += 1;
      }
      await store.saveDraft(draft);
    }
  }
  return result;
}
