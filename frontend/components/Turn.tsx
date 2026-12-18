"use client";

import { about, duration, withoutStars } from "@/lib/text";
import { isBusy, type Answer, type Citation, type Doc } from "@/lib/types";

import { Feedback } from "./Feedback";
import { Plain } from "./Plain";
import { Sources } from "./Sources";

export type Asked = {
  id: number;
  question: string;
  startedAt: number;
  /** Files that were not ready when it was asked. */
  unfinished: string[];
  answer?: Answer;
  problem?: string;
};

/** After so many seconds it is said that this can take longer. */
const LONG = 8;
const MOST_CHOICES = 8;

export function Turn({
  asked,
  space,
  documents,
  now,
  open = null,
  onOpen,
  onAgain,
  onRetry,
  onOver,
}: {
  asked: Asked;
  space: string;
  documents: Doc[];
  now: number;
  open?: Citation | null;
  onOpen: (citation: Citation) => void;
  onAgain: (question: string) => void;
  /** The same question once more, in the place of the one that did not work. */
  onRetry: () => void;
  onOver: (error: unknown) => void;
}) {
  const { answer, question, problem } = asked;
  return (
    <article className="turn">
      <h2 className="question">
        <span className="hide">问：</span>
        <Plain text={question} />
      </h2>
      <div aria-live="polite">
        {!answer && !problem && <Writing seconds={(now - asked.startedAt) / 1000} />}
        {problem && (
          <div className="bad" role="alert">
            <p>{problem}</p>
            <button type="button" className="quiet" onClick={onRetry}>
              再问一次
            </button>
          </div>
        )}
        {answer && (
          <AnswerView asked={asked} answer={answer} documents={documents} onAgain={onAgain} />
        )}
      </div>
      {answer && answer.citations.length > 0 && (
        <Sources
          citations={answer.citations}
          documents={documents}
          open={open}
          onOpen={onOpen}
        />
      )}
      {answer && !answer.which_document && (
        <Feedback
          space={space}
          answer={answer.answer_id}
          question={question}
          onOver={onOver}
        />
      )}
    </article>
  );
}

export function Writing({ seconds }: { seconds: number }) {
  return (
    <p className="writing">
      <span className="spin" aria-hidden="true" />
      正在找资料、写回答…
      {/* Not read aloud every second. */}
      <span className="soft" aria-hidden="true">
        {" "}
        {duration(seconds)}
      </span>
      {seconds >= LONG && (
        <span className="soft block small">总结一整份文件，或者回答很长时，要十几秒。没有卡住。</span>
      )}
    </p>
  );
}

export function AnswerView({
  asked,
  answer,
  documents,
  onAgain,
}: {
  asked: Pick<Asked, "question" | "unfinished">;
  answer: Answer;
  documents: Doc[];
  onAgain: (question: string) => void;
}) {
  const { unfinished } = asked;
  const whole = answer.whole_document;
  return (
    <>
      {whole && (
        <p className="scope">
          概括的是 <Plain text={whole.filename} className="name" />
          {whole.passages_read < whole.passages
            ? `。文件太长，一共 ${whole.passages} 段，只看了均匀挑出的 ${whole.passages_read} 段，可能有遗漏。`
            : `，全文 ${whole.passages} 段都看了。`}
        </p>
      )}
      {answer.which_document ? (
        <Which question={asked.question} documents={documents} onAgain={onAgain} />
      ) : (
        <p className={answer.answered ? "answer" : "answer none"}>
          <Plain text={withoutStars(answer.answer)} />
        </p>
      )}
      {answer.ai_description_cited && (
        <p className="note">
          这个回答用到了 AI 看图写的描述，它可能看错。点出处打开原图，对一下再用。
        </p>
      )}
      {unfinished.length > 0 && (
        <p className="note">
          提问的时候还有 {unfinished.length} 份文件没处理完，这个回答里没有它们的内容：
          <Plain text={unfinished.slice(0, 3).join("、")} />
          {unfinished.length > 3 ? " 等" : ""}。
          {whole ? "如果你要概括的是其中一份，等它处理完再问。" : "处理完以后可以再问一次。"}
        </p>
      )}
    </>
  );
}

/** The question was about a whole file, but not which one. This is a question back, not a "no". */
function Which({
  question,
  documents,
  onAgain,
}: {
  question: string;
  documents: Doc[];
  onAgain: (question: string) => void;
}) {
  const ready = documents.filter((doc) => doc.status === "done");
  return (
    <div className="which">
      <p>
        <strong>你问的是哪一份文件？</strong>点一份，或者写上文件名再问一次。
      </p>
      <ul className="choices">
        {ready.slice(0, MOST_CHOICES).map((doc) => (
          <li key={doc.id}>
            <button type="button" onClick={() => onAgain(about(doc.filename, question))}>
              <Plain text={doc.filename} />
            </button>
          </li>
        ))}
      </ul>
      {ready.length > MOST_CHOICES && (
        <p className="soft small">还有 {ready.length - MOST_CHOICES} 份没有列出来，写上文件名就行。</p>
      )}
    </div>
  );
}

export const unfinishedOf = (documents: Doc[]) => documents.filter(isBusy).map((d) => d.filename);
