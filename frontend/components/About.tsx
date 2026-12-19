import Link from "next/link";

import project from "@/package.json";

/**
 * Which version this is, and where it says what becomes of one's files. In a tab of its own: the
 * page it is clicked on holds questions, or half a form, that are kept nowhere else.
 */
export function About() {
  return (
    <p className="soft small about">
      <Link href="/privacy" target="_blank">
        隐私说明
      </Link>
      ：存了什么、发给谁、怎么删。docmind {project.version}
    </p>
  );
}
