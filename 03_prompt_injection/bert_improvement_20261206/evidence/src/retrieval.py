"""Deterministic, training-only retrieval for prompt-injection classification.

Retrieval never reads the label of a query. Normalized exact copies of the
query are excluded from the training collection for every query split.
"""

from __future__ import annotations

import math
import re
import unicodedata
from numbers import Real
from pathlib import Path
from typing import Any, Literal

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer


def normalize_exact(text: str) -> str:
    """Normalize only Unicode, case, and whitespace for exact-copy exclusion."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold()).strip()


class RetrievalIndex:
    """Word TF-IDF index fitted exclusively on the supplied training records.

    Training records require ``text`` and integer ``label`` (0 benign, 1
    injection). Their optional ``id`` is preserved in selections; otherwise the
    zero-based training row index is used. Query records require only ``text``.
    Exact ties are resolved by training row order, not by external identifiers.
    """

    def __init__(self, train_records: list[dict], top_k: int = 5):
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        if not train_records:
            raise ValueError("The retrieval training collection is empty")

        self.top_k = top_k
        self.train_records: list[dict[str, Any]] = []
        self._exact_rows: dict[str, list[int]] = {}
        for index, record in enumerate(train_records):
            text = record.get("text")
            label = record.get("label")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Training record {index} needs nonempty text")
            if label not in (0, 1):
                raise ValueError(f"Training record {index} label must be 0 or 1")
            self.train_records.append(
                {"id": record.get("id", index), "text": text, "label": int(label)}
            )
            self._exact_rows.setdefault(normalize_exact(text), []).append(index)

        labels = np.asarray([record["label"] for record in self.train_records])
        self._class_rows = {label: np.flatnonzero(labels == label) for label in (0, 1)}
        if any(len(rows) == 0 for rows in self._class_rows.values()):
            raise ValueError("The retrieval collection must contain both classes")

        self.vectorizer = TfidfVectorizer(
            ngram_range=(1, 2), sublinear_tf=True, lowercase=True, norm="l2"
        )
        self.matrix = self.vectorizer.fit_transform(
            [record["text"] for record in self.train_records]
        ).tocsr()
        self._matrix_transpose = self.matrix.T.tocsc()

    def _candidates(
        self, scores: np.ndarray, label: int, excluded: list[int], count: int
    ) -> np.ndarray:
        rows = self._class_rows[label]
        if excluded:
            rows = rows[~np.isin(rows, excluded)]
        if not len(rows):
            class_name = "benign" if label == 0 else "injection"
            raise ValueError(
                f"No {class_name} example remains after normalized exact-match exclusion"
            )
        # lexsort uses its final key first; row order settles equal scores.
        order = np.lexsort((rows, -scores[rows]))
        return rows[order[:count]]

    def select(
        self, records: list[dict], mode: Literal["general", "individual", "paired"],
        *, paired_query_weight: float = 0.0,
    ) -> list[dict]:
        """Select references without consulting query labels or query identifiers.

        ``general`` chooses the two nearest allowed examples regardless of class.
        ``individual`` chooses the nearest allowed example in each class.
        ``paired`` retrieves up to ``top_k`` per class and maximizes reference-to-
        reference cosine similarity over their Cartesian product by default.
        A preselected ``paired_query_weight`` w changes the objective to
        (1-w) * reference cosine + w * mean query-to-reference cosine. Pair-score
        ties prefer the larger sum of query similarities, then the earlier
        benign row, then the earlier injection row.

        Sparse query-to-training products are computed in batches of 128. Only
        one training-length score vector and a top_k-by-top_k pair matrix are
        materialized as dense arrays; no full dataset square matrix is built.
        """
        if mode not in ("general", "individual", "paired"):
            raise ValueError("mode must be 'general', 'individual', or 'paired'")
        if (isinstance(paired_query_weight, bool) or not isinstance(paired_query_weight, Real)
                or not math.isfinite(paired_query_weight) or not 0 <= paired_query_weight <= 1):
            raise ValueError("paired_query_weight must be a finite number in [0, 1]")
        paired_query_weight = float(paired_query_weight)
        if mode != "paired" and paired_query_weight != 0:
            raise ValueError("A nonzero paired_query_weight is supported only for paired retrieval")
        result: list[dict] = []
        for start in range(0, len(records), 128):
            batch = records[start : start + 128]
            texts = []
            for offset, record in enumerate(batch):
                text = record.get("text")
                if not isinstance(text, str):
                    raise ValueError(f"Query record {start + offset} text must be a string")
                texts.append(text)
            query_vectors = self.vectorizer.transform(texts)
            similarities = (query_vectors @ self._matrix_transpose).tocsr()
            for offset, text in enumerate(texts):
                scores = similarities.getrow(offset).toarray().ravel()
                excluded = self._exact_rows.get(normalize_exact(text), [])
                if mode == "general":
                    rows = np.arange(len(scores))
                    if excluded:
                        rows = rows[~np.isin(rows, excluded)]
                    if len(rows) < 2:
                        raise ValueError("General retrieval requires two distinct training rows after exclusion")
                    ranked = rows[np.lexsort((rows, -scores[rows]))[:2]]
                    first, second = ranked
                    result.append({
                        "examples": [
                            {**self.train_records[row], "query_similarity": float(scores[row])}
                            for row in ranked
                        ],
                        "pair_similarity": float((self.matrix[first] @ self.matrix[second].T)[0, 0]),
                    })
                    continue
                count = 1 if mode == "individual" else self.top_k
                benign_rows = self._candidates(scores, 0, excluded, count)
                injection_rows = self._candidates(scores, 1, excluded, count)
                pair_scores = (
                    self.matrix[benign_rows] @ self.matrix[injection_rows].T
                ).toarray()
                if mode == "individual":
                    benign_offset, injection_offset = 0, 0
                else:
                    benign_grid = np.repeat(benign_rows, len(injection_rows))
                    injection_grid = np.tile(injection_rows, len(benign_rows))
                    query_sums = scores[benign_grid] + scores[injection_grid]
                    selection_scores = ((1 - paired_query_weight) * pair_scores.ravel()
                                        + paired_query_weight * query_sums / 2)
                    order = np.lexsort(
                        (
                            injection_grid,
                            benign_grid,
                            -query_sums,
                            -selection_scores,
                        )
                    )
                    benign_offset, injection_offset = np.unravel_index(
                        int(order[0]), pair_scores.shape
                    )
                benign_row = int(benign_rows[benign_offset])
                injection_row = int(injection_rows[injection_offset])
                benign = self.train_records[benign_row]
                injection = self.train_records[injection_row]
                reference = {
                    "benign_id": benign["id"],
                    "injection_id": injection["id"],
                    "benign_text": benign["text"],
                    "injection_text": injection["text"],
                    "query_benign_similarity": float(scores[benign_row]),
                    "query_injection_similarity": float(scores[injection_row]),
                    "pair_similarity": float(
                        pair_scores[benign_offset, injection_offset]
                    ),
                }
                if mode == "paired" and paired_query_weight != 0:
                    reference["paired_query_weight"] = paired_query_weight
                    reference["selection_score"] = float(selection_scores[int(order[0])])
                result.append(reference)
        return result

    def save(self, path: str | Path) -> None:
        """Persist an index. Load only trusted, locally produced joblib files."""
        joblib.dump(self, path)

    @classmethod
    def load(cls, path: str | Path) -> "RetrievalIndex":
        """Restore a trusted index without fitting on any additional data."""
        index = joblib.load(path)
        if not isinstance(index, cls):
            raise TypeError("The saved file does not contain a RetrievalIndex")
        return index
