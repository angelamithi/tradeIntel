import type { CapacitorConfig } from "@capacitor/cli";

// Choose your own appId before the first release: it cannot be changed after publishing.
const config: CapacitorConfig = {
  appId: "example.tradeintel.app",
  appName: "TradeIntel",
  webDir: "dist",
  server: { androidScheme: "https" },
  // Nothing of the app shows up in logs of the device, also not in a debug build.
  loggingBehavior: "none",
  plugins: { CapacitorSQLite: { iosIsEncryption: true, androidIsEncryption: true } },
};

export default config;
