# Getting Started

[← Back to Documentation Index](README.md)

This guide walks through setting up MowMaster cleanly, understanding sensor-only vs. autonomous mode, and what to expect during the first 24 hours.

## Basic vs. Pro Setup

During **Settings → Devices & services → Add integration → MowMaster**, you always start with five core settings:

1. **Lawn Mower Entity (`lawn_mower.*`)** – any mower exposed through Home Assistant's `lawn_mower` platform.
2. **Weather Provider Entity (`weather.*`)** – e.g. DWD, Met.no, OpenWeatherMap, or a local weather station integration.
3. **Lawn Area (`m²`)** – net mowable lawn area.
4. **Navigation Style** – *Chaos / Boundary Wire* (~50 m²/h) or *Systematic Lanes (RTK / LiDAR / Camera)* (~120 m²/h).
5. **Regular Summer Irrigation** – toggle on if you irrigate during dry summer spells (used when no soil moisture sensor is attached).

Leave **Configure Advanced Pro Settings** unchecked to finish immediately with auto-discovered companion sensors (hardware rain sensor, battery, dew point, rain radar, precipitation rate, wind speed, and edge-cut button). Check it to step directly through Sensors, Thresholds, and Runtime/Edge Cutting. Every option can also be adjusted later via **Configure** on the MowMaster integration card.

## Sensor-Only vs. Autonomous Mode (`auto_mow`)

By default, **`switch.<name>_auto_mow` starts in `off`**.

| State | Behavior |
| :--- | :--- |
| **`off` (default)** | **Sensor-only mode.** MowMaster calculates growth, moisture, daily budget, and `binary_sensor.<name>_mowing_permitted`, but sends **no** start or dock commands. Ideal for observing the model first or driving your own automations. |
| **`on`** | **Autonomous mode.** Dispatches the mower whenever `mowing_permitted` is `on` and at least `15 min` of daily budget remain (respecting `multi_cycle`). Recalls a running mower on `rain_blocked`, `heat_blocked`, `wildlife_blocked`, `quiet_hours_blocked`, `max_run_time`, or once remaining daily budget hits `0`. |

> **Note:** Manually paused mowers (`state: paused`) are intentionally **not** recalled automatically. See [Troubleshooting & FAQ](Troubleshooting-and-FAQ.md#why-is-a-paused-mower-not-recalled) for details.

## The First 24 Hours

When MowMaster starts for the first time without an external moisture helper (`sensor_moisture_score`):

- **Deferred cold-start seeding:** If both `weather.*` and `sensor_temp` are `unavailable` during Home Assistant boot, seeding waits until at least one valid reading arrives.
- **Smart initial seed:** On the first valid tick, MowMaster estimates starting moisture from rain state (`75 pts`), fog/high humidity/low dew spread (`50 pts`), moderate humidity at low sun (`35 pts`), slightly humid air (`15 pts`), or dry conditions (`0 pts`), combined with a residual morning dew carryover (up to `55 pts` when `< 20 °C`).
- **Manual calibration:** If your lawn was just watered or is noticeably drier/wetter than the initial estimate, call `mowmaster.set_moisture_score` (e.g. `0` = bone dry, `50` = dewy/wet, `100` = saturated).

## Multi-Mower Setup

You can add multiple MowMaster entries — one per `lawn_mower.*` entity:

- Each entry keeps its own isolated `.storage/mowmaster_data_<entry_id>` file, daily budget, moisture balance, and thresholds.
- Duplicate ownership of the same `lawn_mower.*` entity is blocked in both initial setup and Options → Basic.
- All five `mowmaster.*` services accept an optional `config_entry_id` to target a single instance (leaving it empty targets all loaded MowMaster instances).
- Switching `mower_entity` in Options → Basic updates `entry.unique_id`, clears stale auto-discovered mower options, and frees the previous mower to be added as its own entry.

## Next Steps

- [Configuration Reference](Configuration-Reference.md) – inspect every setting and default.
- [Sensors, Units & Discovery](Sensors-Units-and-Discovery.md) – verify what MowMaster auto-discovered.
- [Recipes & Automations](Recipes-and-Automations.md) – copy-paste automations and dashboard cards.
