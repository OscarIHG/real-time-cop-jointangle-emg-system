import csv
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from acquisition_systems.common.config import ConfigError, _coerce_bool, load_config
from acquisition_systems.common.dsp import fft_notch
from acquisition_systems.common.types import EmgSample
from acquisition_systems.common.utils import pelvic_obliquity_deg_from_landmarks
from acquisition_systems.recorder import Recorder
from scripts.post_process_emg import post_process_emg


class CoreBehaviourTests(unittest.TestCase):
    def test_bool_strings_are_parsed_strictly(self):
        self.assertTrue(_coerce_bool("true", field="test", default=False))
        self.assertFalse(_coerce_bool("FALSE", field="test", default=True))
        with self.assertRaises(ConfigError):
            _coerce_bool("not-a-bool", field="test", default=False)

    def test_config_accepts_ble_and_rejects_invalid_cop_gain(self):
        with tempfile.TemporaryDirectory() as tmp:
            valid = Path(tmp) / "valid.yaml"
            valid.write_text("emg_source: ble\nemg_ble_name: MyPCB\ncop_gain: [200000, -200000, 200000, 200000]\n",
                             encoding="utf-8")
            cfg = load_config(str(valid))
            self.assertEqual(cfg.emg_source, "ble")
            self.assertEqual(cfg.emg_ble_name, "MyPCB")
            self.assertEqual(len(cfg.cop_gain), 4)

            for bad_yaml in (
                "emg_source: bluetooth\n",
                "cop_gain: 0\n",
                "cop_gain: [true, 1, 2, 3]\n",
                "cop_gain: [1, 0, 1, 1]\n",
                "pose_min_visibility: 1.5\n",
            ):
                bad = Path(tmp) / "bad.yaml"
                bad.write_text(bad_yaml, encoding="utf-8")
                with self.assertRaises(ConfigError, msg=f"Should fail for {bad_yaml!r}"):
                    load_config(str(bad))

    def test_notch_filter_handles_non_bin_centred_signal(self):
        fs = 1000.0
        t = np.arange(0, 2, 1 / fs)
        raw = np.sin(2 * np.pi * 60.3 * t) + 0.2 * np.sin(2 * np.pi * 10 * t)
        filtered = fft_notch(raw, fs=fs, f0=60.0, bandwidth_hz=4.0)
        self.assertLess(np.std(filtered), np.std(raw))
        self.assertTrue(np.all(np.isfinite(filtered)))

    def test_pelvic_angle_uses_mediapipe_indices_and_nan_for_invalid(self):
        landmarks = np.full((33, 2), np.nan, dtype=float)
        landmarks[23] = [10.0, 20.0]
        landmarks[24] = [20.0, 10.0]
        self.assertAlmostEqual(
            pelvic_obliquity_deg_from_landmarks(landmarks), 45.0, places=5
        )
        landmarks[23, 0] = math.nan
        self.assertTrue(math.isnan(pelvic_obliquity_deg_from_landmarks(landmarks)))
        # Reject arrays smaller than MediaPipe's 33 landmarks (no legacy MoveNet fallback)
        self.assertTrue(math.isnan(pelvic_obliquity_deg_from_landmarks(np.zeros((17, 2)))))

    def test_pelvic_angle_sign_and_visibility_gate(self):
        # Frontal view: subject's left hip (23) appears on the image right.
        landmarks = np.full((33, 2), np.nan, dtype=float)
        landmarks[23] = [400.0, 290.0]   # left hip higher (smaller image y)
        landmarks[24] = [300.0, 300.0]
        self.assertGreater(pelvic_obliquity_deg_from_landmarks(landmarks), 0.0)
        landmarks[23] = [400.0, 300.0]
        self.assertAlmostEqual(pelvic_obliquity_deg_from_landmarks(landmarks), 0.0)
        vis = np.ones(33)
        vis[24] = 0.2
        self.assertTrue(math.isnan(pelvic_obliquity_deg_from_landmarks(landmarks, vis, 0.5)))

    def test_recorder_is_bounded_and_resets(self):
        recorder = Recorder(max_samples_per_stream=2)
        recorder.push_emg(EmgSample(0.0, 1.0))
        recorder.push_emg(EmgSample(0.001, 2.0))
        recorder.push_emg(EmgSample(0.002, 3.0))
        self.assertEqual(len(recorder._emg), 2)
        self.assertEqual(recorder.dropped_counts["emg"], 1)
        recorder.clear()
        self.assertEqual(len(recorder._emg), 0)
        self.assertEqual(recorder.dropped_counts["emg"], 0)

    def test_recorder_sanitizes_path_traversal_and_writes_notch_column(self):
        recorder = Recorder()
        for index in range(32):
            recorder.push_emg(EmgSample(index / 1000.0, 1.0))
        with tempfile.TemporaryDirectory() as tmp:
            path = recorder.to_csv_merged(tmp, "../escape")
            self.assertEqual(Path(path).parent.resolve(), Path(tmp).resolve())
            with Path(path).open(newline="", encoding="utf-8") as stream:
                header = next(csv.reader(stream))
            self.assertIn("emg_notch_V", header)

    def test_post_processing_runs_without_pandas_and_handles_leads_off_nans(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session_emg.csv"
            t = np.arange(0, 2, 0.01)
            values = 0.3 + 0.1 * np.sin(2 * np.pi * 60.0 * t)
            values[40:45] = np.nan  # simulated leads-off detachment gap
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["time_s", "emg_V"])
                for ti, vi in zip(t, values):
                    w.writerow([f"{ti:.6f}", "nan" if math.isnan(vi) else f"{vi:.6f}"])

            png_path = Path(tmp) / "out.png"
            output = post_process_emg(str(path), show_plot=False, png_path=str(png_path))
            self.assertTrue(png_path.exists() and png_path.stat().st_size > 1000)
            with Path(output).open(newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), len(t))
            self.assertIn("emg_notch_V", rows[0])
            self.assertIn("emg_envelope", rows[0])
            self.assertTrue(math.isnan(float(rows[42]["emg_envelope"])))
            self.assertTrue(math.isfinite(float(rows[10]["emg_envelope"])))


if __name__ == "__main__":
    unittest.main()
