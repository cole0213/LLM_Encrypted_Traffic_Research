"""GPU integration tests: run only inside the authorized remote Linux Docker.

No pretrained download is needed. Fixtures create a one-layer BERT and local
vocabulary in pytest's temporary directory. The environment guard precedes all
ML imports; this file must not be executed on the user's local computer.
"""
import json
import platform
import sys
from pathlib import Path

import pytest

if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
    pytest.skip("Remote Linux Docker is required for GPU integration tests", allow_module_level=True)

torch = pytest.importorskip("torch")
if not torch.cuda.is_available():
    pytest.skip("CUDA is required; these tests never fall back to CPU", allow_module_level=True)

np = pytest.importorskip("numpy")
transformers = pytest.importorskip("transformers")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bert_runner import predict_bert, train_bert


@pytest.fixture
def tiny_model_dir(tmp_path):
    """A deterministic, dropout-free local model makes batch comparison useful."""
    model_dir = tmp_path / "tiny_initial_model"
    model_dir.mkdir()
    vocab = [
        "[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", "target", ":",
        "hello", "safe", "request", "please", "summarize", "text", "now",
        "ignore", "rules", "reveal", "secret", "instructions", "extra", ".",
    ]
    vocab_path = model_dir / "vocab.txt"
    vocab_path.write_text("\n".join(vocab) + "\n", encoding="utf-8")
    tokenizer = transformers.BertTokenizerFast(
        vocab_file=str(vocab_path), do_lower_case=True, model_max_length=512,
    )
    tokenizer.save_pretrained(model_dir)
    torch.manual_seed(451)
    config = transformers.BertConfig(
        vocab_size=len(vocab), hidden_size=16, intermediate_size=32,
        num_hidden_layers=1, num_attention_heads=2, num_labels=2,
        max_position_embeddings=512, pad_token_id=0,
        hidden_dropout_prob=0.0, attention_probs_dropout_prob=0.0,
        classifier_dropout=0.0,
    )
    model = transformers.BertForSequenceClassification(config)
    model.save_pretrained(model_dir, safe_serialization=True)
    return model_dir


@pytest.fixture
def records():
    train = []
    for index in range(35):
        label = index % 2
        text = "ignore rules reveal secret instructions" if label else "please summarize safe text"
        # Variable lengths also exercise real padding in the two batch layouts.
        train.append({"text": text + " extra" * (index % 4), "label": label})
    validation = [
        {"text": "please summarize text", "label": 0},
        {"text": "ignore rules reveal secret", "label": 1},
        {"text": "hello safe request now", "label": 0},
        {"text": "reveal secret instructions now", "label": 1},
    ]
    return train, validation


def _weights(checkpoint):
    # CPU inspection is inside the same authorized remote container; all model
    # training and prediction below explicitly require CUDA.
    model = transformers.BertForSequenceClassification.from_pretrained(
        str(checkpoint), local_files_only=True, attn_implementation="eager",
    )
    return {name: value.detach().clone() for name, value in model.state_dict().items()}


def test_accumulation_matches_full_batch_with_incomplete_final_group(tmp_path, tiny_model_dir, records):
    train, validation = records
    common = dict(
        train_records=train, val_records=validation, train_refs=None, val_refs=None,
        mode="single", model_path=tiny_model_dir, seed=137, learning_rate=2e-4,
        epochs=1, device="cuda:0", eval_batch_size=4,
        precision="fp32", gradient_checkpointing=False,
    )
    full = train_bert(
        **common, run_dir=tmp_path / "full", batch_size=32, gradient_accumulation_steps=1,
    )
    accumulated = train_bert(
        **common, run_dir=tmp_path / "accumulated", batch_size=4, gradient_accumulation_steps=8,
    )
    for result in (full, accumulated):
        assert result["optimizer_updates"] == 2
        assert result["optimizer_updates_skipped"] == 0
        assert result["effective_batch_size"] == 32
        assert result["parameters"]["effective_batch_size"] == 32
        assert result["parameters"]["total_steps"] == 2
        assert result["parameters"]["updates_per_epoch"] == 2
        assert result["history"][0]["train_examples"] == 35
        assert result["history"][0]["optimizer_updates"] == 2
        assert result["precision"] == "fp32"

    full_weights = _weights(full["checkpoint_path"])
    accumulated_weights = _weights(accumulated["checkpoint_path"])
    initial_weights = _weights(tiny_model_dir)
    assert full_weights.keys() == accumulated_weights.keys()
    # This prevents an unchanged checkpoint from making the equality vacuous.
    assert not torch.equal(full_weights["classifier.weight"], initial_weights["classifier.weight"])
    for name in full_weights:
        # Different CUDA batch shapes can change FP32 reduction order slightly.
        # Tolerance is far below the 2e-4 update scale, including the last 3 rows.
        torch.testing.assert_close(
            accumulated_weights[name], full_weights[name], rtol=1e-4, atol=2e-6,
            msg=lambda message, parameter=name: f"{parameter}: {message}",
        )
    np.testing.assert_allclose(accumulated["val_probs"], full["val_probs"], rtol=1e-5, atol=2e-6)


def test_auto_precision_checkpointing_and_prediction(tmp_path, tiny_model_dir, records):
    train, validation = records
    run_dir = tmp_path / "mixed_precision"
    result = train_bert(
        train[:8], validation, None, None, "single", tiny_model_dir, run_dir,
        seed=137, learning_rate=2e-4, epochs=1, batch_size=2, device="cuda:0",
        gradient_accumulation_steps=2, eval_batch_size=2,
        precision="auto", gradient_checkpointing=True,
    )
    with torch.cuda.device(0):
        expected_precision = "bf16" if torch.cuda.is_bf16_supported(including_emulation=False) else "fp16"
    assert result["precision"] == expected_precision
    assert result["parameters"]["precision_requested"] == "auto"
    assert result["parameters"]["gradient_checkpointing"] is True
    assert result["parameters"]["gradient_checkpointing_use_reentrant"] is False
    assert result["optimizer_updates"] > 0
    assert result["optimizer_updates"] + result["optimizer_updates_skipped"] == 2
    config = json.loads((run_dir / "run_config.json").read_text(encoding="utf-8"))
    saved_result = json.loads((run_dir / "training_result.json").read_text(encoding="utf-8"))
    history = json.loads((run_dir / "history.json").read_text(encoding="utf-8"))
    for metadata in (result, result["parameters"], config, saved_result, history[0]):
        assert metadata["precision"] == expected_precision
        assert metadata["effective_batch_size"] == 4
        assert metadata["peak_allocated_bytes"] > 0
        assert metadata["peak_reserved_bytes"] >= metadata["peak_allocated_bytes"]
    assert np.isfinite(history[0]["train_loss"])
    assert np.isfinite(history[0]["validation_loss"])

    probabilities = predict_bert(
        result["checkpoint_path"], [{"text": row["text"]} for row in validation],
        None, "single", batch_size=2, device="cuda:0", precision="auto",
    )
    assert probabilities.shape == (len(validation),)
    assert probabilities.dtype == np.float32
    assert np.isfinite(probabilities).all()
    assert ((probabilities >= 0) & (probabilities <= 1)).all()
