/**
 * Words that somebody else wrote: an answer, a document, a file name, a person. They are put on
 * the page as text and never as HTML or Markdown, so a tag, a picture or an address in them is
 * only letters (DECISIONS D-032). This is the only component that shows such words; nothing in
 * this project may use dangerouslySetInnerHTML, which eslint.config.mjs sees to.
 *
 * `dir="auto"` keeps characters that turn the writing direction around inside their own box.
 */
export function Plain({ text, className = "" }: { text: string; className?: string }) {
  return (
    <span dir="auto" className={`plain ${className}`.trim()}>
      {text}
    </span>
  );
}
