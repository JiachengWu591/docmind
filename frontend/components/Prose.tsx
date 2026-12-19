import Link from "next/link";
import { Fragment } from "react";

import { blocks, type Block, type Part } from "@/lib/markdown";

/**
 * A text of this project, docs/PRIVACY.md, as a page. Its links can be clicked because nobody but
 * the project writes it. Never give it an answer, a file name or anything else that somebody sent:
 * components/Plain.tsx is for those (DECISIONS D-032).
 */
export function Prose({ text }: { text: string }) {
  return (
    <article className="prose">
      {blocks(text).map((block, n) => (
        <One key={n} block={block} />
      ))}
    </article>
  );
}

function One({ block }: { block: Block }) {
  if (block.kind === "ul") {
    return (
      <ul>
        {block.items.map((item, n) => (
          <li key={n}>
            <Words parts={item} />
          </li>
        ))}
      </ul>
    );
  }
  if (block.kind === "table") {
    return (
      <table>
        <thead>
          <tr>
            {block.head.map((cell, n) => (
              <th key={n} scope="col">
                <Words parts={cell} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row, n) => (
            <tr key={n}>
              {row.map((cell, column) => (
                // On a phone every cell is a line of its own and says what it is (globals.css).
                <td key={column} data-head={block.head[column].map((part) => part.text).join("")}>
                  <Words parts={cell} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    );
  }
  const Tag = block.kind;
  return (
    <Tag>
      <Words parts={block.parts} />
    </Tag>
  );
}

function Words({ parts }: { parts: Part[] }) {
  return parts.map((part, n) => {
    if (part.kind === "link") {
      return (
        <Link key={n} href={part.href} target="_blank" prefetch={false}>
          {part.text}
        </Link>
      );
    }
    if (part.kind === "strong") return <strong key={n}>{part.text}</strong>;
    if (part.kind === "code") return <code key={n}>{part.text}</code>;
    return <Fragment key={n}>{part.text}</Fragment>;
  });
}
