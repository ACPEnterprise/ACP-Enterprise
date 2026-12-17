import { expect, it } from "vitest";
import { proposeUploadName, validUploadName } from "./customerUploadName";

const jpg = Uint8Array.of(255, 216, 255, 0, 255, 217).buffer;
const png = Uint8Array.of(137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130).buffer;
const webp = Uint8Array.of(82, 73, 70, 70, 8, 0, 0, 0, 87, 69, 66, 80, 86, 80, 56, 32).buffer;

it("matches photo signatures and leaves safe existing JPEG names alone", () => {
  expect(proposeUploadName("Café.JPEG", jpg)).toBeUndefined();
  expect(proposeUploadName("scan.PDF", jpg)).toEqual({ stem: "scan", extension: ".jpg" });
  expect(proposeUploadName("view", webp)).toEqual({ stem: "view", extension: ".webp" });
  expect(proposeUploadName("..front|gate.png", png)).toEqual({ stem: "front-gate", extension: ".png" });
  for (const bytes of [jpg, png, webp]) expect(proposeUploadName("file", bytes.slice(0, -1))).toBeUndefined();
});

it("limits names by Unicode code point and rejects hidden control characters", () => {
  const suggestion = proposeUploadName("🚰".repeat(190) + ".jpg", jpg)!;
  expect(suggestion.stem).toBe("🚰".repeat(176));
  expect(validUploadName(suggestion.stem + suggestion.extension)).toBe(true);
  for (const name of ["file\u202e.pdf", "a\u00a0b.png", "x\\y.jpg", "x/y.jpg", " x.pdf", "a\n.pdf"]) {
    expect(validUploadName(name)).toBe(false);
  }
});
