import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import bench


def fixture():
    state = dict(window=dict(hidden=True, physical=[800, 600]),
                 video=dict(msaa=1, render_scale_percent=100, dynamic_resolution=False),
                 camera=dict(viewport=[800, 600], vertical_fov_degrees=110),
                 scene=dict(columns=317, feet=[1.5, 41, .5], yaw_pitch=[90, 0], dimension=0),
                 pacing=dict(uncapped=True, display_sync=False), app=dict(commit="abc"),
                 gpu=dict(name="Metal"), render_distance_blocks=160)
    return dict(schema=1, clock="main_loop_start_to_start_ms", before=state,
                after=copy.deepcopy(state), intervals_ms=[5, 5, 1490],
                summary=dict(frames=3, low_1pct_fps=.67, p99_ms=1490))


class Benchmark(unittest.TestCase):
    def test_slow_frame_included(self):
        report = fixture()
        self.assertEqual(bench.validate(report, [800, 600], 1, 10, 110), 2)
        self.assertEqual(list(bench.intervals(report["intervals_ms"], 1)), [(1.5, 3, 2.)])

    def test_reject_invalid_run(self):
        for key, value in (("render_distance_blocks", 80), ("camera", dict(viewport=[400, 300])),
                           ("pacing", dict(uncapped=False)), ("window", dict(hidden=False))):
            report = fixture()
            report["after"][key] = value
            with self.assertRaises(ValueError):
                bench.validate(report, [800, 600], 1, 10, 110)
        for seconds, fov in [(2, 110), (1, 90)]:
            with self.assertRaises(ValueError):
                bench.validate(fixture(), [800, 600], seconds, 10, fov)

    def test_scene_constraints(self):
        for feet, msaa in [([1.5, 44, .5], 1), ([1.5, 41, .5], 2)]:
            with self.assertRaises(ValueError):
                bench.validate(fixture(), [800, 600], 1, feet=feet, msaa=msaa)

    def test_pose_change(self):
        report = fixture()
        report["after"]["scene"]["feet"][0] += 1
        self.assertNotEqual(bench.signature(report["before"]), bench.signature(report["after"]))

    def test_driver(self):
        def fake_client(command, **kwargs):
            self.assertEqual(kwargs["env"]["CINNABAR_HIDDEN_WINDOW"], "1")
            self.assertEqual(kwargs["env"]["CINNABAR_BENCH_NO_UI"], "1")
            self.assertIn("--no-vsync", command)
            Path(command[2]).write_text(json.dumps(fixture()))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "results"
            argv = ["bench", "--join", "localhost:19132", "--size", "800x600",
                    "--seconds", "1", "--repeat", "2", "--out", str(path)]
            with patch("sys.argv", argv), patch("subprocess.run", side_effect=fake_client):
                bench.main()
                with self.assertRaises(SystemExit):
                    bench.main()
            self.assertEqual(json.loads((path / "summary.json").read_text())["runs_fps"], [2., 2.])
            self.assertEqual(len((path / "run-2.csv").read_text().splitlines()), 4)
