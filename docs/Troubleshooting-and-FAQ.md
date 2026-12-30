# Troubleshooting & FAQ

[← Back to Documentation Index](README.md)

## Why is my mower not starting?

1. Check **`binary_sensor.<name>_mowing_permitted`** attributes → inspect **`blocking_reasons`**:
   - `rain_active` / `rain_radar_approaching`: rain sensor wet, rain weather condition, or rain radar inside `radar_buffer_minutes`. Check if `sensor_rain` is accidentally a cumulative daily total (`total_increasing`).
   - `lawn_surface_wet` / `dew_spread_low`: moisture score `>= moisture_threshold` or dew spread below threshold.
   - `temperature_too_low` / `heat_limit_exceeded`: check `current_temperature` attribute on `heat_blocked` / `cold_blocked` (always in `°C`).
   - `sun_below_horizon`: sun is below horizon (`sun.sun` or astral fallback).
   - `growth_dormant`: `growth_index < 0.05` or daily target `< 15 min` (normal in late autumn/winter).
   - `daily_budget_completed`: `remaining_minutes_today <= 0`.
   - `wildlife_protection` / `quiet_hours`: dusk/dawn/night or quiet-hour window active.
   - `battery_low`: battery below `min_battery_level`.
2. If `mowing_permitted` is `on`:
   - Is **`switch.<name>_auto_mow`** turned **`on`**? (It defaults to `off`.)
   - Is `remaining_minutes_today >= 15`?
   - Is the mower in a `DOCKED_STATES` state (`docked`, `charging`, `idle`, `standby`)? (`paused` and `parked` are not dispatched.)
   - If `multi_cycle` is `false`, has it already mowed `>= 1.0 min` today?
   - Check **Settings → System → Logs** filtered for `mowmaster` for any edge-cut or cloud timeout warnings.

## Why is `dew_wet: true` when `dew_spread_c` looks dry?

On `binary_sensor.<name>_rain_moisture_blocked`, `dew_wet` is kept for backwards template compatibility and reflects the combined `dew_blocked` flag (`surface_wet OR dew_spread_low`). Inspect the two specific attributes introduced in `v0.2.13`:

- `surface_wet`: `true` when `moisture_score >= moisture_threshold`.
- `dew_spread_low`: `true` when `dew_spread < effective_dew_min`.

## Why do my entity IDs look different from the README?

Documentation tables use each entity's `translation_key` as a placeholder (`<domain>.<name>_<translation_key>`). Home Assistant generates the actual `entity_id` from the translated name in your configured language (plus device name / area naming settings).

## Why is a `paused` mower not recalled?

Manually pausing a mower (`state: paused`) is treated as an intentional user override, so `paused` is excluded from `MOWING_STATES` and `DOCKED_STATES`. MowMaster neither recalls nor restarts it until it leaves `paused`.

## What happens across restarts, Wi-Fi drops, and DST changes?

- **HA restarts:** `mowed_minutes_today`, `session_start_time`, `session_last_seen`, cached daily forecast, observed min/max, `auto_mow_enabled`, `edge_cut_next`, `total_runs_count`, and `internal_moisture_score` survive restarts in `.storage/mowmaster_data_<entry_id>`.
- **Mower docked during HA downtime:** The restored session closes at `session_last_seen` on the first real non-mowing state instead of counting downtime.
- **Short vs. long `unavailable` gaps:** `unavailable`/`unknown` neither start nor end a session (no extra run count, no `edge_cut_next` reset). `mowing → unavailable → docked` caps duration at `session_last_seen`. `mowing → unavailable → mowing` gaps longer than `10 min` split cleanly without counting offline time or incrementing `total_runs_count`.
- **Daylight Saving Time (DST):** All durations, cooldowns, radar deltas, and moisture intervals are computed in UTC (`_elapsed_seconds()`), avoiding PEP 495 `+60 min` / `-60 min` jumps during spring-forward and fall-back. Naive local radar timestamps across fall-back preserve `fold` monotonically.

## Why did `mowing_permitted` turn `on` when the battery is `unavailable`?

`battery_blocked` is intentionally **fail-open** when `battery_level` is `None` (`unknown`/`unavailable`), so a temporarily missing battery attribute does not permanently block mowing.

## Why did my `edge_cut_service` fall back to `lawn_mower.start_mowing`?

Common causes (each logs a clear warning):
- The configured `button.*`/`script.*`/`switch.*`/`input_boolean.*` entity was deleted, renamed, or is `unavailable`.
- A generic service (`button.press`, `switch.turn_on`, `homeassistant.turn_on`) had no valid target in `edge_cut_data`, targeted `mower_entity`, or passed `null`/non-string IDs.
- Auto-discovery cleared? Check **Configure → Runtime, Battery & Edge Cutting**.

## Enabling Debug Logging & Reporting a Bug

1. Open **Settings → Devices & services → MowMaster → ⋮ → Enable debug logging**.
2. Reproduce the issue, then disable debug logging to download the log file.
3. Open a [Bug Report](https://github.com/pphlwmarcel/MowMaster/issues/new?template=bug_report.yml) following [Reporting Issues & Feature Requests](Reporting-Issues-and-Feature-Requests.md) (remove exact coordinates, tokens, and personal details before submitting).
