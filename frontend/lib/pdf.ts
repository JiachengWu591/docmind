import type { PDFDocumentLoadingTask } from "pdfjs-dist";

/** Filled by scripts/copy-pdfjs.mjs. Everything pdf.js needs comes from this site. */
const FOLDER = "/pdfjs/";

let library: Promise<typeof import("pdfjs-dist")> | undefined;

/** Only loaded when the first document is opened. */
function pdfjs() {
  library ??= import("pdfjs-dist").then((lib) => {
    lib.GlobalWorkerOptions.workerSrc = `${FOLDER}pdf.worker.min.mjs`;
    return lib;
  });
  return library;
}

/**
 * Pages are drawn on a canvas and that is all: no links, no forms, and no scripts of the PDF,
 * which are in layers and files of pdf.js that this project does not use.
 */
export async function openPdf(address: string): Promise<PDFDocumentLoadingTask> {
  const lib = await pdfjs();
  return lib.getDocument({
    url: address,
    cMapUrl: `${FOLDER}cmaps/`,
    cMapPacked: true,
    standardFontDataUrl: `${FOLDER}standard_fonts/`,
    iccUrl: `${FOLDER}iccs/`,
    wasmUrl: `${FOLDER}wasm/`,
    enableXfa: false,
    // Fetch the pages that are looked at, not all 100 MB.
    disableAutoFetch: true,
    disableStream: true,
  });
}
