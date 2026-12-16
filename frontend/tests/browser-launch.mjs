import { createServer } from "node:net";
import { existsSync, rmSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const pinnedBrowserCandidates = process.platform === "darwin"
  ? [
      join(homedir(), "Library/Caches/ms-playwright/chromium-1187/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),
      join(homedir(), "Library/Caches/ms-playwright/chromium_headless_shell-1187/chrome-mac/headless_shell"),
    ]
  : process.platform === "linux"
    ? [
        join(homedir(), ".cache/ms-playwright/chromium-1187/chrome-linux/chrome"),
        join(homedir(), ".cache/ms-playwright/chromium_headless_shell-1187/chrome-linux/headless_shell"),
      ]
    : [];

/** Resolve only the pinned disposable qualification browser; never use a personal browser install. */
export function resolveBrowserExecutable() {
  const configuredExecutable = process.env.OM2B_CHROME_EXECUTABLE
    ?? process.env.OM1B_CHROME_EXECUTABLE;
  const candidates = configuredExecutable
    ? [configuredExecutable]
    : pinnedBrowserCandidates;
  const executable = candidates.find((candidate) => candidate && existsSync(candidate));
  if (!executable) {
    throw new Error("Pinned disposable Chromium is unavailable; set OM2B_CHROME_EXECUTABLE to an approved test browser");
  }
  return executable;
}

/** Reserve a loopback-only port for one disposable browser session. */
export async function reserveDebugPort() {
  const server = createServer();
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  const port = typeof address === "object" && address ? address.port : null;
  await new Promise((resolve, reject) => {
    server.close((error) => (error ? reject(error) : resolve()));
  });
  if (!port) throw new Error("could not reserve a loopback browser debugging port");
  return port;
}

/**
 * Credential-storage isolation flags shared by every disposable browser
 * transport. These flags affect only the synthetic profile; application
 * authentication and authorization remain real.
 */
export function chromiumCredentialIsolationArgs() {
  const args = [
    "--no-first-run",
    "--no-default-browser-check",
    "--use-mock-keychain",
  ];
  // Linux Chromium otherwise probes the host keyring. This is only for the
  // disposable synthetic profile.
  if (process.platform === "linux") args.push("--password-store=basic");
  return args;
}

export function chromiumLaunchArgs({ debuggingPort, profile }) {
  const args = [
    "--headless=new",
    "--disable-gpu",
    ...chromiumCredentialIsolationArgs(),
    "--remote-debugging-address=127.0.0.1",
    `--remote-debugging-port=${debuggingPort}`,
    `--remote-allow-origins=http://127.0.0.1:${debuggingPort}`,
    `--user-data-dir=${profile}`,
    "about:blank",
  ];
  return args;
}

/**
 * Start disposable Chromium in its own process group so teardown can remove
 * the browser and every helper/renderer it owns without touching other test
 * sessions or the user's browser.
 */
export function chromiumSpawnOptions() {
  return {
    detached: process.platform !== "win32",
    stdio: ["ignore", "pipe", "pipe"],
  };
}

export function attachDiagnostics(child) {
  let diagnostics = "";
  let lifecycleError = "";
  const append = (chunk) => {
    // Browser diagnostics can contain command-line paths but must never be
    // used as a credential or application-evidence channel.
    diagnostics = `${diagnostics}${chunk}`.slice(-8000);
  };
  child.once("error", (error) => {
    lifecycleError = `${error?.name ?? "Error"}: ${error?.message ?? String(error)}`;
  });
  child.stderr?.on("data", append);
  child.stdout?.on("data", append);
  return () => [lifecycleError, diagnostics].filter(Boolean).join("\n");
}

export function assertBrowserRunning(child, diagnostics) {
  if (child.exitCode !== null || child.signalCode !== null) {
    const detail = diagnostics?.() || "no browser diagnostics captured";
    throw new Error(`Chromium exited before qualification completed (code=${child.exitCode ?? "null"}, signal=${child.signalCode ?? "none"}): ${detail}`);
  }
}

/** Terminate one owned browser process group and wait for it to exit. */
export async function terminateDisposableProcess(child, graceMilliseconds = 1500) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  const pid = child.pid;
  const signal = (name) => {
    if (!pid) return false;
    try {
      if (process.platform !== "win32") process.kill(-pid, name);
      else child.kill(name);
      return true;
    } catch {
      try {
        child.kill(name);
        return true;
      } catch {
        return false;
      }
    }
  };
  signal("SIGTERM");
  if (child.exitCode === null && child.signalCode === null) {
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, graceMilliseconds);
      child.once("exit", () => {
        clearTimeout(timer);
        resolve();
      });
    });
  }
  if (child.exitCode === null && child.signalCode === null) signal("SIGKILL");
}

/** Remove only the disposable profile owned by this browser session. */
export async function removeDisposableProfile(profile) {
  for (let attempt = 0; attempt < 10; attempt += 1) {
    try {
      rmSync(profile, { recursive: true, force: true });
      return;
    } catch (error) {
      if (error?.code !== "ENOTEMPTY" && error?.code !== "EBUSY") throw error;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
  }
  rmSync(profile, { recursive: true, force: true });
}
