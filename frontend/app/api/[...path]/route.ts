import { forward } from "@/lib/forward";

// Read when a request comes, not when the image is built.
const backend = () => process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

async function handle(request: Request, context: RouteContext<"/api/[...path]">) {
  return forward(request, backend(), (await context.params).path);
}

export { handle as DELETE, handle as GET, handle as POST, handle as PUT };
