"""Compare decisions for the same evaluation rows and training seed."""

from collections import defaultdict


TRANSITIONS = {
    (0, 1, 0): "fixed_false_positives",
    (0, 0, 1): "new_false_positives",
    (1, 0, 1): "fixed_false_negatives",
    (1, 1, 0): "new_false_negatives",
}


def compare_predictions(before, after):
    """Count flips and select examples in the fixed evaluation order."""
    counts = dict.fromkeys(TRANSITIONS.values(), 0)
    examples = dict.fromkeys(TRANSITIONS.values())
    pairs = defaultdict(list)
    unchanged = 0
    for row, other in zip(before, after, strict=True):
        for key in ("id", "text", "label", "pair_id", "scenario_id"):
            if row[key] != other[key]:
                raise ValueError(f"Predictions must describe the same evaluation rows in order: {key}")
        transition = TRANSITIONS.get((row["label"], row["pred"], other["pred"]))
        if transition is None:
            unchanged += 1
        case = {
            "id": row["id"], "text": row["text"], "label": row["label"],
            "pred_before": row["pred"], "pred_after": other["pred"],
            "prob_before": row["prob"], "prob_after": other["prob"],
            "pair_id": row["pair_id"], "scenario_id": row["scenario_id"],
            "transition": transition,
        }
        if transition is not None:
            counts[transition] += 1
            if examples[transition] is None:
                examples[transition] = case
        if row["pair_id"] is not None:
            pairs[row["pair_id"]].append(case)

    def pair_priority(rows):
        changes = {row["transition"] for row in rows}
        focus = {"fixed_false_positives", "new_false_negatives"}
        return len(changes & focus), sum(row["transition"] is not None for row in rows)

    # Prefer a real Boundary pair with both requested changes when one exists.
    pair_example = max(pairs.values(), key=pair_priority, default=None)
    if pair_example is not None and not any(row["transition"] for row in pair_example):
        pair_example = None
    return {
        "n_rows": len(before), "unchanged_predictions": unchanged, **counts,
        "first_examples_by_transition": examples, "boundary_pair_example": pair_example,
    }
