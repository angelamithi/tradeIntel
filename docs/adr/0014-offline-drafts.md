# ADR-0014: Offline drafts in the browser and in the app

- Status: Accepted by the owner on 2026-12-28
- Date: 2026-12-28

## Context
Marketers work without a connection. The owner wants this in the browser and in the native app. A browser cannot protect stored data as well as a phone's Keychain or Keystore.

## Decision
One `DraftStore` interface with two implementations. Browser: IndexedDB, records encrypted with AES-GCM under a key that scripts cannot export. Native: SQLite with SQLCipher, its passphrase in the Keychain or Keystore. Only drafts, their photos, a short profile and a list of products and customer names are stored; never contacts, locations or tokens in the browser. Every record is bound to person and tenant. Drafts leave the device after the server confirmed survey and photos, are deleted after 14 days without a change, and on sign-out after a warning. Offline access ends 7 days after the last connection. The server treats a submission as identified by its ID and revision, and checks membership, permission and customer again.

## Consequences
Sending can stop and repeat at any point without duplicates. **Residual risk in the browser:** the key is in the same browser profile, so someone who can use an unlocked browser can read unsent drafts. Shared computers should not be used for field work. Nothing financial can be finished offline.

## Alternatives considered
Native only: stronger protection, but excludes marketers without the app, and the owner decided against it.
