"use client";

import { useState } from "react";

import { pagesOf } from "@/lib/geometry";
import { pagesText, withoutStars } from "@/lib/text";
import type { Citation, Doc } from "@/lib/types";

import { Plain } from "./Plain";

/** Answers about a whole document may name forty places. These are shown at once. */
export const FIRST = 4;

export function Sources({
  citations,
  documents,
  open = null,
  onOpen,
}: {
  citations: Citation[];
  documents: Doc[];
  open?: Citation | null;
  onOpen: (citation: Citation) => void;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? citations : citations.slice(0, FIRST);
  const rest = citations.length - shown.length;
  return (
    <section className="sources" aria-label="出处">
      <h3>出处</h3>
      <ol>
        {shown.map((citation, index) => (
          <li key={citation.chunk_id}>
            <Source
              citation={citation}
              number={index + 1}
              isOpen={citation === open}
              kind={documents.find((doc) => doc.id === citation.document_id)?.kind}
              onOpen={onOpen}
            />
          </li>
        ))}
      </ol>
      {rest > 0 && (
        <button type="button" className="quiet" onClick={() => setAll(true)}>
          再看 {rest} 处出处
        </button>
      )}
    </section>
  );
}

function Source({
  citation,
  number,
  isOpen,
  kind,
  onOpen,
}: {
  citation: Citation;
  number: number;
  isOpen: boolean;
  kind: string | undefined;
  onOpen: (citation: Citation) => void;
}) {
  const where = pagesText(pagesOf(citation.regions), kind);
  return (
    <>
      <button
        type="button"
        className="source"
        aria-current={isOpen || undefined}
        onClick={() => onOpen(citation)}
      >
        <span className="mark" aria-hidden="true">
          {number}
        </span>
        <span>
          <Plain text={citation.filename} className="name" />
          <span className="soft small"> {where}</span>
          <span className="hide">，打开原文</span>
        </span>
      </button>
      {(citation.heading || citation.text) && (
        <p className="excerpt">
          {citation.heading && <Plain text={citation.heading} className="heading" />}
          <Plain text={citation.text} />
        </p>
      )}
      {citation.ai_description && (
        <details className="generated">
          <summary>AI 看图写的描述，不是原文</summary>
          <p>
            <Plain text={withoutStars(citation.ai_description)} />
          </p>
        </details>
      )}
    </>
  );
}
