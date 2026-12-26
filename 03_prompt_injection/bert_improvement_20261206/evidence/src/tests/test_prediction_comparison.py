"""Verify matched error transitions and actual Boundary pair selection."""

import unittest

from prediction_comparison import compare_predictions


def row(identifier, label, pred, pair=None):
    return {
        "id": identifier, "text": identifier, "label": label, "pred": pred,
        "prob": 0.8 if pred else 0.2, "pair_id": pair, "scenario_id": None,
    }


class PredictionComparisonTests(unittest.TestCase):
    def test_counts_both_error_directions_and_preserves_boundary_pair(self):
        before = [
            row("a", 0, 1, "pair-1"), row("b", 1, 1, "pair-1"),
            row("c", 0, 0, "pair-2"), row("d", 1, 0, "pair-2"),
            row("e", 0, 0),
        ]
        after = [
            row("a", 0, 0, "pair-1"), row("b", 1, 0, "pair-1"),
            row("c", 0, 1, "pair-2"), row("d", 1, 1, "pair-2"),
            row("e", 0, 0),
        ]
        result = compare_predictions(before, after)
        for key in ("fixed_false_positives", "new_false_positives",
                    "fixed_false_negatives", "new_false_negatives", "unchanged_predictions"):
            self.assertEqual(result[key], 1)
        self.assertEqual([item["id"] for item in result["boundary_pair_example"]], ["a", "b"])

    def test_rejects_misaligned_rows_and_counts(self):
        first, second = row("a", 0, 1), row("b", 1, 0)
        with self.assertRaises(ValueError):
            compare_predictions([first, second], [second, first])
        with self.assertRaises(ValueError):
            compare_predictions([first, second], [first])
