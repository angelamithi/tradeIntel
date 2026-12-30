# Native app (Android and iOS)

**Never compiled or run on a device.** What was checked: the storage logic runs against a real SQLite engine in the unit tests, the API side of the token flow is tested, and
the settings below are checked by a test. The build environment could not reach Google's Maven repository or Gradle.

## Build
`frontend/android` and `frontend/ios` are in the repository, with permissions, texts, icons and backup rules. Set your own `appId` in `capacitor.config.ts`, `android/app/build.gradle`,
`android/app/src/main/res/values/strings.xml` and the Xcode project before the first release: it cannot be changed after publishing.

**On GitHub:** Actions, "Native app", with the HTTPS address of the API. It gives a debug APK to try out and a release that is not signed, and compiles the iOS app for the simulator.
The workflow has never run.

**On your own computer** (Android Studio, or Xcode on a Mac, and Node 24):
```bash
cd frontend
VITE_API_ORIGIN=https://api.your-domain.example npm run build
npx cap sync
npx cap open android
```

## Settings of the projects
- Android: no backup and no transfer of app data to another telephone, no connections without TLS, and permission for the network and the location only. No location in the background.
- iOS: texts that say why camera, photos and location are asked for. When you publish, Apple asks about encryption: the app encrypts its database, answer it yourself.
- API: the app's origins are allowed by default in `TI_NATIVE_ORIGINS`.
- Signing keys belong to you. Never put them into the repository. Keep two copies: without the Android key no update is possible.

## Check on a real device before the pilot
1. Sign in with two-step sign-in, close the app fully, open it: still signed in.
2. Airplane mode: record a survey with three photos, close the app, open it, finish it. Turn the connection on: it arrives once.
3. Copy the database file off a debug build: it must not open without the passphrase.
4. Sign out: drafts are gone, and the app asks for sign-in when offline.
5. Suspend the marketer while a survey waits: it is kept and not sent.
6. Refuse the location and camera permissions: the survey still works.
7. Take a copy of all records: the app says to download it on a computer.
8. Reinstall the app and restore the telephone from a backup: no drafts and no session come back.
