"""V0.2 independent forecasting checks; run from project root."""
import copy
import json
import sys
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import forecast_v02 as f

class ForecastV02Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest,cls.df=f.load_snapshot()
        cls.bundles=json.loads((f.DATA/"context_bundle_20_real.json").read_text(encoding="utf-8"))
        cls.selection=json.loads((f.OUT/"selection.json").read_text(encoding="utf-8"))
    def test_labels_match_v01(self):
        old=pd.read_csv(f.DATA/"samples.csv",parse_dates=["cutoff_date","target_end"])
        m=self.df.merge(old,on=["topic","cutoff_date","target_end"],suffixes=("_v2","_v1"),validate="one_to_one")
        self.assertEqual(len(m),len(old))
        self.assertEqual(len(m),len(self.df))
        self.assertTrue((m.label_up_v2==m.label_up_v1).all())
        for col in f.V01:
            np.testing.assert_allclose(m[col+"_v2"],m[col+"_v1"],atol=1e-6,rtol=1e-8)
    def test_future_perturbation_does_not_change_predictions(self):
        b=self.bundles[0]
        cutoff=pd.Timestamp(b["cutoff_date"])
        changed=self.df.copy()
        # Even labels whose windows end on cutoff are excluded by the strict purge.
        forbidden=changed.target_end>=cutoff
        changed.loc[forbidden,"label_up"]=1-changed.loc[forbidden,"label_up"]
        changed.loc[forbidden,list(set(f.V01+f.REL))]=999999
        for model in f.MODELS:
            p=f.predict_bundle(b,self.df,model,self.manifest)
            q=f.predict_bundle(b,changed,model,self.manifest)
            self.assertEqual(p["probability_up"],q["probability_up"],model)
            self.assertLess(p["training_last_target_end"],b["cutoff_date"])
    def test_reject_invalid_context(self):
        b=copy.deepcopy(self.bundles[0])
        b["history"][-1]["timestamp"]="2026-01-01T00:00:00Z"
        with self.assertRaises(ValueError):
            f.predict_bundle(b,self.df,f.BASE,self.manifest)
        b=copy.deepcopy(self.bundles[0])
        b["dataset_sha256"]="0"*64
        with self.assertRaises(ValueError):
            f.predict_bundle(b,self.df,f.BASE,self.manifest)
        b=copy.deepcopy(self.bundles[0])
        b["actual_label"]=1
        with self.assertRaises(ValueError):
            f.predict_bundle(b,self.df,f.BASE,self.manifest)
    def test_selection_based_on_2024_only(self):
        s=self.selection
        self.assertEqual(s["model_id"],min(f.MODELS,key=lambda m:(s["validation_scores"][m]["brier"],f.MODELS.index(m))))
        val=pd.read_csv(f.OUT/"validation_predictions.csv")
        self.assertTrue((val.cutoff_date<"2025-01-01").all())
        self.assertEqual(len(val),25*len(f.TOPICS)*len(f.MODELS))
    def test_exploratory_outputs(self):
        p=pd.read_csv(f.OUT/"exploratory_2025_predictions.csv")
        self.assertEqual(len(p),255*len(f.MODELS))
        self.assertFalse(p.duplicated(["model_id","topic","cutoff_date"]).any())
        self.assertTrue((p.training_last_target_end<p.cutoff_date).all())
        self.assertTrue(p.probability_up.between(0,1).all())
    def test_prediction_export_no_truth(self):
        preds=[json.loads(line) for line in (f.OUT/"context_predictions.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(preds),20)
        self.assertEqual({p["experiment_id"] for p in preds},{b["experiment_id"] for b in self.bundles})
        for p in preds:
            self.assertFalse({"actual_label","future7_sum","label_up","actual_outcome"} & set(p))
            self.assertLess(p["training_last_target_end"],p["cutoff_date"])
            self.assertFalse(p["historical_availability_verified"])
            self.assertTrue(0<=p["probability_up"]<=1)
            self.assertEqual(p["model_id"],self.selection["model_id"])

if __name__=="__main__":
    with threadpool_limits(limits=2):
        unittest.main(verbosity=2)
