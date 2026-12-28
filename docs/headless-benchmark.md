# Offscreen live-server benchmark

Use the Apple Silicon artifact from **Headless benchmark for Apple Silicon**.
Extract the tarball to its own directory, outside Applications. The bundle is
ad-hoc signed. Use an already prepared, verified profile with a signed-in
account, trusted server and accepted packs. Close the normal client first.
The benchmark uses the same profile. Ordinary game activity can update caches
and recent servers. Missing first-run preparation stops the run.

From the extracted directory, run the following command.

```sh
python3 bench.py --join nethernet.playhive.com:19132 --size 2940x1846 \
  --warmup 15 --seconds 30 --repeat 3 --frame-stats 1 --timeout 180 \
  --expect-chunks 10 --expect-fov 110 --expect-feet 1.5 41 0.5 --expect-msaa 1 --out hive-01
```

With a source checkout, use `python3 scripts/bench.py --binary /path/to/cinnabar`
and the same options. Build with both `developer-control` and `acceptance`.
The regular release lacks the required mode. Use a fresh output directory.
The timeout covers startup, joining, warmup, sampling and shutdown per run.
A server transfer during warmup or measurement invalidates the run.

The first GPU-completed world frame starts warmup. The sample clock measures
elapsed time between consecutive Bevy First schedule observations. It includes
the whole last interval, even when a stall crosses the deadline. The report
measures CPU loop throughput with offscreen rendering. It does not measure
display refresh, GPU completion rate or latency to the monitor.

Each run writes raw milliseconds to CSV and JSON. JSON includes frame-time
percentiles, histogram edges, 1% and 0.1% lows, GPU, build, camera, entity count,
loaded columns, requested distance and negotiated distance in blocks. The
driver prints time buckets after each run to avoid console I/O during sampling.
It writes summary.json only after all runs pass. FPS is frame count divided
by elapsed time. The aggregate is the median of independent run rates.

Use 100% render scale with dynamic resolution disabled. The driver checks
the actual viewport, pacing, projection and scene at both boundaries. Pose
and angle comparisons round to two decimals. Optional expectations
check the negotiated radius, vertical lens angle, MSAA and player position
(within 0.02 blocks) without changing settings.
Compare the raw reports for weather, population and chunk differences.
A live server can vary even at identical coordinates. For staged routes and
per-stage traces, use the [resident benchmark](benchmarks.md) in the repository.
