# Sensors, Units & Auto-Discovery

[← Back to Documentation Index](README.md)

## Supported Unit Conversions

MowMaster normalizes all inputs to `°C`, `km/h`, `mm`, and `W/m²`.

| Measurement | Accepted Units | Conversion to Internal Unit | Fallback if Unitless |
| :--- | :--- | :--- | :--- |
| **Absolute temperature** (`sensor_temp`, `sensor_dew_point`, weather & forecast) | `°C`, `C`, `°F`, `F`, `K`, `Kelvin` | `HomeAssistant TemperatureConverter` → `°C` | `hass.config.units.temperature_unit` (weather uses `temperature_unit` attribute first) |
| **Temperature delta** (`sensor_solar_diff`) | `°C`, `°F`, `F` | `°F × 5 / 9` → `°C` (no `-32` offset shift) | `hass.config.units.temperature_unit` |
| **Wind speed** (`sensor_wind`, weather `wind_speed`) | `km/h`, `m/s`/`mps`, `mph`/`mi/h`, `kn`/`kt`/`kts`/`knots`, `ft/s`/`fps`, `Bft`/`Beaufort` | `m/s × 3.6`, `mph × 1.60934`, `kn × 1.852`, `ft/s × 1.09728`, Beaufort table `0–12` → `0–120 km/h` | `hass.config.units.wind_speed_unit` |
| **Precipitation / rain rate** (`sensor_rain`, radar) | `mm`, `mm/h`, `mm/hr`, `l/m²`, `l/m2`, `l/m²/h`, `l/m2/h`, `in`, `in/h`, `in/hr`, `inch`, `inch/h`, `inch/hr`, `inches` | Inches `× 25.4` → `mm` | Treated as `mm` |
| **Solar** (`sensor_solar`) | `W/m²`, `kW/m²`/`kW/m2`, `lx`/`lux`, `klx`/`klux` | `kW/m² × 1000`, `lx / 120`, `klx × 1000 / 120` → `W/m²` | Treated as `W/m²` |
| **Radar countdown** (`sensor_rain_radar`) | `min`/`mins`/`minute`/`minutes`, `s`/`sec`/`seconds`, `h`/`hr`/`hrs`/`hour`/`hours`/`Std`/`Stunde`/`Stunden` | `s / 60`, `h × 60` → `min` (values `> 0` clamped to `>= 0.1 min`; `0` ignored) | Treated as `min` when `> 0` |

**Ignored / rejected inputs:**
- Non-finite values (`NaN`, `inf`, `-inf`), `bool`, dicts, and non-numeric strings are filtered globally.
- Unknown radar units (e.g. `d`, `km`, `m`, `mi`, `°C`, `hPa`) are ignored instead of being misinterpreted as minutes.
- Humidity and external moisture scores are clamped to `[0, 100]`; wind speed and radar amounts are clamped to `>= 0.0`.

## Rain Radar Formats

`sensor_rain_radar` handles five sensor patterns:

1. **ISO timestamp** (e.g. `next_rain`): computes lead time in minutes via UTC (disambiguating DST `fold` for naive local timestamps). Ignores timestamps more than `2 min` in the past or `> 24 h` ahead. `sum`/`precipitation`/`rain` attributes are only read when the timestamp falls inside `radar_buffer`.
2. **DWD-style `data` list** (`[{"datetime": ..., "value": ...}]`): sums strictly within `radar_rain_buffer` (`-5 min <= d_min < radar_buffer` for rate units). Rate units (`mm/h`, `in/h`, `mm/hr`, `l/m²/h`, etc.) are scaled by actual bucket duration (clipped at the buffer boundary and using `min(prev_h, next_h)` at mixed-spacing transitions, capped at `1.0 h`). Per-item values are summed **unrounded** and rounded only at the end. Arrival time `radar_minutes` is only emitted once `future_sum >= 0.2 mm`, preventing single trace blips from bypassing rate scaling.
3. **Scalar precipitation amount/rate** (`mm`, `mm/h`, `in`, `in/h`, etc.): blocks when `>= 0.2 mm`.
4. **Probability (`%`)**: blocks when `>= 65%` (synthesizes `0.5 mm`).
5. **Numeric countdown** (`min`, `s`, `h`, `Std`, or unitless): only positive values `> 0` count (many sensors report `0` for *"no rain"*).

## Critical Warning: `sensor_rain` Expects a Rate or Binary Sensor

> **Do not wire a cumulative daily rain total (`state_class: total_increasing`, e.g. `sensor.rain_today = 5.2 mm`) to `sensor_rain`.** A positive daily total stays `> 0` all day, keeping `rain_active = true` and `drying_rate = 0.0` even in full sun.

- MowMaster logs a one-time warning when `sensor_rain` reports `state_class == "total_increasing"`.
- Auto-discovery skips sensors with `state_class` of `total_increasing` / `total`, daily-rate units (`mm/d`, `in/d`, `mm/day`, `in/day`, `l/m²/d`, `l/m2/d`), and cumulative/forecast name tokens (`daily`, `today`, `heute`, `total`, `gesamt`, `tagessumme`, `tomorrow`, `morgen`, `forecast`).

## Auto-Discovery Rules (`discovery.py`)

Discovery runs during initial setup and on `async_setup()` (respecting `cleared_sensors`).

### Registry vs. Slug-Prefix Fallback
- **Entity / device registry matches always take priority.** The slug-prefix fallback (`<domain>.<slug>_*`) runs **only** when the registry returns no candidates.
- Longer sibling slugs are excluded (e.g. `lawn_mower.mow` never pulls `binary_sensor.mow_mini_rain`, and `weather.home` never pulls `sensor.home_garden_dew_point`), including disabled sibling entities from the registry.
- For multi-station weather config entries, `async_entries_for_config_entry()` filters strictly to `sensor.<weather_slug>_*`, and `shared_weather_device` is derived only from `dev_entries` (never `cfg_entries`).

### Tokenized Suffix Filtering
Exclusion keywords are checked as **exact tokens after stripping the mower/weather slug**, so names like `button.gartenhaus_kantenschnitt` (`aus`), `button.office_edge_cut` (`off`), `button.maple_edge_cut` (`map`), or `sensor.base_mower_battery` (`base`) are never falsely rejected.

| Target Option | Match Priority | Key Exclusions |
| :--- | :--- | :--- |
| `sensor_mower_rain` | `device_class: moisture` → word-boundary `regensensor`/`regen`/`rain` | `delay`, `wait`, `pause`, `enable(d)`, `disable(d)`, `fault`, `error`, `problem`, `offline`, `warning`/`warnung`, `störung`, `defekt`, `setting(s)`, `config`, `override`, `threshold`, `sensitivity`; plus `soil`, `boden`, `leak`, `leck` (even on `dc=moisture` and regex fallback). |
| `sensor_battery` | Skipped when mower exposes a finite numeric `battery_level`/`battery` attr (ignores `bool`/`dict`/`NaN`/`inf`). Otherwise: primary `dc=battery` → `%` name fallback → aux `dc=battery` (`rtk`, `base`, `dock`, `station`, `hub`, `beacon`, `remote`, `antenna`, `charger`). | `voltage`/`spannung`, `temperature`/`temperatur`, `cycle(s)`/`zyklus`/`zyklen`, `current`/`strom`, `health`, `power`, `charging`/`laden`, `status`, `state`, `error`, `wear`, `life`, `soh`, `degrad(ation)`, `capacity`, `threshold`, `zustand`, `return`, `reserve`, `target`, `limit`, `min`/`max`/`minimum`, `grenze`, `schwelle`. |
| `edge_cut_service` | `button.*` matching `kantenschnitt`/`edge_cut`/`edgecut`/`border_cut`/`bordercut` → `border` paired with `cut`/`mow`/`trim`/`schnitt`/`start`/`run` | `reset`, `disable(d)`, `stop`/`stopp`, `cancel`, `pause`, `clear`, `enable(d)`, `delete`/`loeschen`/`löschen`/`entfernen`, `erase`, `remove`, `off`/`aus`, `skip`, `abort`/`abbruch`/`abbrechen`, `calibrate`/`kalibrieren`, `map`/`mapping`/`karte`, `edit`/`bearbeiten`, `save`/`speichern`, `zuruck`/`zurück`, `deaktiv*`, `setting(s)`, `config`, `lock`/`unlock`, `check`, `test`, `update`, `wire`. |
| `sensor_dew_point` | Suffix `_taupunkt`, `_dew_point`, `_dewpoint` | `max`, `min`, `avg`/`average`/`mean`, `high`/`low`, `tomorrow`/`morgen`, `yesterday`/`gestern`, `forecast`/`prognose`. |
| `sensor_rain_radar` | `nachster_niederschlag`/`naechster_niederschlag`/`next_rain` (never overwritten by another match) → `radar` token | `probability`/`wahrscheinlichkeit`/`chance`, `update`, `last`/`letzte`, `duration`/`dauer`, `distance`/`entfernung`, `end`/`ende`, `amount`/`menge`, `range`, `radius`, `speed`, `richtung`/`direction`, `sum`/`summe`, `max`/`min`/`avg`, `intensity`/`intensitaet`/`intensität`, and non-radar units (`km`, `m`, `mi`, `ft`, `yd`, `nm`, `°`, `°c`, `°f`, `k`, `deg`, `hpa`, `mb`, wind, `mm/d`, `in/d`). |
| `sensor_rain` | Suffix `_niederschlag`, `_precipitation`, `_rain_rate` | `state_class` in `total_increasing`/`total`, daily-rate units (`mm/d`, `in/d`, `mm/day`, `in/day`, `l/m²/d`, `l/m2/d`), cumulative/forecast/probability/radar tokens. |
| `sensor_wind` | Suffix `_windgeschwindigkeit`, `_wind_speed` | `max`/`maximum`, `min`/`minimum`, `avg`/`average`/`mean`, `peak`, `gust(s)`/`boe`/`böe`/`boen`/`böen`, `mittel`, `spitze`, `durchschnitt(liche)`, `forecast`/`prognose`, `tomorrow`/`morgen`. |

## Fail-Open & Fallback Behavior

- **`battery_level = None` (`unknown`/`unavailable`):** `battery_blocked` stays `off` (fail-open; the mower's own BMS still protects the battery).
- **Missing `sun.sun`:** Uses astral `sunrise`/`sunset` (`above_horizon = sunrise <= now <= sunset`, `elevation = 10.0` daytime / `-10.0` night) so nocturnal dew condensation keeps working.
- **Unavailable `sensor_temp` / `sensor_humidity`:** If `sensor_dew_point` is configured, it is used whenever local temperature and humidity do not **both** have valid readings.
- **All temperature sources unavailable:** Uses temporary `10.0 °C` without polluting `_observed_t_max`/`_observed_t_min` or triggering cold-start moisture seeding.
