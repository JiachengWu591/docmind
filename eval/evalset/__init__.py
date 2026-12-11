"""docmind evaluation sets: format, validation, dev/test split and freezing.

The format is described in eval/FORMAT.md. A set is a folder holding up to five JSONL files
(docs, qa, refusal, ocr, tables) and the documents they point to. The private set lives in
data/eval_private/ (not committed); the public demo set in eval/public_demo/.
"""
