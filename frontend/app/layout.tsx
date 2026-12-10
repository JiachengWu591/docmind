import type { Metadata } from "next";
import "./globals.css";

// No next/font/google here: it downloads fonts from Google at build time, which fails on
// servers in mainland China. globals.css uses the system font stack instead.

export const metadata: Metadata = {
  title: "docmind",
  description: "带出处的文档问答",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
