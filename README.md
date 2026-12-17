# docmind

*Document Q&A for one person or a small group: upload text PDFs, scans, slides and images, ask
questions, and get answers that cite the file and page. Click a citation to open the page with the cited region
highlighted.*

> **Status: in development (phase P3 of P0–P7). Nothing is released.** The features below are the
> v0.1.0 goal. Numbers appear in this README only after they have been measured, and
> `eval/verify.py` makes every one of them again from committed per-question results.
> Design and acceptance criteria: [PROJECT_SPEC.md](PROJECT_SPEC.md) (Chinese).

## What v0.1.0 will do

- Ingest text PDFs, scanned PDFs, images and PPTX in the background. Slides and images are
  converted to PDF first, so every citation opens in the same viewer. Then: OCR for scans, layout
  and table structure, image descriptions. Every chunk keeps its file and the page regions it
  covers, so a paragraph or table that crosses a page break is still highlighted in full.
- Answer in Chinese or English, with citations. An answer whose citations fail a deterministic
  check is dropped. When the documents do not contain the answer, it says so instead of guessing.
- Keep each user's or group's space apart: the space filter sits inside the retrieval query, and a
  second check rejects any citation from another space.
- Let users rate answers and delete what they uploaded.

## Results so far

<!-- verify.py writes this: start -->
| Release gate | Target | Result | |
|---|---|---|---|
| Character error rate on screenshots and photos of a screen | ≤ 5% | **28.5%** (95% CI 14.6%–45.4%) | **not met** |
| Cells of tables restored in the right place | ≥ 80% | **67.2%** | **not met** |
| The page with the answer is among the first 5 passages (test set) | ≥ 85% | not measured yet |  |
| Right answers (test set) | ≥ 80% | not measured yet |  |
| Answers whose cited pages support them (test set) | ≥ 90% | not measured yet |  |
| Right about what is not in the documents (test set) | ≥ 80% | not measured yet |  |
| From question to answer, 95th percentile (test set) | ≤ 8 s | not measured yet |  |
| API cost per question, at peak prices (test set) | ≤ ¥0.05 | not measured yet |  |

While choosing the settings, on the dev questions, with answers judged by Claude and not by a person: 61 of 70 answered right (87.1%), 15 of 16 right about what is not in the documents, 95% of the answers within 1.2 s. These numbers are biased upwards: the settings were picked on the same questions.
<!-- verify.py writes this: end -->

## How it is checked

- An evaluation set made and frozen before anybody saw an answer of the system: 176 questions with
  the page that answers each, 40 questions the documents cannot answer, 20 pages of OCR text and
  30 annotated tables. **Claude drafted nearly all of it**; the author decided what to keep and
  checked a random 30 of the questions (no error found). It is split into dev and test: tuning
  uses dev only, and test runs once per release.
- Answers to the test questions are judged by the author. Claude judges the same answers
  independently as a second rater, and the agreement between the two is reported.
- That set comes from the author's own documents (course slides and papers among them), so it is
  not published. The repository holds the
  per-question results, plus a small public demo set built from openly licensed documents so the
  pipeline can be rerun by anyone.
- Release gates (OCR character error rate, table accuracy, Recall@5, answer and citation accuracy,
  refusal rate, cross-space leaks, latency, cost) are in [PROJECT_SPEC.md](PROJECT_SPEC.md),
  section 5.

## Privacy

Uploaded files, question text and the private evaluation set never enter this repository. Logs
record counts, timing, cost and error types, not questions; only daily totals of those, with no
user identifiers, are committed. Answering calls an external LLM API,
so the relevant passages are sent to it; exactly what goes where will be documented in
`docs/PRIVACY.md` before launch.

## Known limits, stated in advance

- The evaluation questions were drafted by Claude, about one person's documents, and that person is
  also the main user. They may be easier than real questions, and results may not carry over to
  other people or other kinds of documents.
- Answer correctness is judged by that same person, which is partly subjective. Agreement with an
  LLM second rater is an upper bound, not a substitute for a second human judge.
- Real usage is mostly the author's own, logged over at least two weeks; any other users are
  reported as they are.
- In v0.1 the model calls no tools and takes no actions, so text injected into a document can at
  worst distort an answer. That is reduced, not removed.

## Related

- [rag-blast-radius](https://github.com/JiachengWu591/rag-blast-radius): where tenant isolation
  should live in a shared RAG index; docmind follows its result.
- [zh-ipi-bench](https://github.com/JiachengWu591/zh-ipi-bench): the style of the document-injection
  tests.

## License

The code is under the [MIT License](LICENSE). Third-party documents in `eval/public_demo/` keep
their own licenses, recorded next to each document.
