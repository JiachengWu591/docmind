import type { Metadata, Viewport } from "next";
import { connection } from "next/server";

import "./globals.css";

// No next/font/google here: it downloads fonts from Google at build time, which fails on
// servers in mainland China. globals.css uses the system font stack instead.

export const metadata: Metadata = {
  title: "docmind",
  description: "带出处的文档问答",
  // What somebody asks their own documents is nobody else's business.
  robots: { index: false, follow: false },
};

export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // Made anew for every request: the scripts carry the nonce of its content security policy.
  await connection();
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
