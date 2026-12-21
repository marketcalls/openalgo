// Partly ported from OpenMausBot (server/drivers/grok-build/bridge.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: no credential store, the key printed once as one JSON line for OpenAlgo to seal.
// OpenAlgo's Grok Build sign-in, run by the SDK's own Node.js: node grok_build_login.cjs <SDK bridge folder>
// Prints {"link": url}, then {"signedIn": {apiKey, email, apiKeyExpiresAtMs}} or {"failed": kind}, one JSON line each.
"use strict";

const { createRequire } = require("node:module");
const path = require("node:path");

// The SDK reads these for its sites and its key; none may steer OpenAlgo's sign-in.
for (const name of ["GROK_BUILD_API_KEY", "CURSOR_API_KEY", "CURSOR_AUTH_TOKEN", "CURSOR_WEBSITE_URL", "CURSOR_BACKEND_URL"]) {
  delete process.env[name];
}

function say(message) {
  process.stdout.write(`${JSON.stringify(message)}\n`);
}

async function main() {
  const bridge = process.argv[2];
  if (!bridge) throw new Error("The SDK folder was not given.");
  const sdk = createRequire(path.join(bridge, "package.json"))("@cursor/sdk");
  const result = await sdk.Cursor.auth.login({
    store: null,
    openBrowser: false,
    apiKeyName: "OpenAlgo",
    onLoginUrl: (url) => say({ link: url }),
  });
  say({ signedIn: { apiKey: result.apiKey, email: result.email, apiKeyExpiresAtMs: result.apiKeyExpiresAtMs } });
}

main().then(
  () => process.exit(0),
  (error) => {
    say({ failed: error && error.name === "AuthenticationError" ? "auth" : "other" });
    process.exit(1);
  },
);
