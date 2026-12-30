# Reporting Issues & Feature Requests

[← Back to Documentation Index](README.md)

This guide explains exactly **which data** helps diagnose a bug or evaluate a feature request quickly — and **where to find each piece in Home Assistant**.

> **Privacy first:** Before posting on GitHub, always remove exact GPS coordinates (`latitude`/`longitude`), API keys, access tokens, serial numbers, email addresses, and personal names.

---

## Before You Open an Issue

1. Check that you are running the latest released version of MowMaster.
2. Check [Troubleshooting & FAQ](Troubleshooting-and-FAQ.md) — many common behaviors (`auto_mow` defaulting to `off`, `paused` not recalled, localized entity IDs, `dew_wet` vs. `surface_wet`) are explained there.
3. Search [existing issues](https://github.com/pphlwmarcel/MowMaster/issues) to avoid duplicates.

---

## Part 1: Filing a Bug Report

Use the **[Bug Report template](https://github.com/pphlwmarcel/MowMaster/issues/new?template=bug_report.yml)** and collect the items below.

### 1. Versions & System Context

| Field | Where to Find It in Home Assistant |
| :--- | :--- |
| **MowMaster version** | **Settings → Devices & services → MowMaster** → open the device card → **Firmware / Version** (or check the **Marketplace** entry). |
| **Home Assistant Core version** | **Settings → About** (first line under *Home Assistant*). |
| **Installation method** | Whether you installed via *Home Assistant Marketplace*, *HACS*, or manual copy into `custom_components/mowmaster`. |
| **Unit system** | **Settings → System → General → Unit system** (*Metric*, *Imperial*, or note mixed custom sensor units). |
| **Rough location / timezone** | **Settings → System → General → Time zone** (e.g. `Europe/Berlin (~50°N)` or `Pacific/Auckland (~37°S)` — **do not** paste exact coordinates!). Only needed for sunrise/sunset, photoperiod, DST, or wildlife-window bugs. |
| **Mower & weather integrations** | **Settings → Devices & services** — note which integration provides your `lawn_mower.*` and `weather.*` entities (e.g. `worxlandroid` + `dwd_weather`). |

### 2. Entity States & Attributes (YAML)

Open **Tools → States** *(named **Developer Tools → States** before Home Assistant 2026.8)*, filter for each entity below, and copy its **State** and full **Attributes** YAML block:

- **Always helpful:**
  - `binary_sensor.<name>_mowing_permitted`
  - Your `lawn_mower.*` entity (including `battery` / `battery_level`)
  - Your `weather.*` entity (including `temperature_unit` and `wind_speed_unit`)
- **Include any involved companion sensors:**
  - Keep `unit_of_measurement`, `device_class`, `state_class`, and any `data` list intact.

### 3. Extra Data by Bug Category

| Bug Area | What Else to Include | Where to Get It |
| :--- | :--- | :--- |
| **Mowing permission / dew / moisture** | `binary_sensor.<name>_rain_moisture_blocked`, `sensor.<name>_moisture_score`, `sensor.<name>_dew_spread`, `sensor.<name>_drying_rate`, `sensor.<name>_wetting_rate` | **Tools → States** |
| **Growth index / GDD / daily budget** | `sensor.<name>_growth_index` attributes **plus** the forecast response from `weather.get_forecasts` (`type: daily` and/or `hourly`) | **Tools → Actions** *(Developer Tools → Services before HA 2026.8)* → select `weather.get_forecasts`, pick your `weather.*` entity, choose `daily` or `hourly`, click **Perform action** (remove exact coordinates if present). |
| **Rain radar parsing** | Full state + attributes of your `sensor_rain_radar` entity (including `unit_of_measurement`, `sum`/`max`, and a snippet of `data` if list-based), plus your configured `radar_rain_buffer` and exact local timestamp. | **Tools → States** |
| **Temperature / unit conversions** | Raw state + `unit_of_measurement` / `temperature_unit` / `wind_speed_unit` of the sensor and weather entity. | **Tools → States** |
| **Session tracking / restarts / DST** | Exact local time (with timezone offset) of start, `unavailable` gap, restart, or docking, plus **History** chart for `lawn_mower.*` and `sensor.<name>_mowed_today`. | **History** panel in the sidebar |
| **Edge cutting** | Exact values of `edge_cut_service`, `edge_cut_data`, `edge_cut_interval`, `switch.<name>_edge_cut_next`, and the state/attributes of any target `button.*`/`script.*`/`switch.*`. | **Settings → Devices & services → MowMaster → Configure → Runtime, Battery & Edge Cutting** & **Tools → States** |
| **Auto-discovery / options flow** | List of all entities on the mower and weather devices (entity ID, `device_class`, `unit_of_measurement`, `state_class`) and which option was wrongly picked or skipped. | **Settings → Devices & services →** mower/weather device page |
| **Auto-mow recall / quiet hours / wildlife** | State of `switch.<name>_auto_mow`, configured `quiet_hours_start`/`end`, `wildlife_*` offsets, and `sun.sun` state/attributes (`elevation`, `next_rising`, `next_setting`). | **Configure → Thresholds** & **Tools → States** |
| **Services / multi-mower targeting** | The exact YAML service call you ran and how many MowMaster entries are configured. | **Tools → Actions** |

### 4. Logs & Debug Logging

1. **Standard logs:** Open **Settings → System → Logs**, filter for `mowmaster`, and copy any warnings or tracebacks (include full stack traces if present).
2. **Debug logs (for hard-to-reproduce issues):**
   - Go to **Settings → Devices & services → MowMaster**.
   - Click the **⋮** menu (top right) → **Enable debug logging**.
   - Reproduce the behavior (e.g. wait for one 5-minute refresh, press the start button, or trigger a state change).
   - Click **Disable debug logging** — Home Assistant downloads the log file automatically.
   - Open it and copy only the relevant `mowmaster` lines (check for personal data before pasting!).

### 5. Quick Privacy Checklist

Before clicking **Submit new issue**, double-check that you removed:
- Exact `latitude` / `longitude` or home address
- Passwords, API keys, bearer tokens, webhooks, or cloud account emails
- Device serial numbers or local IP addresses if not needed

---

## Part 2: Filing a Feature Request

Use the **[Feature Request template](https://github.com/pphlwmarcel/MowMaster/issues/new?template=feature_request.yml)**.

### Always Include
- **Problem / Use Case:** What goal cannot be achieved cleanly today (and how you currently work around it)?
- **Proposed Solution:** How should it behave in the UI, entities, or calculations — keeping MowMaster **brand- and weather-provider-agnostic**?

### Helpful Additional Context by Request Type

| Request Type | Exact Data to Attach |
| :--- | :--- |
| **Auto-discovery for a new mower brand** | All companion entity IDs (`binary_sensor.*`, `sensor.*`, `button.*`) plus their `device_class`, `unit_of_measurement`, and `state_class` from **Tools → States**, and note which ones should *not* be picked (e.g. reset buttons, RTK battery, rain delay flags). |
| **Support for a new rain radar / weather / solar sensor format** | Full state + YAML attributes (including `unit_of_measurement`, `state_class`, and 3–5 sample entries if `data` is a list). |
| **New edge-cut service pattern** | Exact integration service name, sample YAML call that works in **Tools → Actions**, and whether `entity_id` refers to `lawn_mower.*` or a companion entity. |
| **Calculation / protection rule change** | Concrete numbers (current input/output vs. desired output) and why it works across different mower types, hemispheres, and unit systems. |

---

## Example of a Great Bug Report Snippet

```yaml
# binary_sensor.<name>_mowing_permitted
state: "off"
attributes:
  blocking_reasons:
    - rain_radar_approaching
  dew_spread: 6.2
  moisture_score: 0.0
  remaining_minutes_today: 85

# sensor.<weather>_radar_example
state: "0"
attributes:
  unit_of_measurement: mm/h
  data:
    - datetime: "2026-06-15T14:05:00Z"
      value: 0.0
    - datetime: "2026-06-15T14:30:00Z"
      value: 0.1
```

Providing concrete state snapshots like this usually lets us reproduce and fix an issue in a single pass without extra back-and-forth.
