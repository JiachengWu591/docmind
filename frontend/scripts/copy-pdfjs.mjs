// Puts what pdf.js loads while it runs into public/pdfjs/, so that it comes from this site and
// from nowhere else. Runs before `next dev` and `next build`; the folder is not committed.
//
// Left out on purpose: the Liberation fonts (GPLv2 with an exception; browsers use the fonts of
// the system instead, DECISIONS D-002) and QuickJS, which would run scripts inside a PDF.
import { cp, mkdir, rm } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const from = join(root, "node_modules", "pdfjs-dist");
const to = join(root, "public", "pdfjs");

await rm(to, { recursive: true, force: true });
await mkdir(to, { recursive: true });
const files = [
  ["build/pdf.worker.min.mjs", "pdf.worker.min.mjs"],
  ["LICENSE", "LICENSE"],
  // Character maps, for Chinese PDFs that do not bring their own.
  ["cmaps", "cmaps"],
  ["iccs", "iccs"],
  ["wasm", "wasm"],
  ...["FoxitSymbol.pfb", "FoxitDingbats.pfb", "LICENSE_FOXIT"].map((name) => [
    `standard_fonts/${name}`,
    `standard_fonts/${name}`,
  ]),
];
for (const [source, target] of files) {
  await cp(join(from, source), join(to, target), {
    recursive: true,
    filter: (path) => !/quickjs/i.test(path),
  });
}
