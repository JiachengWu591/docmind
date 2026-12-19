/**
 * The few signs of Markdown that docs/PRIVACY.md uses, as data. Not for words of anybody else:
 * those are shown by components/Plain.tsx, as they are (DECISIONS D-032).
 */
export type Part = { kind: "text" | "strong" | "code"; text: string } | Link;
type Link = { kind: "link"; text: string; href: string };
export type Block =
  | { kind: "h1" | "h2" | "h3" | "p"; parts: Part[] }
  | { kind: "ul"; items: Part[][] }
  | { kind: "table"; head: Part[][]; rows: Part[][][] };

export function inline(text: string): Part[] {
  return text
    .split(/(\*\*.+?\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\))/)
    .filter(Boolean)
    .map((piece): Part => {
      const link = /^\[([^\]]+)\]\((https:[^)]+)\)$/.exec(piece);
      if (link) return { kind: "link", text: link[1], href: link[2] };
      if (/^\*\*.+\*\*$/.test(piece)) return { kind: "strong", text: piece.slice(2, -2) };
      if (/^`.+`$/.test(piece)) return { kind: "code", text: piece.slice(1, -1) };
      return { kind: "text", text: piece };
    });
}

const cells = (line: string) =>
  line.replace(/^\||\|$/g, "").split("|").map((cell) => inline(cell.trim()));

/** One block between two empty lines. A heading stands alone. */
function block(text: string): Block {
  const lines = text.split("\n");
  const heading = /^(#{1,3}) (.+)$/.exec(text);
  if (heading) {
    return { kind: `h${heading[1].length}` as "h1" | "h2" | "h3", parts: inline(heading[2]) };
  }
  if (lines.every((line) => line.startsWith("- "))) {
    return { kind: "ul", items: lines.map((line) => inline(line.slice(2))) };
  }
  if (lines.length > 2 && lines.every((line) => line.startsWith("|"))) {
    return { kind: "table", head: cells(lines[0]), rows: lines.slice(2).map(cells) };
  }
  return { kind: "p", parts: inline(lines.join(" ")) };
}

export function blocks(text: string): Block[] {
  return text.replace(/\r\n/g, "\n").trim().split(/\n{2,}/).map(block);
}
