#!/usr/bin/env python3
"""Run the offscreen client against a live world and summarize uncapped loop times."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile


def validate(report, size, seconds, distance=None, fov=None, feet=None, msaa=None):
    if report["schema"] != 1 or report["clock"] != "main_loop_start_to_start_ms":
        raise ValueError("unsupported measurement clock")
    samples = report["intervals_ms"]
    if not samples or not all(math.isfinite(x) and x > 0 for x in samples):
        raise ValueError("invalid frame intervals")
    if len(samples) != report["summary"]["frames"] or math.fsum(samples) < seconds * 1000 - 1e-5:
        raise ValueError("incomplete sample")
    for state in (report["before"], report["after"]):
        if (state["window"]["hidden"] is not True or state["window"]["physical"] != size
                or state["camera"]["viewport"] != size or state["video"]["render_scale_percent"] != 100
                or state["video"]["dynamic_resolution"] or not state["gpu"]["name"]
                or state["pacing"]["uncapped"] is not True or state["pacing"]["display_sync"] is not False):
            raise ValueError("invalid viewport, GPU, scale or frame cap")
        if feet is not None and math.dist(state["scene"]["feet"], feet) > .02:
            raise ValueError(f"unexpected spawn: {state['scene']['feet']}")
        if msaa is not None and state["video"]["msaa"] != msaa:
            raise ValueError("unexpected MSAA sample count")
        blocks = state["render_distance_blocks"]
        if not blocks or not state["scene"]["columns"]:
            raise ValueError("world not loaded")
        if distance is not None and blocks != distance * 16:
            raise ValueError(f"server supplied {blocks / 16} chunks, expected {distance}")
        if fov is not None and not math.isclose(state["camera"]["vertical_fov_degrees"], fov, abs_tol=.05):
            raise ValueError("projection differs from requested vertical FOV")
    return 1000 * len(samples) / math.fsum(samples)


def signature(state):
    scene = state["scene"]
    return (state["app"], state["gpu"]["name"], state["video"], state["render_distance_blocks"],
            scene["dimension"], [round(x, 2) for x in scene["feet"] + scene["yaw_pitch"]],
            round(state["camera"]["vertical_fov_degrees"], 2))


def intervals(samples, period):
    # Assign the entire last interval to the bucket it started in, even on a hitch.
    elapsed = start = 0.
    count = 0
    for ms in samples:
        elapsed += ms
        count += 1
        if elapsed - start >= period * 1000:
            yield elapsed / 1000, count, 1000 * count / (elapsed - start)
            start, count = elapsed, 0
    if count:
        yield elapsed / 1000, count, 1000 * count / (elapsed - start)


def run(args):
    size = list(map(int, args.size.split("x")))
    env = dict(os.environ, CINNABAR_BENCH_NO_UI="1", CINNABAR_HIDDEN_WINDOW="1", CINNABAR_WINDOW_SIZE=args.size,
               CINNABAR_WINDOW_SCALE_FACTOR="1")
    env.pop("CINNABAR_DEVELOPER_CONTROL", None)
    args.out.mkdir(parents=True, exist_ok=False)
    reference = None
    rates = []
    for i in range(1, args.repeat + 1):
        output = args.out / f"run-{i}.json"
        with tempfile.TemporaryDirectory(dir=args.out) as temp:
            path = Path(temp).resolve() / "measurement.json"
            command = [str(args.binary.resolve()), "--headless-benchmark", str(path),
                       "--address", args.join, "--no-vsync", "--metrics-warmup-seconds",
                       str(args.warmup), "--metrics-sample-seconds", str(args.seconds)]
            subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           check=True, timeout=args.timeout)
            report = json.loads(path.read_text())
            path.replace(output)
        fps = validate(report, size, args.seconds, args.expect_chunks, args.expect_fov,
                       args.expect_feet, args.expect_msaa)
        if reference is None:
            reference = signature(report["before"])
        if any(signature(report[k]) != reference for k in ("before", "after")):
            raise ValueError(f"pose, lens, settings, GPU or radius changed in run {i}")
        rates.append(fps)
        with output.with_suffix(".csv").open("x", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["frame", "interval_ms"])
            writer.writerows(enumerate(report["intervals_ms"], 1))
        for end, count, rate in intervals(report["intervals_ms"], args.frame_stats):
            print(f"run {i}  {end:.2f}s  {count} frames  {rate:.2f} fps")
        stats = report["summary"]
        print(f"run {i}  {fps:.2f} fps  1% low {stats['low_1pct_fps']}  p99 {stats['p99_ms']} ms")
    summary = {"runs_fps": rates, "median_fps": statistics.median(rates),
               "min_fps": min(rates), "max_fps": max(rates)}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path(__file__).resolve().parent / "Cinnabar.app/Contents/MacOS/cinnabar")
    parser.add_argument("--join", required=True, help="host:port")
    parser.add_argument("--size", default="2940x1846")
    parser.add_argument("--warmup", type=int, default=15)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--frame-stats", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=180, help="wall clock limit per process")
    parser.add_argument("--expect-chunks", type=int)
    parser.add_argument("--expect-fov", type=float)
    parser.add_argument("--expect-feet", nargs=3, type=float, metavar=("X", "Y", "Z"))
    parser.add_argument("--expect-msaa", type=int, choices=(1, 2, 4, 8))
    parser.add_argument("--out", type=Path, required=True, help="new directory")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]{2,5}x[0-9]{2,5}", args.size) or not all(
            16 <= int(side) <= 16384 for side in args.size.split("x")):
        parser.error("invalid size")
    if not (0 <= args.warmup <= 600 and 1 <= args.seconds <= 600 and 1 <= args.repeat <= 100
            and args.frame_stats > 0 and args.timeout > args.warmup + args.seconds):
        parser.error("invalid duration, repeat count or timeout")
    try:
        run(args)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"benchmark failed: {error}")


if __name__ == "__main__":
    main()
