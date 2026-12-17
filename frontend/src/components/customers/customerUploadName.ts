// Match the upload endpoint's printable-character rules. The server remains
// authoritative for file format, size, digest and ownership.
const unsafe = /[\p{C}\p{Z}\\/:*?"<>|]/gu;
export function validUploadName(name: string) {
  return name.trim() === name && !name.startsWith(".") && Array.from(name).length <= 180
    && !name.replaceAll(" ", "").match(unsafe) && /\.(png|jpe?g|webp|pdf)$/i.test(name);
}

function extensionFor(bytes: Uint8Array) {
  const starts = (...signature: number[]) => signature.every((value, i) => bytes[i] === value);
  const ascii = (start: number, end: number) => String.fromCharCode(...bytes.subarray(start, end));
  if (starts(255, 216, 255) && bytes.at(-2) === 255 && bytes.at(-1) === 217) return ".jpg";
  if (starts(137, 80, 78, 71, 13, 10, 26, 10) && bytes.length >= 20
    && [0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130].every((value, i) => bytes.at(i - 12) === value)) return ".png";
  if (ascii(0, 4) === "RIFF" && ascii(8, 12) === "WEBP"
    && ["VP8 ", "VP8L", "VP8X"].includes(ascii(12, 16))
    && new DataView(bytes.buffer, bytes.byteOffset, bytes.length).getUint32(4, true) === bytes.length - 8) return ".webp";
  if (ascii(0, 5) === "%PDF-") {
    let end = bytes.length;
    while (end && [9, 10, 11, 12, 13, 32].includes(bytes[end - 1])) end--;
    if (ascii(end - 5, end) === "%%EOF") return ".pdf";
  }
  return undefined;
}

export function proposeUploadName(name: string, buffer: ArrayBuffer, review = false) {
  const extension = extensionFor(new Uint8Array(buffer));
  if (!extension) return undefined;
  const current = name.slice(name.lastIndexOf(".")).toLowerCase();
  if (validUploadName(name) && (current === extension || (extension === ".jpg" && current === ".jpeg"))) {
    const dot = name.lastIndexOf(".");
    return review ? { stem: name.slice(0, dot), extension: name.slice(dot) } : undefined;
  }
  const base = name.trim().replace(/\.[^.]+$/u, "").replace(unsafe, ch => ch === " " ? ch : "-")
    .replace(/^[. -]+/u, "");
  const stem = Array.from(base).slice(0, 180 - extension.length).join("").trimEnd() || "Customer file";
  return { stem, extension };
}
