# Configuration Reference

[← Back to Documentation Index](README.md)

Every Basic and Pro option available in `MowMasterConfigFlow` and `MowMasterOptionsFlow`, matching `custom_components/mowmaster/const.py` and `config_flow.py`.

## Basic Settings

Configured in initial setup (`user`) and **Configure → Basic Settings (`basic`)**.

| Option Key | Type / Domains | Range / Options | Default | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `mower_entity` | `lawn_mower` | Single entity | Required | Must be unique across all MowMaster entries. |
| `weather_entity` | `weather` | Single entity | Required | Strictly the only weather entity queried for state and `weather.get_forecasts`. |
| `lawn_area` | Number (`m²`) | `10` – `10000` (step `10`) | `250` | Net mowable area. |
| `mower_type` | Select | `chaos`, `systematic` | `chaos` | Determines default capacity (`50` vs. `120 m²/h`) and weekly cuts (`2.5` vs. `1.8`). |
| `lawn_irrigated` | Boolean | `true` / `false` | `false` | Prevents summer heat-slump growth throttling when no soil sensor is configured. |
| `configure_pro` | Boolean | `true` / `false` | `false` | Initial setup only; **not** saved into `entry.data`. |

## Local Sensors & Moisture Sources

Configured in `pro_sensors` and **Configure → Local Sensors & Moisture Sources (`sensors`)**. All fields are optional.

| Option Key | Allowed Domains | Purpose | Notes |
| :--- | :--- | :--- | :--- |
| `sensor_temp` | `sensor`, `weather` | Local outdoor temperature | Supports `°C`, `°F`, `K`; falls back to HA `temperature_unit` if unitless. |
| `sensor_humidity` | `sensor` | Local relative humidity (`%`) | Overrides weather entity humidity; clamped to `[0, 100]`. |
| `sensor_dew_point` | `sensor` | Local dew point | Used only when local temp + humidity do **not** both return valid values. Clamped to `<= current_temp`. |
| `sensor_moisture_score` | `input_number`, `sensor` | External wetness score (`pts`) | Overrides internal moisture integration; clamped to `[0, 100]`. |
| `sensor_mower_rain` | `binary_sensor` | Hardware rain sensor on mower | Treats `on`, `true`, `wet` as wet. |
| `sensor_rain` | `sensor`, `binary_sensor` | Rain rate or binary rain sensor | **Not** a cumulative daily total (`total_increasing` logs a warning). |
| `sensor_rain_radar` | `sensor` | Approaching rain radar / forecast | Supports timestamps, DWD `data` lists, precipitation amounts/rates, `%`, and countdowns. |
| `sensor_solar_diff` | `sensor` | Sun vs. shade ΔT | **Exclusive solar choice.** ΔT `°F` scaled by `× 5/9`. Also drives nocturnal cooling. |
| `sensor_solar` | `sensor` | Irradiance (`W/m²`, `kW/m²`) or illuminance (`lx`, `klx`) | **Exclusive solar choice.** Auto-converted to `W/m²`. |
| `sensor_solar_binary` | `binary_sensor`, `input_boolean` | Binary sun sensor (`on`/`off`) | **Exclusive solar choice.** Treats `on`, `true`, `sunny`, `1` as shining. |
| `sensor_wind` | `sensor` | Local wind speed | Converted to `km/h`; falls back to weather entity `wind_speed`, then `0.0`. |
| `sensor_soil` | `sensor` | Root-zone soil moisture (`%`) | Overrides `lawn_irrigated` in the soil factor calculation. |
| `sensor_battery` | `sensor` | External battery level (`%`) | Used when the mower entity does not expose a numeric `battery_level` / `battery` attribute. |

> **Exclusive solar sensor rule:** Selecting more than one of `sensor_solar_diff`, `sensor_solar`, and `sensor_solar_binary` triggers the validation error `multiple_solar_sensors`.

## Thresholds & Protection Rules

Configured in `pro_thresholds` and **Configure → Thresholds & Protection (`thresholds`)**.

| Option Key | Type / Unit | Range (step) | Default | Effect |
| :--- | :--- | :--- | :--- | :--- |
| `dew_spread_min` | Number (`°C`) | `0.5` – `6.0` (`0.1`) | `2.5` | Minimum `T - T_dew` required for dry grass (relaxes to `min(1.5, dew_spread_min)` when `moisture_score <= 0.2` and `sun_elevation > 20°`). |
| `solar_diff_threshold` | Number (`°C`) | `3.0` – `25.0` (`0.5`) | `10.0` | ΔT above which direct sunshine is considered active. |
| `min_temp` | Number (`°C`) | `4.0` – `16.0` (`0.5`) | `9.0` | Below this temperature, `cold_blocked` activates. |
| `heat_limit` | Number (`°C`) | `22.0` – `38.0` (`0.5`) | `28.0` | At or above this temperature, `heat_blocked` activates (and recalls running mowers). |
| `moisture_threshold` | Number (`pts`) | `0.5` – `30.0` (`0.5`) | `3.0` | At or above this score, `surface_wet` / `dew_blocked` activates. |
| `radar_rain_buffer` | Number (`min`) | `10` – `180` (`10`) | `60` | Lead time window for approaching rain radar blocking. |
| `wildlife_enabled` | Boolean | `true` / `false` | `true` | Enables dusk/dawn/night hedgehog protection. |
| `wildlife_sunrise_offset` | Number (`min`) | `0` – `180` (`15`) | `60` | Delay after sunrise before mowing is allowed. |
| `wildlife_sunset_offset` | Number (`min`) | `0` – `180` (`15`) | `90` | Lead time before sunset to dock the mower. |
| `quiet_hours_start` | Time | `HH:MM` / `HH:MM:SS` | `20:00` | Start of quiet hours (supports overnight wrapping). |
| `quiet_hours_end` | Time | `HH:MM` / `HH:MM:SS` | `08:00` | End of quiet hours. Equal start & end disables quiet hours. |

> **Note:** Thresholds are stored and evaluated in `°C` even on `°F` Home Assistant installations; incoming sensor and weather temperatures are automatically converted to `°C` before comparison.

## Runtime, Battery & Edge Cutting

Configured in `pro_mower` and **Configure → Runtime, Battery & Edge Cutting (`mower_management`)**.

| Option Key | Type / Unit | Range (step) | Default | Effect |
| :--- | :--- | :--- | :--- | :--- |
| `mower_capacity` | Number (`m²/h`) | `10` – `500` (`5`) | `50` (`chaos`) / `120` (`systematic`) | Not pinned in `entry.data` on new setups; auto-updates when changing `mower_type` if still equal to the old default. Custom overrides are preserved. |
| `min_battery_level` | Slider (`%`) | `20` – `100` (`5`) | `80` | Below this level, `battery_blocked` activates. Fail-open when battery is `unknown`/`unavailable`. |
| `max_run_time` | Number (`min`) | `0` – `300` (`10`) | `0` | Maximum duration per single session (`0` = unlimited until battery depletion / budget end). |
| `multi_cycle` | Boolean | `true` / `false` | `true` | Allows additional runs after recharging. When `false`, MowMaster waits until the next day once `mowed_minutes_today >= 1.0 min`. |
| `edge_cut_interval` | Number (`Starts`) | `0` – `20` (`1`) | `0` | Triggers edge cutting every Nth run (`0` = interval disabled). |
| `edge_cut_service` | Text | Service or entity ID | `""` (or discovered) | Accepts service calls (e.g. `landroid_cloud.ots`, `homeassistant.turn_on`) or direct entities (`button.*`, `input_button.*`, `script.*`, `switch.*`, `input_boolean.*`). |
| `edge_cut_data` | Text (JSON) | JSON object string | `""` | Extra service parameters merged into `call_data` (e.g. `{"bc": true}`). |

## How Clearing Sensors Works (`cleared_sensors`)

When you explicitly clear an auto-discovered sensor in `pro_sensors`, `sensors`, `pro_mower`, or `mower_management`, MowMaster records its key inside the hidden option `cleared_sensors`. That prevents auto-discovery from re-filling the sensor on reload.

- Clearing `edge_cut_service` only adds it to `cleared_sensors` if it was previously set or auto-discovered.
- Changing `mower_entity` in Options → Basic resets mower-scoped entries (`sensor_mower_rain`, `sensor_battery`, `edge_cut_service`).
- Changing `weather_entity` in Options → Basic resets weather-scoped entries (`sensor_dew_point`, `sensor_rain_radar`, `sensor_rain`, `sensor_wind`).
- Selecting a new entity removes that key from `cleared_sensors`.
