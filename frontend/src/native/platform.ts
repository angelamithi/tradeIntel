import { Capacitor } from "@capacitor/core";

export const isNative = Capacitor.isNativePlatform();

/** The browser uses its own origin. The app has none, so the address is fixed when it is built. */
export const apiOrigin = isNative ? String(import.meta.env.VITE_API_ORIGIN ?? "") : globalThis.location?.origin ?? "";
if (isNative && !apiOrigin.startsWith("https://")) throw new Error("Build the app with VITE_API_ORIGIN=https://...");
