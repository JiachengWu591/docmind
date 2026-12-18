import type { Metadata } from "next";

import { ResetPassword } from "@/components/ResetPassword";

export const metadata: Metadata = { title: "设置新密码 · docmind" };

export default function Page() {
  return <ResetPassword />;
}
