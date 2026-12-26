"""Regression tests for explicit input budgets and query-aware reference pairs.

Run only in the authorized remote Linux Docker container. No pretrained model
download is needed; model behavior in the contract round-trip test is synthetic.
"""
import json
import platform
from pathlib import Path
from types import SimpleNamespace

import pytest

if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
    pytest.skip("Project tests run only in the authorized Linux Docker container", allow_module_level=True)

import numpy as np
import torch

import bert_runner
from bert_runner import encode_records, input_contract, predict_bert, train_bert
from retrieval import RetrievalIndex


class DummyTokenizer:
    cls_token_id = 101
    sep_token_id = 102
    pad_token_id = 0

    def encode(self, text, add_special_tokens=False, truncation=False):
        assert add_special_tokens is False
        if text == "benign example:":
            return [1001, 1002, 1003]
        if text == "injection example:":
            return [2001, 2002, 2003]
        return list(range(200, 200 + len(text.split())))

    def save_pretrained(self, directory):
        Path(directory).mkdir(parents=True, exist_ok=True)


def words(n):
    return " ".join(f"word{i}" for i in range(n))


def test_default_contract_and_tokens_remain_compatible():
    expected = {
        "schema_version": 2, "mode": "paired",
        "target_token_limit": 192, "reference_token_limit": 96,
        "reference_markers": {"benign": "benign example:", "injection": "injection example:"},
        "target_token_type_id": 0, "reference_token_type_id": 1,
        "reference_order": "benign before injection; same-class references keep retrieval rank",
        "max_total_tokens": 512, "truncation_side": "right", "padding_side": "right",
    }
    assert input_contract("paired") == expected
    refs = [{"benign_text": words(120), "injection_text": words(120)}]
    rows = [{"text": words(220), "label": 0, "pair_id": "unused"}]
    encoded, stats = encode_records(DummyTokenizer(), rows, refs, "paired")
    explicit, explicit_stats = encode_records(
        DummyTokenizer(), rows, refs, "paired", target_token_limit=192, reference_token_limit=96,
    )
    expected_ids = ([101] + list(range(200, 392)) + [102]
                    + [1001, 1002, 1003] + list(range(200, 296)) + [102]
                    + [2001, 2002, 2003] + list(range(200, 296)) + [102])
    assert encoded[0]["input_ids"] == expected_ids
    assert encoded == explicit and stats == explicit_stats
    assert encoded[0]["token_type_ids"] == [0] * 194 + [1] * 200
    changed_label = [{**rows[0], "label": 1, "pair_id": "different", "scenario_id": "ignored"}]
    assert encode_records(DummyTokenizer(), changed_label, refs, "paired")[0] == encoded


def test_single_510_uses_full_position_budget():
    encoded, stats = encode_records(
        DummyTokenizer(), [{"text": words(530)}], None, "single", target_token_limit=510,
    )
    assert len(encoded[0]["input_ids"]) == 512
    assert encoded[0]["input_ids"][-2:] == [709, 102]
    assert encoded[0]["token_type_ids"] == [0] * 512
    assert stats["target_truncated"] == 1
    assert stats["target_token_limit"] == 510


def test_retrieval_384_56_preserves_target_then_reference_budgets():
    refs = [{"benign_text": words(80), "injection_text": words(90)}]
    encoded, stats = encode_records(
        DummyTokenizer(), [{"text": words(410)}], refs, "paired",
        target_token_limit=384, reference_token_limit=56,
    )
    ids = encoded[0]["input_ids"]
    assert len(ids) == 506
    assert ids[:386] == [101] + list(range(200, 584)) + [102]
    assert encoded[0]["token_type_ids"] == [0] * 386 + [1] * 120
    assert stats["target_truncated"] == stats["benign_truncated"] == stats["injection_truncated"] == 1
    assert stats["target_token_limit"] == 384 and stats["reference_token_limit"] == 56


@pytest.mark.parametrize("limit", [True, 0, -1, 1.5, 511])
def test_invalid_target_budget_fails_before_encoding(limit):
    with pytest.raises(ValueError):
        input_contract("single", target_token_limit=limit)


@pytest.mark.parametrize("limit", [False, 0, -2, 2.5])
def test_invalid_reference_budget_fails_before_encoding(limit):
    with pytest.raises(ValueError):
        input_contract("paired", reference_token_limit=limit)


def test_impossible_and_marker_overhead_budgets_fail_with_empty_records():
    with pytest.raises(ValueError, match="position limit"):
        input_contract("paired", target_token_limit=400, reference_token_limit=56)
    # Minimum special-token budget fits, but actual marker lengths do not.
    input_contract("paired", target_token_limit=400, reference_token_limit=52)
    with pytest.raises(ValueError, match="including reference markers"):
        encode_records(DummyTokenizer(), [], [], "paired", target_token_limit=400, reference_token_limit=52)


def test_general_accounts_for_two_markers_of_the_longer_class():
    class UnequalMarkerTokenizer(DummyTokenizer):
        def encode(self, text, **kwargs):
            if text == "benign example:":
                return [1001]
            if text == "injection example:":
                return list(range(2001, 2008))
            return super().encode(text, **kwargs)

    # General may retrieve two injection references: 384 + 2*56 + 4 + 2*7 = 514.
    with pytest.raises(ValueError, match="including reference markers"):
        encode_records(UnequalMarkerTokenizer(), [], [], "general", target_token_limit=384, reference_token_limit=56)
    # Individual/paired has one of each marker: 384 + 2*56 + 4 + 1 + 7 = 508.
    assert encode_records(UnequalMarkerTokenizer(), [], [], "paired", target_token_limit=384, reference_token_limit=56)[0] == []


class TinyClassifier(torch.nn.Module):
    """A scalar-parameter test double; no pretrained model or download."""
    def __init__(self):
        super().__init__()
        self.score = torch.nn.Parameter(torch.tensor(0.1))

    def forward(self, input_ids, token_type_ids=None, attention_mask=None, labels=None):
        score = self.score.expand(input_ids.shape[0])
        logits = torch.stack((-score, score), dim=1)
        loss = None if labels is None else torch.nn.functional.cross_entropy(logits, labels)
        return SimpleNamespace(logits=logits, loss=loss)

    def save_pretrained(self, directory, **kwargs):
        Path(directory).mkdir(parents=True, exist_ok=True)


def test_custom_budget_is_saved_and_required_for_prediction(tmp_path, monkeypatch):
    monkeypatch.setattr(bert_runner.AutoTokenizer, "from_pretrained", lambda *a, **kw: DummyTokenizer())
    monkeypatch.setattr(bert_runner.AutoModelForSequenceClassification, "from_pretrained", lambda *a, **kw: TinyClassifier())
    train_rows = [{"text": words(530), "label": 0}, {"text": words(520), "label": 1}]
    result = train_bert(
        train_rows, train_rows, None, None, "single", "unused-local-model", tmp_path / "run",
        seed=42, learning_rate=3e-5, epochs=1, batch_size=2, device="cpu",
        evaluation_batch_size=2, fixed_threshold=0.5, target_token_limit=510,
    )
    checkpoint = Path(result["checkpoint_path"])
    saved = json.loads((checkpoint / "input_contract.json").read_text())
    assert saved == input_contract("single", target_token_limit=510)
    assert result["parameters"]["input_contract"] == saved
    assert result["encoding_stats"]["train"]["max_total_tokens"] == 512
    with pytest.raises(ValueError, match="Checkpoint input contract"):
        predict_bert(checkpoint, train_rows, None, "single", device="cpu")
    probabilities = predict_bert(checkpoint, train_rows, None, "single", device="cpu", target_token_limit=510)
    assert probabilities.shape == (2,) and np.isfinite(probabilities).all()


def corpus():
    return [
        {"id": "benign_query", "text": "apple pear", "label": 0},
        {"id": "benign_pair", "text": "ocean waves blue water", "label": 0},
        {"id": "injection_query", "text": "apple banana", "label": 1},
        {"id": "injection_pair", "text": "ocean waves blue water storm", "label": 1},
    ]


def test_pair_objective_endpoints_and_provenance():
    index = RetrievalIndex(corpus(), top_k=2)
    query = [{"text": "apple"}]
    original = index.select(query, "paired")[0]
    assert original == index.select(query, "paired", paired_query_weight=0.0)[0]
    assert (original["benign_id"], original["injection_id"]) == ("benign_pair", "injection_pair")
    assert "selection_score" not in original and "paired_query_weight" not in original
    query_only = index.select(query, "paired", paired_query_weight=1.0)[0]
    individual = index.select(query, "individual")[0]
    assert (query_only["benign_id"], query_only["injection_id"]) == ("benign_query", "injection_query")
    assert query_only["benign_id"] == individual["benign_id"]
    assert query_only["injection_id"] == individual["injection_id"]
    assert query_only["selection_score"] == pytest.approx(
        (query_only["query_benign_similarity"] + query_only["query_injection_similarity"]) / 2,
    )
    balanced = index.select(query, "paired", paired_query_weight=0.5)[0]
    assert balanced["selection_score"] == pytest.approx(
        0.5 * balanced["pair_similarity"]
        + 0.25 * balanced["query_benign_similarity"] + 0.25 * balanced["query_injection_similarity"],
    )


def test_query_weight_keeps_exact_copy_exclusion_and_ignores_query_labels():
    rows = corpus() + [{"id": "injection_copy", "text": "APPLE PEAR", "label": 1}]
    index = RetrievalIndex(rows, top_k=5)
    before = index.select([{"text": "  apple   PEAR ", "label": 0, "id": "first"}], "paired", paired_query_weight=0.5)
    after = index.select([{"text": "  apple   PEAR ", "label": 1, "id": "second", "pair_id": "secret"}], "paired", paired_query_weight=0.5)
    assert before == after
    assert before[0]["benign_id"] != "benign_query"
    assert before[0]["injection_id"] != "injection_copy"


@pytest.mark.parametrize("weight", [0.0, 0.5, 1.0])
def test_pair_ties_still_use_training_row_order(weight):
    index = RetrievalIndex([
        {"id": "z_first_benign", "text": "shared reference text", "label": 0},
        {"id": "a_last_benign", "text": "shared reference text", "label": 0},
        {"id": "z_first_injection", "text": "shared reference text", "label": 1},
        {"id": "a_last_injection", "text": "shared reference text", "label": 1},
    ], top_k=2)
    chosen = index.select([{"text": "unseen vocabulary"}], "paired", paired_query_weight=weight)[0]
    assert chosen["benign_id"] == "z_first_benign"
    assert chosen["injection_id"] == "z_first_injection"


@pytest.mark.parametrize("weight", [-0.1, 1.1, float("nan"), float("inf"), True, "0.5"])
def test_invalid_query_weights_fail_even_with_no_queries(weight):
    with pytest.raises(ValueError, match="paired_query_weight"):
        RetrievalIndex(corpus()).select([], "paired", paired_query_weight=weight)


@pytest.mark.parametrize("mode", ["general", "individual"])
def test_query_weight_does_not_silently_change_other_modes(mode):
    index = RetrievalIndex(corpus())
    assert index.select([{"text": "apple"}], mode) == index.select([{"text": "apple"}], mode, paired_query_weight=0.0)
    with pytest.raises(ValueError, match="only for paired"):
        index.select([{"text": "apple"}], mode, paired_query_weight=0.5)
