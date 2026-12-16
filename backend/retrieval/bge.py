"""bge-m3 and the bge rerankers, run directly with transformers, on the CPU.

Not through FlagEmbedding: its wrappers run every call twice, to probe the batch size (CLAUDE.md).
Texts are sorted by length and go through in small batches, because a batch takes as long as if
all its texts were as long as the longest one. On four cores that makes reranking 2 to 4 times as
fast as one batch for everything.
"""

import warnings
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import torch
from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

from retrieval.client import Embedded, Embedding

# What bge-m3 can read. The longest table of the evaluation set has 1264 tokens.
MAX_TOKENS = 8192
# Question and passage together; bge-reranker-base cannot read more.
MAX_PAIR_TOKENS = 512
# Tokens in a batch, padding included. Larger batches of passages are not faster on four cores, and
# a question has to wait until the one that is running is done: 0.6 s here, 1.8 s with 512.
BATCH_TOKENS = 128
PAIR_BATCH_TOKENS = 512


def batches(lengths: Sequence[int], budget: int) -> Iterator[list[int]]:
    """Positions of texts of similar length, as many as fit the budget and at least one."""
    batch: list[int] = []
    for position in sorted(range(len(lengths)), key=lambda p: lengths[p]):
        # They are sorted, so this one is the longest of its batch.
        if batch and (len(batch) + 1) * lengths[position] > budget:
            yield batch
            batch = []
        batch.append(position)
    if batch:
        yield batch


class Embedder:
    def __init__(self, folder: Path) -> None:
        self._tokenizer: Any = AutoTokenizer.from_pretrained(folder)
        # The weights stay in the file and are read from there when needed. Linux counts them as
        # cache that it may drop, so they are no danger when the memory gets short.
        model: Any = AutoModel.from_pretrained(folder, dtype=torch.float32)
        self._model = model.eval()
        # The sparse half of bge-m3: a weight for each token, from its last hidden state.
        self._weight: Any = torch.nn.Linear(model.config.hidden_size, 1)
        self._weight.load_state_dict(
            torch.load(folder / "sparse_linear.pt", map_location="cpu", weights_only=True)
        )
        self._special = set(self._tokenizer.all_special_ids)

    def plan(self, texts: Sequence[str]) -> list[list[int]]:
        """Which texts to give to `embed` together."""
        tokens = self._tokenizer(list(texts), truncation=True, max_length=MAX_TOKENS)
        return list(batches([len(ids) for ids in tokens["input_ids"]], BATCH_TOKENS))

    def embed(self, texts: Sequence[str]) -> Embedded:
        """All texts in one batch."""
        tokens = self._tokenizer(
            list(texts), truncation=True, max_length=MAX_TOKENS, padding=True, return_tensors="pt"
        )
        cut_off = sum(bool(encoding.overflowing) for encoding in tokens.encodings)
        with torch.inference_mode():
            hidden = self._model(**tokens).last_hidden_state
            dense = torch.nn.functional.normalize(hidden[:, 0].float(), dim=-1).tolist()
            weights = torch.relu(self._weight(hidden)).squeeze(-1).float().tolist()
        sparse = [
            self._by_token(ids, row)
            for ids, row in zip(tokens["input_ids"].tolist(), weights, strict=True)
        ]
        return Embedded([Embedding(d, s) for d, s in zip(dense, sparse, strict=True)], cut_off)

    def _by_token(self, ids: list[int], weights: list[float]) -> dict[int, float]:
        """A token that occurs more than once counts with its highest weight."""
        result: dict[int, float] = {}
        for token, weight in zip(ids, weights, strict=True):
            if weight > 0 and token not in self._special:
                result[token] = max(weight, result.get(token, 0.0))
        return result


class Reranker:
    def __init__(self, folder: Path) -> None:
        self._tokenizer: Any = AutoTokenizer.from_pretrained(folder)
        model: Any = AutoModelForSequenceClassification.from_pretrained(folder, dtype=torch.float32)
        self._model = model.eval()
        # Computing with 8-bit weights takes about two thirds of the time.
        with warnings.catch_warnings():  # PyTorch is moving this to a package of its own
            warnings.simplefilter("ignore")
            torch.ao.quantization.quantize_dynamic(
                self._model, {torch.nn.Linear}, dtype=torch.qint8, inplace=True
            )

    def relevance(self, question: str, passages: Sequence[str]) -> list[float]:
        def tokens(positions: Sequence[int], **options: Any) -> Any:
            return self._tokenizer(
                [question] * len(positions),
                [passages[p] for p in positions],
                # Cuts the passage, unless the question is even longer.
                truncation="longest_first",
                max_length=MAX_PAIR_TOKENS,
                **options,
            )

        scores = [0.0] * len(passages)
        if not passages:
            return scores
        lengths = [len(ids) for ids in tokens(range(len(passages)))["input_ids"]]
        for batch in batches(lengths, PAIR_BATCH_TOKENS):
            inputs = tokens(batch, padding=True, return_tensors="pt")
            with torch.inference_mode():
                logits = self._model(**inputs).logits.view(-1).float().tolist()
            for position, score in zip(batch, logits, strict=True):
                scores[position] = score
        return scores
