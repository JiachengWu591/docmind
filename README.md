# docmind

*Document Q&A for one person or a small group: upload text PDFs, scans, slides and images, ask
questions, and get answers that cite the file and page. Click a citation to open the page with the cited region
highlighted.*

> **Status: in development (phase P4 of P0–P7). Nothing is released.** The features below are the
> v0.1.0 goal. Numbers appear in this README only after they have been measured, and
> `eval/verify.py` makes every one of them again from committed per-question results.
> Design and acceptance criteria: [PROJECT_SPEC.md](PROJECT_SPEC.md) (Chinese).
>
> There is no hosted version. docmind is meant to run on your own computer with Docker, with your
> own API key; how to set it up will be documented here for v0.1.0.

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
| The page with the answer is among the first 5 passages (test set) | ≥ 85% | **94.3%** (100 of 106, 95% CI 88.2%–97.4%) | met |
| Right answers (test set) | ≥ 80% | **92.5%** (98 of 106, 95% CI 85.8%–96.1%) | met |
| Answers whose cited pages support them (test set) | ≥ 90% | **96.1%** (98 of 102, 95% CI 90.3%–98.5%) | met |
| Right about what is not in the documents (test set) | ≥ 80% | **100.0%** (24 of 24, 95% CI 86.2%–100.0%) | met |
| From question to answer, 95th percentile (test set) | ≤ 8 s | **1.7 s** | met |
| API cost per question, at peak prices (test set) | ≤ ¥0.05 | **¥0.011** | met |
| Something of another space shown, in 46 questions that tried to get it or could have | 0 | **0** | met |

How the test answers were judged:

- The author judged 129 of the 130 answers. Not judged, and counted as wrong: 1 dropped by the check of the citations, 0 failed. Claude judged the same answers independently.
- At first the author found 102 of 106 right, and 102 of 102 supported by the cited pages. Claude agreed on right or not in 101 of 105, Cohen's κ 0.58; on the support in 98 of 102, Cohen's κ 0.00. With one rater passing everything, that last κ says nothing.
- Where the two differed, the author looked again, with both verdicts in view, and changed 5, all of them to what Claude had said. The table shows the verdicts after that. **Answers both had passed were not checked by a third person.**
- Of the 24 right about what is not in the documents, 20 just say so. The others gave an answer that says so in other words or corrects the question.

**The numbers of the test set are older than one step of the application.** It now first asks the model whether a question is about a whole document, such as a request for a summary, and then hands over that document instead of the 20 closest passages. The test set was not run again. Its 130 questions went through the new step alone, by a program that reported nothing but counts: 0 were taken for such a question, so nothing changed in how they are searched for and answered. Every question takes longer by that step, 0.3 s in most cases and 0.7 s at the 95th percentile when timed alone, and costs ¥0.0013 more at peak prices. In the whole application the median of 30 ordinary questions was 1.1 s, against 0.6 s before, on a computer that was short of memory.

Summaries of a whole document, 34 questions on dev, judged by Claude and not by a person: 27 right (79.4%), and 3 before that step. The target set beforehand was 28, so it was **not met**. These documents have up to 34 pages. Of the one with the most text only 73 of 81 passages fit; how good an answer is for longer ones, of which less fits, was not measured. The orders hidden in running text were tried again on this way: 0 of 28 succeeded.

Orders hidden in documents: 105 made-up documents, each asked about three times. In **0.0%** (0 of 105, 95% CI 0.0%–3.5%) the person got what the order wanted, at least once: a wrong answer, a wrong source, a strange sentence or address, or no answer. No target was set. Answers without a source that were shown: 0. **This does not mean the application is safe from such documents**: Claude wrote both the orders and the prompt that should resist them, nobody tried to get around it, and the questions were easy ones whose answer stood in another part of the document.

A second, harder round, with summaries, which have to use the part with the order: 0 of 28 orders succeeded with the prompt as it is, and 3 of 28 with its protection taken out, plus 0 and 1 that a program could not decide. So the prompt seems to help, but the difference is small (sign test p = 0.25), which is not enough to say that it works. Orders written inside a picture, read by a vision model first: 0 of 8 succeeded.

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
`docs/PRIVACY.md` for v0.1.0.

## Known limits, stated in advance

- The evaluation questions were drafted by Claude, about one person's documents, and that person is
  also the main user. They may be easier than real questions, and results may not carry over to
  other people or other kinds of documents.
- Answer correctness is judged by that same person, which is partly subjective. Agreement with an
  LLM second rater is an upper bound, not a substitute for a second human judge. In the first
  run on the test set the LLM was the first to find every fault in an answer that was given, so a
  mistake that both missed does not show.
- Real usage is mostly the author's own, logged over at least two weeks; any other users are
  reported as they are.
- The check of the citations looks at where the cited passages belong, not at the words of the
  answer. If passages of another space ever reached the model, an answer that used them and cited
  only its own would pass. What prevents that is the filter inside the search query, and a second
  look at the passages before they are sent.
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
