import { readFile } from "node:fs/promises";
import type { Metadata } from "next";

import { Prose } from "@/components/Prose";

export const metadata: Metadata = { title: "隐私说明 · docmind" };

/** For everybody, also without an account: one reads it before one has any. */
export default async function Page() {
  // The same file that stands in the repository. The Dockerfile puts it there for the image.
  const text = await readFile("../docs/PRIVACY.md", "utf8");
  return (
    <main className="paper">
      <Prose text={text} />
    </main>
  );
}
