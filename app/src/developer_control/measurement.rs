//! Measure real main-loop intervals only after the first offscreen world frame retires.
use std::{
    fs::OpenOptions,
    io::Write,
    path::PathBuf,
    time::{Duration, Instant},
};

use anyhow::{Result, ensure};
use bevy::prelude::*;
use bridge::join_profile::JoinProfile;
use client_presentation::local_player::LocalViewPose;
use diagnostics::benchmark::{Frames, HISTOGRAM_EDGES_MS};
use serde_json::{Value, json};
use session_world::ClientWorld;

pub(crate) struct Plan {
    output: PathBuf,
    size: [u32; 2],
    warmup: Duration,
    duration: Duration,
}

impl Plan {
    pub(crate) fn from_args(args: &crate::args::ClientArgs) -> Result<Option<Self>> {
        let Some(output) = &args.headless_benchmark else {
            return Ok(None);
        };
        ensure!(
            cfg!(feature = "acceptance") && super::hidden_window_requested(),
            "use scripts/bench.py with a developer-control + acceptance build"
        );
        ensure!(
            args.address.is_some()
                && args.replay.is_none()
                && args.metrics_out.is_none()
                && args.acceptance_seconds.is_none()
                && args.no_vsync
                && args.frame_cap.is_none(),
            "benchmark requires an uncapped direct join without other metrics collectors"
        );
        ensure!(!output.try_exists()?, "benchmark output already exists");
        let size = std::env::var(developer_control::WINDOW_SIZE_ENV)
            .ok()
            .and_then(|s| developer_control::parse_size(&s))
            .ok_or_else(|| anyhow::anyhow!("missing benchmark size"))?;
        let seconds = args.metrics_sample_seconds.unwrap_or(30);
        ensure!(
            (1..=600).contains(&seconds) && args.metrics_warmup_seconds <= 600,
            "benchmark phases must be at most 600 seconds"
        );
        Ok(Some(Self {
            output: output.clone(),
            size,
            warmup: Duration::from_secs(args.metrics_warmup_seconds),
            duration: Duration::from_secs(seconds),
        }))
    }

    pub(crate) fn install(self, app: &mut App) {
        let mut run = Run::default();
        let mut done = false;
        app.add_systems(First, move |world: &mut World| {
            if done {
                return;
            }
            let exit = match run.tick(world, &self) {
                Ok(false) => return,
                Ok(true) => AppExit::Success,
                Err(error) => {
                    error!("benchmark failed: {error:#}");
                    AppExit::error()
                }
            };
            done = true;
            world.write_message(exit);
        });
    }

    fn observe(&self, world: &mut World) -> Result<Value> {
        ensure!(
            crate::hud_tools::has_offscreen_target(world),
            "offscreen target missing"
        );
        let mut data = super::benchmark::snapshot(world).map_err(anyhow::Error::msg)?;
        ensure!(
            data["window"]["hidden"] == true
                && data["window"]["physical"] == json!(self.size)
                && data["camera"]["viewport"] == json!(self.size),
            "unexpected window or camera size: {}",
            data["window"]
        );
        ensure!(
            data["pacing"]["uncapped"] == true && data["pacing"]["display_sync"] == false,
            "frame pacing is not uncapped: {}",
            data["pacing"]
        );
        let view = world
            .get_resource::<LocalViewPose>()
            .ok_or_else(|| anyhow::anyhow!("missing view"))?;
        let stream = world
            .resource::<ClientWorld>()
            .stream()
            .ok_or_else(|| anyhow::anyhow!("disconnected"))?;
        data["scene"] = json!({
            "feet": view.feet_translation().to_array(),
            "yaw_pitch": super::input::view_angles(view),
            "dimension": stream.current_dimension(),
            "columns": stream.loaded_column_count(),
            "remote_actors": stream.authority().remote_actors().count(),
        });
        Ok(data)
    }
}

#[derive(Default)]
struct Run {
    join: Option<u64>,
    ready: Option<Instant>,
    before: Option<Value>,
    clock: Clock,
}

impl Run {
    fn tick(&mut self, world: &mut World, plan: &Plan) -> Result<bool> {
        let now = Instant::now();
        let profile = JoinProfile::current();
        if self.ready.is_none() {
            let Some((stage, _)) = profile.completion() else {
                return Ok(false);
            };
            ensure!(
                stage == "first_world_frame_completed",
                "join ended at {stage}"
            );
            self.ready = Some(now);
            self.join = profile.id();
        }
        ensure!(
            profile.id() == self.join && world.resource::<ClientWorld>().stream().is_some(),
            "session changed during measurement"
        );
        if now.duration_since(self.ready.expect("join completed above")) < plan.warmup {
            return Ok(false);
        }
        if self.before.is_none() {
            self.before = Some(plan.observe(world)?);
            return Ok(false);
        }
        if !self.clock.sample(now, plan.duration) {
            return Ok(false);
        }
        let after = plan.observe(world)?;
        let frames = Frames::new("world", &self.clock.ms).map_err(anyhow::Error::msg)?;
        let report = json!({
            "schema": 1, "clock": "main_loop_start_to_start_ms", "warmup_s": plan.warmup.as_secs(),
            "requested_s": plan.duration.as_secs(), "before": self.before, "after": after,
            "summary": frames, "histogram_edges_ms": HISTOGRAM_EDGES_MS, "intervals_ms": self.clock.ms,
        });
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&plan.output)?;
        file.write_all(&serde_json::to_vec(&report)?)?;
        file.flush()?;
        Ok(true)
    }
}

#[derive(Default)]
struct Clock {
    first: Option<Instant>,
    previous: Option<Instant>,
    ms: Vec<f64>,
}

impl Clock {
    fn sample(&mut self, now: Instant, duration: Duration) -> bool {
        let first = *self.first.get_or_insert(now);
        if let Some(previous) = self.previous.replace(now) {
            self.ms
                .push(now.duration_since(previous).as_secs_f64() * 1000.);
        }
        now.duration_since(first) >= duration
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn retains_the_stall_crossing_the_end_without_counting_startup() {
        let mut clock = Clock::default();
        let t = Instant::now();
        let limit = Duration::from_secs(1);
        assert!(!clock.sample(t, limit));
        assert!(!clock.sample(t + Duration::from_millis(5), limit));
        assert!(clock.sample(t + Duration::from_millis(1500), limit));
        assert_eq!(clock.ms, [5., 1495.]);
    }
}
