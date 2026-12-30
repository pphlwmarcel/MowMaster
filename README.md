# MowMaster 🌿🤖

[![Home Assistant Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=pphlwmarcel&repository=MowMaster&category=integration)
[![Version](https://img.shields.io/badge/version-0.2.16-blue.svg)](https://github.com/pphlwmarcel/MowMaster)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**English** | [Deutsch](README.de.md)

**The intelligent robotic lawn mower slot and growth controller for Home Assistant.**

MowMaster makes any standard robotic lawn mower smarter. Instead of fixed weekly schedules, it combines **biological turfgrass growth (GDD & location-based photoperiod)** with a **physical lawn surface moisture balance** to determine *how much* your lawn actually needs to be mowed today and *when* the right window is open (dry grass blades, no heat stress, no frost, active wildlife protection).

---

## 🌟 Highlights & Architecture

### 1. Universal & Brand-Agnostic
Controls any mower exposed through Home Assistant's `lawn_mower` platform (e.g. Worx Landroid, Dreame, Segway Navimow, Gardena, Husqvarna Automower, Ecovacs Goat, Roborock, Bosch Indego, Mammotion Luba, and more).

### 2. Simple Setup & Optional Pro Configuration
* **Basic mode:** Pick your mower (`lawn_mower.*`), weather provider (`weather.*`), lawn area ($m^2$), and navigation style (*Random* or *Systematic lanes*). MowMaster runs immediately with sensible physical defaults.
* **Pro mode (during setup or anytime via Configure):** Wire up local weather station sensors, soil moisture sensors, solar sensors (differential temperature / pyranometer / binary), rain gauges, or rain radar sensors and fine-tune every threshold.

### 3. Two-Pillar Calculation

#### 🌱 Pillar 1: Biological Growth Engine & Daily Budget
* **Growing Degree Days (GDD):** Computes daily GDD ($T_{\text{base}} = 6\,^\circ\text{C}$, $T_{\text{cap}} = 28\,^\circ\text{C}$) from weather forecasts (`weather.get_forecasts`) and observed daily min/max temperatures using a C3 cool-season turfgrass optimum curve ($16\text{–}22\,^\circ\text{C}$).
* **Worldwide Astronomical Photoperiod:** Uses Home Assistant's configured `latitude` and the day of year to calculate exact daylight hours and seasonal trend (works in both Northern and Southern hemispheres). In late autumn and winter, the daily budget drops to `0 min` automatically.
* **Fertilization & Irrigation:** Accounts for the post-fertilization growth boost (exponential decay, tapering off after 45 days) as well as soil moisture or regular summer irrigation.

#### ☀️ Pillar 2: Physical Moisture Model & Slot Finder
Grants permission (`binary_sensor.<name>_mowing_permitted`) only when all active protection rules are clear:
* **Dry grass blades:** Combined check of **dew point spread** ($T - T_{\text{dew}} \ge 2.5\,^\circ\text{C}$) and the **moisture account** (`moisture_score < 3.0 pts`).
* **Built-in moisture balance:** When no external wetness helper is configured, MowMaster continuously balances the **wetting rate** (rain, fog, nocturnal dew condensation) against the **drying rate** (vapor pressure deficit, wind speed, solar elevation, and radiation).
* **Predictive rain protection:** Stops immediately during rain and recalls the mower ahead of approaching rain fronts via a rain radar sensor (timestamp, DWD-style forecast list, countdown in minutes, precipitation in $\text{mm}$, or probability in $\%$).
* **Cold & heat protection:** Blocks mowing in cold weather ($< 9\,^\circ\text{C}$, protecting frost-prone blades) and extreme heat ($\ge 28\,^\circ\text{C}$, preventing turf stress).
* **Daylight protection:** Blocks mowing while the sun is below the horizon (the morning start emerges physically from dew spread, moisture balance, minimum temperature, and wildlife sunrise offset).
* **Wildlife protection & quiet hours:** Prevents mowing between sunset and sunrise (with configurable dawn/dusk offsets to protect hedgehogs and nocturnal wildlife) as well as during configured quiet hours. A running mower is automatically recalled when rain, heat, wildlife protection, or quiet hours begin.
* **Automatic unit normalization:** Supports `°C`/`°F`/`K` (including `°C`/`°F` temperature deltas for solar differential sensors), wind (`km/h`, `m/s`, `mph`, `kn`, `ft/s`, `Bft`), precipitation/rates (`mm`, `mm/h`, `mm/hr`, `l/m²/h`, `in`, `in/h`, `in/hr`), and solar irradiance (`W/m²`, `kW/m²`) or illuminance (`lx`/`klx`, automatically converted to `W/m²`).

### 4. Runtime, Multi-Cycle & Edge Management
* **Early recall (anti-overmowing):** Docks oversized mowers on small lawns as soon as the daily target budget or max single-session runtime is reached.
* **Multi-cycle:** Dispatches smaller mowers on larger lawns again after recharging until the daily budget is complete.
* **Automated edge cutting:** Supports fixed intervals (e.g. every 3rd run) or queuing an edge cut for the next run, including brand-specific services (such as `landroid_cloud.ots`).

---

## 📦 Installation

### Requirements
* **Home Assistant:** `2025.11.0` or newer (inline `brand/` icons render natively starting in `2026.3`; the built-in Marketplace is available starting in `2026.11`).

### Option A: Home Assistant Marketplace (Recommended)
1. Open **Settings $\rightarrow$ Marketplace**, search for **MowMaster**, click **Install** (or **Download**), and restart Home Assistant.
<!-- ha-marketplace:exclude-start -->

   [![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=pphlwmarcel&repository=MowMaster&category=integration)
<!-- ha-marketplace:exclude-end -->

### Option B: Manual Installation
1. Copy `custom_components/mowmaster` from this repository to `/config/custom_components/mowmaster` in your Home Assistant config directory.
2. Restart Home Assistant.

---

## ⚙️ Setup & Configuration

1. Go to **Settings $\rightarrow$ Devices & services $\rightarrow$ Add integration** in Home Assistant.
2. Search for **MowMaster**.
3. **Initial setup:**
   * **Lawn mower entity:** Your `lawn_mower.*`
   * **Weather provider entity:** Your `weather.*` (e.g. DWD, Met.no, OpenWeatherMap)
   * **Lawn area ($m^2$):** Net lawn area in square meters
   * **Navigation style:** *Chaos / Boundary wire* ($\approx 50\,\text{m}^2/\text{h}$) or *Systematic lanes (RTK / LiDAR / Camera)* ($\approx 120\,\text{m}^2/\text{h}$)
   * **Regular summer irrigation:** Prevents summer drought throttling of the growth index when no soil moisture sensor is configured.
   * **Configure advanced Pro settings:** Walks directly through the 3 optional expert steps (sensors, thresholds, runtime/edge cutting).
   * **Companion sensor auto-discovery:** Companion entities from your mower and weather integrations (e.g. hardware rain sensor, battery sensor, dew point, rain radar, precipitation, and wind) are detected automatically, pre-filled in Pro options, and can be overridden or cleared anytime.
   * **Flexible solar sensor input (exclusive choice):** Choose either a **differential temperature sensor (`°C` / `°F`)** (configurable direct-sun threshold, default $10\,^\circ\text{C}$), a **solar radiation / illuminance sensor ($\text{W/m}^2$ / lx)**, or a **binary sun sensor (`on`/`off`)**.
4. **Later adjustments:** Use **Configure** on the integration card to adjust any **Basic** or **Pro** setting or clear optional sensors at any time.

---

## 📊 Entities (25 Entities)

> **Note on entity IDs:** The tables below list each entity's `translation_key` as a placeholder (`<domain>.<name>_<translation_key>`). When creating entities, Home Assistant generates the actual `entity_id` from your configured language's translated name (plus your device name / naming settings, e.g. area prefix).

### Binary Sensors (`binary_sensor`)
| Entity | Description |
| :--- | :--- |
| `binary_sensor.<name>_mowing_permitted` | **Master mowing permission** (`on` = all conditions clear & mowing budget remaining). Exposes diagnostic attributes (`blocking_reasons`, `moisture_score`, `target_daily_minutes`, etc.). |
| `binary_sensor.<name>_rain_moisture_blocked` | `on` when raining, rain is approaching, the turf is wet, or dew spread is too low. |
| `binary_sensor.<name>_heat_blocked` | `on` when temperature reaches or exceeds the heat protection limit (default $28\,^\circ\text{C}$). |
| `binary_sensor.<name>_cold_blocked` | `on` when temperature is below the minimum mowing temperature (default $9\,^\circ\text{C}$). |
| `binary_sensor.<name>_wildlife_blocked` | `on` during hedgehog protection (night and dusk/dawn offsets around sunrise and sunset). |
| `binary_sensor.<name>_quiet_hours_blocked` | `on` during configured quiet hours (e.g. 20:00–08:00). |
| `binary_sensor.<name>_seasonal_time_blocked` | `on` while the sun is below the horizon (before sunrise / after sunset). |
| `binary_sensor.<name>_growth_dormant_blocked` | `on` when grass growth is dormant due to cold or short winter days. |
| `binary_sensor.<name>_battery_blocked` | `on` when the mower battery is below the configured minimum start level (fail-open when battery level is `unknown`/`unavailable`). |

### Sensors (`sensor`)
| Entity | Unit | Description |
| :--- | :---: | :--- |
| `sensor.<name>_mow_urgency` | `%` | Current mowing urgency for today (0–100%). |
| `sensor.<name>_growth_index` | `x` | Biological growth multiplier (attributes: `growing_degree_days`, `season_factor`, `daylight_hours`, `latitude`). |
| `sensor.<name>_dew_spread` | `°C` | Current dew point spread ($T - T_{\text{dew}}$). |
| `sensor.<name>_dew_point` | `°C` | Calculated (Magnus-Tetens) or locally measured dew point. |
| `sensor.<name>_moisture_score` | `pts` | Current surface moisture balance (`0` = dry, `100` = saturated). |
| `sensor.<name>_drying_rate` | `pts/h` | Current physical surface drying rate. |
| `sensor.<name>_wetting_rate` | `pts/h` | Current physical surface wetting rate from rain, fog, or dew. |
| `sensor.<name>_remaining_budget` | `min` | Remaining target mowing minutes for today. |
| `sensor.<name>_mowed_today` | `min` | Minutes already mowed today (survives HA restarts; `unavailable`/`unknown` neither start nor end a session, and sessions restored after a mower docked during downtime close automatically on the first real non-mowing state). |
| `sensor.<name>_days_since_fertilized` | `d` | Days elapsed since the last recorded fertilization. |

### Switches (`switch`)
| Entity | Description |
| :--- | :--- |
| `switch.<name>_auto_mow` | **Autonomous mowing control (default: `off`):** While `off`, MowMaster only provides sensors and recommendations. When turned `on`, it automatically dispatches the mower once permitted with `≥ 15 min` remaining budget and recalls it on rain, heat, wildlife protection, quiet hours, `max_run_time`, or once the daily budget is reached. Manually paused mowers (`paused`) are not recalled automatically. |
| `switch.<name>_edge_cut_next` | Queues an edge cut for the next start command (resets automatically after starting). |

### Buttons (`button`)
| Entity | Description |
| :--- | :--- |
| `button.<name>_mark_fertilized` | Records today as the latest fertilization date for the growth boost. |
| `button.<name>_start_mow_now` | Starts the mower immediately (honoring any queued edge cut). |
| `button.<name>_dock_mower` | Sends the mower back to the charging station immediately. |
| `button.<name>_reset_daily_budget` | Resets today's mowed minutes counter to `0`. |

---

## 🛠️ Services

MowMaster provides five services for scripts, automations, or dashboards. With multiple mowers configured, each service accepts an optional `config_entry_id` to target a single MowMaster instance (when omitted, all loaded instances are targeted):

### 1. `mowmaster.set_fertilized`
Records a fertilization date (defaults to today when `date` is omitted):
```yaml
action: mowmaster.set_fertilized
data:
  date: "2026-05-01"
```

### 2. `mowmaster.start_mowing`
Starts mowing (honoring edge-cut interval or queued edge cut):
```yaml
action: mowmaster.start_mowing
```

### 3. `mowmaster.dock_mower`
Sends the mower back to the charging station immediately:
```yaml
action: mowmaster.dock_mower
```

### 4. `mowmaster.reset_daily_budget`
Resets today's mowed minutes counter to `0`:
```yaml
action: mowmaster.reset_daily_budget
```

### 5. `mowmaster.set_moisture_score`
Calibrates the internal surface moisture account manually (e.g. `0` = bone dry, `50` = dewy/wet, `100` = saturated):
```yaml
action: mowmaster.set_moisture_score
data:
  moisture_score: 50
```

---

## 📚 Full Documentation

Detailed guides covering every setting, complete mathematical formulas with worked examples, unit conversions, auto-discovery rules, edge-cutting patterns, automation recipes, troubleshooting, and developer architecture are available in **[docs/](docs/README.md)**.

---

## 📄 License
Released under the [MIT License](LICENSE).
