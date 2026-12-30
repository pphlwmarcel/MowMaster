# Calculation & Physical Model

[← Back to Documentation Index](README.md)

All mathematical formulas live in the pure, Home Assistant-free module `custom_components/mowmaster/engine.py`. Every calculation uses normalized SI units (`°C`, `km/h`, `mm`, `W/m²`, `%`).

---

## Pillar 1: Biological Growth Engine & Daily Budget

### 1. Growing Degree Days (`calculate_gdd`)

Uses cool-season (C3) turfgrass base temperature $T_{\text{base}} = 6\,^\circ\text{C}$ and cap $T_{\text{cap}} = 28\,^\circ\text{C}$ without artificially clamping cold nights up to $T_{\text{base}}$:

$$T_{\text{eff,max}} = \min(\max(T_{\max}, T_{\min}), 28.0)$$
$$\text{GDD} = \max\left(0, \frac{T_{\text{eff,max}} + \min(T_{\max}, T_{\min})}{2} - 6.0\right)$$

**Daily min/max inputs:**
- Forecast from `weather.get_forecasts` (daily preferred, matched to local `today_str`, with UTC-midnight handling for western time zones; hourly fallback filtered to `today_str`).
- Merged with actually observed daily extrema (`_observed_t_max` / `_observed_t_min`). The temporary `10.0 °C` fallback used when all temperature sources are unavailable is **never** written into observed bounds.
- Without a forecast: uses observed max/min (falling back to `current_temp - 4.0` when `min` isn't lower than `max` yet).

### 2. Worldwide Photoperiod & Seasonal Factor (`calculate_photoperiod`, `calculate_seasonal_growth_factor`)

Uses Cooper (1969) solar declination $\delta$ for latitude $\varphi$ (clamped to `[-89.5°, 89.5°]`) and day of year $d$:

$$\delta = 23.45^\circ \cdot \sin\left(\frac{360^\circ}{365} (d - 81)\right)$$
$$D = \frac{24}{\pi} \cdot \arccos(-\tan\varphi \cdot \tan\delta)$$

*(Clamped to `0.0 h` for polar night and `24.0 h` for polar day.)*

**Seasonal growth curve from daylight hours $D$:**

| Daylight $D$ | Base factor |
| :--- | :--- |
| `<= 8.5 h` | `0.0` |
| `8.5 – 10.0 h` | `(D - 8.5) / 1.5 × 0.15` |
| `10.0 – 12.0 h` | `0.15 + ((D - 10.0) / 2.0) × 0.65` |
| `12.0 – 14.5 h` | `0.80 + ((D - 12.0) / 2.5) × 0.45` |
| `> 14.5 h` | `min(1.35, 1.25 + (D - 14.5) × 0.05)` |

**Smooth phenological solstice modulation (no overnight step jump):**

$$\text{trend} = \cos\left(\frac{360^\circ}{365} (d - 81)\right) \cdot \text{sign}(\varphi) \cdot \min\left(1.0, \frac{|\varphi|}{23.5}\right)$$
$$\text{season\_factor} = \text{clamp}\big(\text{base} \cdot (0.975 + 0.125 \cdot \text{trend}),\ 0.0,\ 1.4\big)$$

- Spring equinox (`trend = +1`): `× 1.10`
- Solstices (`trend = 0`): `× 0.975`
- Autumn equinox (`trend = -1`): `× 0.85`
- Equator (`φ = 0°`): `trend = 0.0` year-round → constant `season_factor = 0.78` at `12.0 h` daylight.
- Southern hemisphere (`φ < 0°`): inverted sign, so peak summer occurs in Dec/Jan.

### 3. Fertilizer Factor (`calculate_fertilizer_factor`)

Exponential decay starting on fertilization day (`days_since_fertilized = 0`), active for `0` to `45` days:

$$\text{fertilizer\_factor} = 1.0 + 0.7 \cdot e^{-0.075 \cdot t}$$

- Day `0`: `1.70×`
- Day `14`: `1.24×`
- Day `28`: `1.09×`
- Day `> 45` or unset: `1.00×`

### 4. Soil Moisture / Irrigation Factor (`calculate_soil_factor`)

| Source | Condition | Factor |
| :--- | :--- | :--- |
| Soil sensor (`%`) | `< 15%` (drought dormancy) | `0.30` |
| Soil sensor (`%`) | `15 – 24.9%` (dry stress) | `0.70` |
| Soil sensor (`%`) | `25 – 75%` (optimal) | `1.15` |
| Soil sensor (`%`) | `> 75%` (saturated) | `1.00` |
| No sensor, `lawn_irrigated = true` | `GDD >= 8.0` / `< 8.0` | `1.15` / `1.00` |
| No sensor, `lawn_irrigated = false` | `GDD > 15.0` (C3 heat slump) | `max(0.65, 1.0 - (GDD - 15) × 0.04)` |

### 5. Growth Index (`calculate_growth_index`)

Above `GDD = 15.0` (~21 °C daily mean), C3 photorespiration tapers additional growth:

$$\text{GDD}_{\text{eff}} = \begin{cases} \text{GDD} & \text{if } \text{GDD} \le 15 \\ 15 + (\text{GDD} - 15) \cdot 0.35 & \text{if } \text{GDD} > 15 \end{cases}$$
$$\text{growth\_index} = \text{clamp}\left(\frac{\text{GDD}_{\text{eff}}}{10} \cdot \text{season\_factor} \cdot \text{fertilizer\_factor} \cdot \text{soil\_factor},\ 0.0,\ 3.0\right)$$

### 6. Daily Target Minutes (`calculate_daily_target_minutes`)

At `growth_index = 1.0`:
- **Chaos (`chaos`):** default `50 m²/h`, `2.5` full cuts per week.
- **Systematic (`systematic`):** default `120 m²/h`, `1.8` full cuts per week.

$$\text{target\_minutes} = \text{round}\left(\frac{(\text{area} / \text{capacity}) \cdot \text{cuts\_per\_week} \cdot 60}{7} \cdot \text{growth\_index}\right)$$

Targets `< 15 min` collapse to `0 min` (triggers `growth_dormant`). Maximum cap is `720 min/day`.

---

## Pillar 2: Physical Moisture Model & Energy Balance

### 1. Dew Point (`calculate_dew_point` — Magnus-Tetens)

With $a = 17.27$, $b = 237.7$, and relative humidity $\text{RH} \in [1, 100]$:

$$\alpha = \frac{a \cdot T}{b + T} + \ln\left(\frac{\text{RH}}{100}\right), \qquad T_{\text{dew}} = \frac{b \cdot \alpha}{a - \alpha}$$

Dew point spread is $\Delta T_{\text{dew}} = \max(0, T - T_{\text{dew}})$.

### 2. Drying Rate (`calculate_drying_rate`, `pts/h`)

Returns **`0.0`** immediately if any cutoff applies:
- Sun below horizon or `sun_elevation < 3.0°`
- Dew spread `< 1.5 °C`
- Grass blade temp `t_halm = T + min(diff_sonne, 0) <= T_dew + 0.5 °C`
- Effective temp too cold (`< 4.0 °C` with sun, `< 6.0 °C` without sun)
- Active rain (`rain_mm > 0`, `mower_wet`, or rain weather condition) or fog (`fog`, `nebel`)

Otherwise:

$$\text{base} = (\Delta T_{\text{dew}} \cdot 1.2) + (v_{\text{wind}} \cdot 0.2)$$
$$\text{temp\_boost} = \max(0, (T - 18) \cdot 1.5)$$
$$\text{elev\_factor} = \text{clamp}\left(\frac{\text{elev} - 6}{29}, 0, 1\right) \cdot 0.85 + 0.15$$

Solar contribution (priority order):
1. `diff_sonne >= solar_diff_threshold`: `min(22, 2 + ((diff_sonne - threshold) / 25) × 20)`
2. `solar_rad_wm2 >= 120`: `min(22, 2 + ((solar_rad_wm2 - 120) / 730) × 20)`
3. `solar_binary_on`: `10.0`

$$\text{drying\_rate} = (\text{base} + \text{temp\_boost} + \text{raw\_sun} \cdot \text{elev\_factor}) \cdot k_{\text{daylight}}$$

Where $k_{\text{daylight}}$ is `0.65` (`<= 10 h`), `0.85` (`<= 12 h`), or `1.0` (`> 12 h`).

### 3. Wetting Rate (`calculate_wetting_rate`, `pts/h`)

- **Rain / mower wet / rain condition:** `min(100.0, 35.0 + rain_mm × 35.0)`
- **Fog (`fog`, `nebel`):** `10.0`
- **Nocturnal dew condensation** (`elevation < 8°`, `wind < 18 km/h`):
  - If `sensor_solar_diff` has a valid reading (or `diff_sonne < 0`), uses `min(diff_sonne, 0)`.
  - Otherwise, when `elevation < 5°`, estimates radiative cooling from weather condition (`clear`/`sunny`: `-3.0 °C`, `partlycloudy`: `-2.0 °C`, other: `-1.2 °C`).
  - If `t_halm <= T_dew + 0.5` (or `RH >= 90%` and `cooling <= -1.0`), returns `clamp(4.0 + max(0.2, T_dew + 0.5 - t_halm) × 2.5, 4.0, 10.0)`.

### 4. Internal Moisture Integration

On every tick (using UTC-based elapsed time capped at `1.0 h` per step, full float precision in memory):

$$\text{score}_{\text{new}} = \text{clamp}\big(\text{score} + (\text{wetting\_rate} - \text{drying\_rate}) \cdot \Delta t_h,\ 0.0,\ \text{ceiling}\big)$$

- `ceiling` is `100.0` during active rain (with floor `35.0`), otherwise `max(score, 55.0)`.

---

## Slot Evaluation (`evaluate_slot`) & Blocking Reasons

`mowing_permitted` is `true` if and only if **`blocking_reasons` is empty**. Checks run in this order:

| Reason Key | Condition | Recall active mower? |
| :--- | :--- | :---: |
| `rain_active` | Rain condition (`rain`, `regen`, `pour`, `snow`, `hail`, `thunder`, `lightning`, `blitz`, `gewitter`), `rain_rate > 0`, or mower rain sensor wet | Yes |
| `rain_radar_approaching` | `0 < rain_radar_minutes <= radar_buffer_minutes`, **or** (when minutes is `None`) `rain_radar_sum >= 0.2 mm` | Yes |
| `lawn_surface_wet` | `moisture_score >= moisture_threshold` (`surface_wet: true`) | No |
| `dew_spread_low` | `dew_spread < effective_dew_min` (`dew_spread_low: true`; relaxes to `min(1.5, dew_spread_threshold)` when `moisture_score <= 0.2` and `sun_elevation > 20°`) | No |
| `temperature_too_low` | `current_temp < min_temp` | No |
| `heat_limit_exceeded` | `current_temp >= heat_limit` | Yes |
| `sun_below_horizon` | `not sun_above_horizon` | No |
| `growth_dormant` | `growth_index < 0.05` or `target_daily_minutes <= 0` | No (budget `0` recalls) |
| `daily_budget_completed` | Not dormant and `remaining_minutes_today <= 0` | Yes |
| `wildlife_protection` | Enabled, `sunrise < sunset`, and `now < sunrise + offset_sr` or `now > sunset - offset_ss` | Yes |
| `quiet_hours` | `now.time()` inside `[quiet_hours_start, quiet_hours_end]` (midnight wrap supported) | Yes |
| `battery_low` | `battery_level is not None` and `battery_level < min_battery` (fail-open when `None`) | No |

**Urgency score (`0 – 100%`):** When `remaining_minutes_today > 0` and not dormant:
`base = min(80, int((remaining / 120) × 50))`; adds `+30` (capped at `100`) when `permitted` is `true`.

---

## Worked Examples (Verified Against `engine.py`)

| Scenario | Lat / Day | $T_{\max}/T_{\min}$ | $T$ / RH / Wind / Sun / Elev | Daylight | GDD | Fert | Soil | Season | Growth | Target | $T_{\text{dew}}$ / Spread | Dry / Wet Rate |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Berlin Summer** (Jun 15, 250 m², `chaos`, fert 14 d ago) | `52.5°N`, `166` | `24 / 12 °C` | `22 °C`, `50%`, `10 km/h`, `ΔT=18 °C`, `48°` | `16.56 h` | `12.0` | `1.24` | `1.00` | `1.33` | `1.98` | **`212 min`** | `11.09 °C` / `10.91 °C` | `29.5` / `0.0 pts/h` |
| **Berlin Humid Morning** (Sep 20, 250 m², `chaos`, no fert) | `52.5°N`, `263` | `16 / 8 °C` | `11 °C`, `88%`, `5 km/h`, no sun, `12°` | `12.04 h` | `6.0` | `1.00` | `1.00` | `0.69` | `0.41` | **`44 min`** | `9.09 °C` / `1.91 °C` | `3.3` / `0.0 pts/h` |
| **Sydney Winter** (Jun 15, 400 m², `systematic`, irrigated) | `-33.8°S`, `166` | `17 / 8 °C` | `15 °C`, `60%`, `12 km/h`, `350 W/m²`, `30°` | `9.76 h` | `6.5` | `1.00` | `1.00` | `0.12` | `0.08` | **`0 min`** | `7.3 °C` / `7.7 °C` | `12.2` / `0.0 pts/h` |
| **Equator Year-Round** (Jun 15, 300 m², `systematic`, irrigated) | `0.0°`, `166` | `29 / 22 °C` | `25 °C`, `75%`, `8 km/h`, `400 W/m²`, `50°` | `12.0 h` | `19.0` | `1.00` | `1.15` | `0.78` | `1.47` | **`57 min`** | `20.25 °C` / `4.75 °C` | `23.4` / `0.0 pts/h` |
