# Developer Guide

[← Back to Documentation Index](README.md)

## Architecture & Module Boundaries

| File | Responsibility | Rules |
| :--- | :--- | :--- |
| `custom_components/mowmaster/engine.py` | Pure, stateless calculations (GDD, photoperiod, moisture balance, slot evaluation, shared `RAIN_CONDITIONS`/`FOG_CONDITIONS`). | Zero Home Assistant imports; all functions fail closed / stay safe on non-finite (`NaN`/`inf`) inputs. |
| `custom_components/mowmaster/discovery.py` | Companion sensor auto-discovery (`discover_companion_sensors`). | No imports from `config_flow.py` or `coordinator.py`; registry matches precede guarded slug-prefix fallback; tokenized suffix exclusions. |
| `custom_components/mowmaster/coordinator.py` | Single place for HA states, `Store` persistence, `weather.get_forecasts`, session tracking, auto-mow state machine, and service calls. | Uses `_publish_data()` in push handlers and edge-cut path; UTC `_elapsed_seconds()` for all durations; `try/except (HomeAssistantError, vol.Invalid)` on mower service calls. |
| `custom_components/mowmaster/__init__.py` | Binds coordinator to `entry.runtime_data` (`MowMasterConfigEntry`), registers/cleans up integration services (`config_entry_id` selector), removes `.storage` in `async_remove_entry()`. | `async_setup()` runs inside `try/except` so failed setups unload cleanly without leaking listeners. |
| `custom_components/mowmaster/config_flow.py` | Initial setup (`MowMasterConfigFlow`) and menu-based options (`MowMasterOptionsFlow` using `self.config_entry`, no custom `__init__`). | Do not persist `CONF_CONFIGURE_PRO`; enforce single ownership of `mower_entity` across both flows and sync `entry.unique_id` on mower switch. |
| `sensor.py`, `binary_sensor.py`, `switch.py`, `button.py` | Thin `CoordinatorEntity` wrappers. | Always `_attr_has_entity_name = True` and `_attr_translation_key`. Never change existing `unique_id` or `translation_key` without explicit user consent (breaking change). |
| `const.py` | Domain, `INTEGRATION_VERSION`, option keys, defaults, storage keys. | Keep synchronized with `manifest.json`, `README.md`, `README.de.md`, and `bug_report.yml`. |

## Data Flow

```mermaid
flowchart LR
    M["lawn_mower.* & companion entities"] --> C["coordinator.py<br/>(normalize units, filter NaN/inf)"]
    W["weather.* + weather.get_forecasts"] --> C
    S["sun.sun / astral sunrise & sunset"] --> C
    ST[".storage/mowmaster_data_<entry_id>"] <--> C
    C --> E["engine.py<br/>(GDD, photoperiod, moisture, slot)"]
    E --> C
    C -->|"_publish_data() / 5-min poll"| P["sensor / binary_sensor / switch / button"]
    C -->|"auto_mow: on (split start/dock cooldown)"| SVC["lawn_mower.start_mowing / dock<br/>or edge_cut_service"]
```

## Key Design Invariants

- **Never starve the 5-minute refresh timer:** State-change listeners and `async_start_mowing()` call `_publish_data()` (`self.data = data; self.async_update_listeners()`), **not** `async_set_updated_data()`.
- **Storage safety:** `_store_loaded` flips to `True` only after `async_load()` and **all** field parsing finish. `async_unload()` skips saving when `_store_loaded` is `False`, preventing failed loads or corrupt storage from wiping persisted history.
- **Session state machine:**
  - `unavailable`/`unknown` never start or end a session (no extra run count, no `edge_cut_next` reset).
  - `_async_save()` bumps `_session_last_seen` only while live `mower_entity` state is in `MOWING_STATES`.
  - `_session_restored` sessions close at `_session_last_seen` on the first real non-mowing state.
  - In-process `mowing → unavailable → docked` caps at `_session_last_seen`; `mowing → unavailable → mowing` gaps `> 600 s` split into two segments without bumping `total_runs_count`.
  - `ongoing_min` only advances while live state is in `MOWING_STATES` and `not _session_restored`.
- **Separate start/dock cooldowns:** `_last_start_cmd_time` and `_last_dock_cmd_time` are independent (45 s each), ensuring acute recalls after an auto-start are never swallowed.
- **UTC elapsed time:** Always use `_elapsed_seconds(start, end)` (`dt_util.as_utc(...)`) rather than naive `end - start` subtraction between aware `ZoneInfo` timestamps (PEP 495).
- **Explicit `None` checks:** Never use truthiness (`or`) on numeric readings where `0` is meaningful (e.g. `battery_level == 0`).

## Storage Schema (`.storage/mowmaster_data_<entry_id>`)

Version `1` (`STORAGE_KEY = "mowmaster_data"`):
`last_fertilized_date`, `mowed_minutes_today`, `last_reset_date`, `total_runs_count`, `edge_cut_next`, `auto_mow_enabled`, `internal_moisture_score`, `moisture_initialized`, `last_moisture_update`, `session_start_time`, `session_last_seen`, `observed_t_max`, `observed_t_min`, `cached_t_max`, `cached_t_min`, `cached_forecast_date`.

Deleted automatically when a config entry is removed (`async_remove_entry()`).

## Testing & CI

Run the full stdlib test suite (uses lightweight stubs in `tests/ha_stubs.py`, pytest-compatible, no HA runtime required):

```bash
python3 -m unittest discover -s tests -v
```

Test modules:
- `tests/test_engine.py` – pure math, hemispheres, equator, polar night, solstice smoothing, `NaN`/`inf` fail-closed guards.
- `tests/test_coordinator.py` – unit conversions, discovery collisions, service/cloud errors, DST (`Europe/Berlin` & `America/New_York`), storage failure/corruption, sessions, forecasts, refresh timer behavior, and config/options flow.
- `tests/test_metadata.py` – AST syntax, `manifest.json` key order & `categories`, version sync, `strings.json` == `en.json` == `de.json` key parity, no personal example entities, brand icon presence.

GitHub Actions workflows:
- `.github/workflows/hassfest.yml` – HA Hassfest validation (`manifest.json` keys after `domain`/`name` must stay alphabetical; `categories: ["garden_plants"]`).
- `.github/workflows/hacs.yml` – HACS/Marketplace validation (`hacs.json`: `homeassistant: "2025.11.0"`).
- `.github/workflows/security-scan.yml` – Trivy secret scan & Bandit SAST (`actions/checkout@v5`).

## Release & Adversarial Review Checklist

Before cutting any release:

1. **Synchronize version in all 5 places:**
   - `custom_components/mowmaster/manifest.json` (`version`)
   - `custom_components/mowmaster/const.py` (`INTEGRATION_VERSION`)
   - `README.md` (version badge)
   - `README.de.md` (version badge)
   - `.github/ISSUE_TEMPLATE/bug_report.yml` (`placeholder`)
2. **Translations:** keep `strings.json` byte-identical to `translations/en.json`, `services.yaml` in English, and `translations/de.json` key-synchronized.
3. **Adversarial review (never trust happy-path tests alone):**
   - Discovery collisions (sibling slugs, wrong `device_class`/units, destructive/flag names, multi-station config entries).
   - Service/cloud failures (`HomeAssistantError`, `vol.Invalid`, missing/`unavailable`/`null`/case-mismatched targets).
   - Units & sensor types (`°F`, `K`, `mph`, `kn`, `Bft`, `in`, `in/hr`, `mm/hr`, `l/m²/h`, `lx`, `klx`, `kW/m²`, `s`, `h`, `Std`, `total_increasing`, `mm/d`).
   - Geography & DST (equator `0°`, tropics, southern hemisphere, polar night, `UTC+12`, `America/New_York`, `Europe/Berlin` spring-forward & fall-back).
   - State transitions & restarts (`unavailable`/`unknown`, corrupt storage/`Infinity`/`NaN`, midnight rollover, multi-instance).
4. **Independent second review:** run a fresh reviewer pass against the files on disk before publishing, and include an English changelog with the release.
