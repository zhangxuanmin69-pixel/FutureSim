import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd
import forecast_spec_v01 as spec


class OriginalTargetTests(unittest.TestCase):
    def test_label_is_exactly_day_seven_value_vs_cutoff_value(self):
        dates = pd.date_range("2024-01-01", periods=60, freq="D")
        values = np.full(60, 100.0)
        cutoff_index = 35
        values[cutoff_index + 7] = 101.0
        rows = spec.build_topic_frame(pd.Series(values, index=dates), "Artificial_intelligence")
        row = rows.loc[rows["cutoff_date"] == dates[cutoff_index]].iloc[0]
        self.assertEqual(row["cutoff_value"], 100.0)
        self.assertEqual(row["target_day7_value"], 101.0)
        self.assertEqual(row["label_up"], 1)

    def test_future_perturbation_does_not_change_cutoff_features(self):
        dates = pd.date_range("2024-01-01", periods=60, freq="D")
        values_a = np.arange(60, dtype=float) + 100
        values_b = values_a.copy()
        cutoff_index = 35
        values_b[cutoff_index + 1:] *= 50
        rows_a = spec.build_topic_frame(pd.Series(values_a, index=dates), "Artificial_intelligence")
        rows_b = spec.build_topic_frame(pd.Series(values_b, index=dates), "Artificial_intelligence")
        cutoff = dates[cutoff_index]
        a = rows_a.loc[rows_a["cutoff_date"] == cutoff].iloc[0]
        b = rows_b.loc[rows_b["cutoff_date"] == cutoff].iloc[0]
        for column in spec.FEATURES:
            self.assertAlmostEqual(float(a[column]), float(b[column]), places=10)

    def test_training_excludes_unresolved_labels(self):
        frame = pd.DataFrame({
            "target_time": pd.to_datetime(["2024-01-01", "2024-01-07", "2024-01-08", "2024-01-09"]),
            "label_up": [0, 1, 0, 1],
        })
        train = spec.eligible_train(frame, "2024-01-08")
        self.assertTrue((train["target_time"] < pd.Timestamp("2024-01-08")).all())
        self.assertEqual(len(train), 2)

    def test_target_is_separate_from_team_contract(self):
        self.assertEqual(spec.TARGET_DEFINITION, "value_at_t_plus_7_days > value_at_cutoff_day_t")
        self.assertNotEqual(spec.TARGET_DEFINITION, spec.team.TARGET)


if __name__ == "__main__":
    unittest.main(verbosity=2)
