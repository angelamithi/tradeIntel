/** Tokens of the native app, in the Keychain or Keystore. The browser never uses this file. */
import { SecureStorage } from "@aparajita/capacitor-secure-storage";

export interface Tokens {
  access_token: string;
  refresh_token: string;
}

const KEY = "ti-session";
let cached: Tokens | null | undefined;

export async function readTokens(): Promise<Tokens | null> {
  if (cached === undefined) cached = (await SecureStorage.get(KEY)) as Tokens | null;
  return cached;
}

export async function writeTokens(tokens: Tokens | null): Promise<void> {
  cached = tokens;
  if (tokens) await SecureStorage.set(KEY, { ...tokens });
  else await SecureStorage.remove(KEY);
}
