import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { reserveDebugPort, chromiumLaunchArgs, attachDiagnostics } from "../frontend/tests/browser-launch.mjs";

const executable = process.env.OM2B_CHROME_EXECUTABLE
  ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const launches = Number(process.env.BROWSER_LAUNCH_COUNT ?? "100");
if (!existsSync(executable)) throw new Error(`browser executable is unavailable: ${executable}`);

function delay(milliseconds) { return new Promise((resolve) => setTimeout(resolve, milliseconds)); }
async function removeProfile(profile) {
  for (let attempt = 0; attempt < 10; attempt += 1) {
    try {
      rmSync(profile, { recursive: true, force: true });
      return;
    } catch (error) {
      if (error?.code !== "ENOTEMPTY" && error?.code !== "EBUSY") throw error;
      await delay(100);
    }
  }
  rmSync(profile, { recursive: true, force: true });
}
async function waitForTarget(port, child, diagnostics) {
  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`browser exited ${child.exitCode}: ${diagnostics()}`);
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (response.ok) return;
    } catch { /* startup is still in progress */ }
    await delay(50);
  }
  throw new Error(`browser debugging endpoint did not start: ${diagnostics()}`);
}

async function launchOnce(index) {
  const profile = mkdtempSync(join(tmpdir(), "twelvehats-browser-launch-"));
  const port = await reserveDebugPort();
  const child = spawn(executable, chromiumLaunchArgs({ debuggingPort: port, profile }), {
    stdio: ["ignore", "pipe", "pipe"],
  });
  const diagnostics = attachDiagnostics(child);
  try {
    await waitForTarget(port, child, diagnostics);
    return { index, port, pid: child.pid };
  } finally {
    child.kill("SIGTERM");
    await delay(50);
    if (child.exitCode === null) child.kill("SIGKILL");
    await removeProfile(profile);
  }
}

const sequential = [];
for (let index = 1; index <= launches; index += 1) sequential.push(await launchOnce(index));

const concurrent = await Promise.all(
  ["a", "b", "c", "d"].map((label, index) => launchOnce(`concurrent-${label}-${index}`)),
);
const ports = [...sequential, ...concurrent].map((item) => item.port);
if (new Set(ports).size !== ports.length) throw new Error("debugging port collision detected");
console.log(JSON.stringify({
  schema: "twelvehats.browser-launch-qualification.v1",
  mock_keychain: true,
  loopback_only: true,
  sequential_launches: sequential.length,
  concurrent_launches: concurrent.length,
  unique_debugging_ports: ports.length,
  status: "PASS",
}));
