// @vitest-environment jsdom

import { describe, expect, it } from "vitest";

import {
  bindRuntimeServingIdentity,
  readRuntimeServingIdentity,
} from "./runtimeIdentity";

const SHA = "a".repeat(40);

function response(value: unknown, status = 200): Response {
  return new Response(JSON.stringify(value), {
    headers: { "Content-Type": "application/json" },
    status,
  });
}

describe("runtime serving identity", () => {
  it("binds an authoritative preview SHA before login", async () => {
    const fetcher = async (input: RequestInfo | URL, init?: RequestInit) => {
      expect(input).toBe("/health/live");
      expect(init).toMatchObject({ cache: "no-store", credentials: "same-origin" });
      return response({
        application: "TwelveHats Isolated Acceptance",
        environment: "preview",
        status: "alive",
        version: SHA,
      });
    };

    const identity = await bindRuntimeServingIdentity(fetcher);

    expect(identity?.version).toBe(SHA);
    expect(document.querySelector('meta[name="application-sha"]')?.getAttribute("content")).toBe(SHA);
    expect(document.documentElement.dataset.servingSha).toBe(SHA);
    expect(document.documentElement.dataset.servingEnvironment).toBe("preview");
  });

  it.each([
    ["non-SHA version", { status: "alive", application: "TwelveHats", environment: "preview", version: "development" }],
    ["production environment", { status: "alive", application: "TwelveHats", environment: "production", version: SHA }],
    ["non-string environment", { status: "alive", application: "TwelveHats", environment: ["preview"], version: SHA }],
    ["non-live response", { status: "starting", application: "TwelveHats", environment: "preview", version: SHA }],
  ])("does not trust %s", async (_name, payload) => {
    expect(await readRuntimeServingIdentity(async () => response(payload))).toBeNull();
  });

  it("does not bind an unhealthy runtime response", async () => {
    expect(await readRuntimeServingIdentity(async () => response({}, 503))).toBeNull();
  });

  it("clears a stale marker before a failed bind", async () => {
    document.head.insertAdjacentHTML(
      "beforeend",
      `<meta name="application-sha" content="${SHA}">`,
    );
    document.documentElement.dataset.servingSha = SHA;
    document.documentElement.dataset.servingEnvironment = "preview";

    const identity = await bindRuntimeServingIdentity(async () => response({}, 503));

    expect(identity).toBeNull();
    expect(document.querySelector('meta[name="application-sha"]')).toBeNull();
    expect(document.documentElement.dataset.servingSha).toBeUndefined();
    expect(document.documentElement.dataset.servingEnvironment).toBeUndefined();
  });
});
