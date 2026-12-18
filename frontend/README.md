# docmind frontend

Next.js (TypeScript, App Router). See the repository README and `CLAUDE.md` for how to run
everything; this folder only holds the web UI.

```
npm install
npm run dev        # http://localhost:3000, with the backend at BACKEND_URL or port 8000
npm run lint && npm run typecheck && npm test
```

- `app/api/` hands requests on to the backend, so the browser only ever talks to this site.
  `proxy.ts` gives every page a policy that lets it load nothing from anywhere else.
- `components/Plain.tsx` is how words of somebody else get on a page: as text (DECISIONS D-032).
- `lib/geometry.ts` is the only place that turns regions of a PDF into places on the screen.
- `scripts/copy-pdfjs.mjs` runs before `dev` and `build` and puts the files of pdf.js into
  `public/pdfjs/`, which is not committed.
- `e2e/walk.mjs` walks through the real application in a real browser and takes pictures. It
  stops services and costs a little, so give it a docker compose project of its own.
