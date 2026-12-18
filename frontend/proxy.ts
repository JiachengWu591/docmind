import { NextResponse, type NextRequest } from "next/server";

import { contentSecurityPolicy } from "@/lib/policy";

/** Gives every page its content security policy. Next.js puts the nonce on its own scripts. */
export function proxy(request: NextRequest) {
  const nonce = btoa(crypto.randomUUID());
  const policy = contentSecurityPolicy(nonce, process.env.NODE_ENV === "development");
  const headers = new Headers(request.headers);
  headers.set("Content-Security-Policy", policy);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", policy);
  return response;
}

export const config = {
  // Not for /api: there it would hold uploads in memory, and cut them off after 10 MB.
  matcher: "/((?!api/|_next/static|_next/image|pdfjs/|favicon.ico).*)",
};
