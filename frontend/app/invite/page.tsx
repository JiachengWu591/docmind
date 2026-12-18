import type { Metadata } from "next";

import { Invite } from "@/components/Invite";

export const metadata: Metadata = { title: "加入小组 · docmind" };

export default function Page() {
  return <Invite />;
}
