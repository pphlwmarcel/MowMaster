"""DataUpdateCoordinator for the MowMaster integration."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import json
import logging
import math
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_BATTERY_LEVEL,
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import sun
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
import homeassistant.util.dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import (
    CONF_CLEARED_SENSORS,
    CONF_DEW_SPREAD_MIN,
    CONF_EDGE_CUT_DATA,
    CONF_EDGE_CUT_INTERVAL,
    CONF_EDGE_CUT_SERVICE,
    CONF_HEAT_LIMIT,
    CONF_LAWN_AREA,
    CONF_LAWN_IRRIGATED,
    CONF_MAX_RUN_TIME,
    CONF_MIN_BATTERY_LEVEL,
    CONF_MIN_TEMP,
    CONF_MOISTURE_THRESHOLD,
    CONF_MOWER_CAPACITY,
    CONF_MOWER_ENTITY,
    CONF_MOWER_TYPE,
    CONF_MULTI_CYCLE,
    CONF_QUIET_HOURS_END,
    CONF_QUIET_HOURS_START,
    CONF_RADAR_RAIN_BUFFER,
    CONF_SENSOR_BATTERY,
    CONF_SENSOR_DEW_POINT,
    CONF_SENSOR_HUMIDITY,
    CONF_SENSOR_MOISTURE_SCORE,
    CONF_SENSOR_MOWER_RAIN,
    CONF_SENSOR_RAIN,
    CONF_SENSOR_RAIN_RADAR,
    CONF_SENSOR_SOIL,
    CONF_SENSOR_SOLAR,
    CONF_SENSOR_SOLAR_BINARY,
    CONF_SENSOR_SOLAR_DIFF,
    CONF_SENSOR_TEMP,
    CONF_SENSOR_WIND,
    CONF_SOLAR_DIFF_THRESHOLD,
    CONF_WEATHER_ENTITY,
    CONF_WILDLIFE_ENABLED,
    CONF_WILDLIFE_SUNRISE_OFFSET,
    CONF_WILDLIFE_SUNSET_OFFSET,
    DEFAULT_DEW_SPREAD_MIN,
    DEFAULT_HEAT_LIMIT,
    DEFAULT_LAWN_AREA,
    DEFAULT_LAWN_IRRIGATED,
    DEFAULT_MIN_BATTERY,
    DEFAULT_MIN_TEMP,
    DEFAULT_MOISTURE_THRESHOLD,
    DEFAULT_MOWER_TYPE,
    DEFAULT_QUIET_HOURS_END,
    DEFAULT_QUIET_HOURS_START,
    DEFAULT_RADAR_RAIN_BUFFER,
    DEFAULT_SOLAR_DIFF_THRESHOLD,
    DEFAULT_WILDLIFE_SUNRISE,
    DEFAULT_WILDLIFE_SUNSET,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .discovery import discover_companion_sensors
from .engine import (
    RADAR_RAIN_THRESHOLD_MM,
    MoistureStatus,
    calculate_daily_target_minutes,
    calculate_dew_point,
    calculate_drying_rate,
    calculate_fertilizer_factor,
    calculate_gdd,
    calculate_growth_index,
    calculate_soil_factor,
    calculate_wetting_rate,
    evaluate_slot,
    is_fog_condition,
    is_rain_condition,
    is_surface_dry,
)

_LOGGER = logging.getLogger(__name__)

MOWING_STATES = {"mowing", "cutting", "mow", "edgecut", "edge_cut", "edgecutting", "border_cut", "zoning"}
DOCKED_STATES = {"docked", "charging", "idle", "standby"}
UNAVAILABLE_STATES = {STATE_UNAVAILABLE, STATE_UNKNOWN, ""}


class MowMasterCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinates updates and state for MowMaster."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"MowMaster ({entry.title})",
            update_interval=timedelta(minutes=5),
        )
        self.entry = entry
        self._store = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}_{entry.entry_id}")

        # Persistent state
        self.last_fertilized_date: str | None = None
        self.mowed_minutes_today: float = 0.0
        self.last_reset_date: str = dt_util.now().date().isoformat()
        self.total_runs_count: int = 0
        self.edge_cut_next: bool = False
        self.auto_mow_enabled: bool = False
        self.internal_moisture_score: float = 0.0
        self._moisture_initialized: bool = False
        self._last_moisture_update: datetime = dt_util.now()

        # Cached forecast & daily observed temperatures
        self._cached_t_max: float | None = None
        self._cached_t_min: float | None = None
        self._cached_forecast_date: str | None = None
        self._observed_t_max: float | None = None
        self._observed_t_min: float | None = None
        self._last_forecast_fetch: datetime | None = None

        # Live session tracking & command debounce
        self._session_start_time: datetime | None = None
        self._session_last_seen: datetime | None = None
        self._session_restored: bool = False
        self._last_mower_state: str | None = None
        self._last_start_cmd_time: datetime | None = None
        self._last_dock_cmd_time: datetime | None = None
        self._pending_edge_cut_run: int | None = None
        self._pending_edge_cut_at: datetime | None = None
        self._store_loaded: bool = False
        self._warned_cumulative_rain_sensors: set[str] = set()
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._unsub_trackers: list[CALLBACK_TYPE] = []

    async def async_setup(self) -> None:
        """Load stored data, auto-discover companion sensors, and register state change listeners."""
        now = dt_util.now()
        today_str = now.date().isoformat()

        # Auto-discover companion sensors and populate options if not already set or cleared
        discovered = discover_companion_sensors(
            self.hass,
            self._get_opt(CONF_MOWER_ENTITY),
            self._get_opt(CONF_WEATHER_ENTITY),
        )
        if discovered:
            current_opts = dict(self.entry.options)
            cleared = list(current_opts.get(CONF_CLEARED_SENSORS, []))
            updated_opts = False
            for k, v in discovered.items():
                if k not in current_opts and k not in cleared:
                    current_opts[k] = v
                    updated_opts = True
                elif (
                    k == CONF_SENSOR_RAIN_RADAR
                    and k not in cleared
                    and str(current_opts.get(k, "")).endswith("_radar_niederschlag_aktuell")
                    and v != current_opts.get(k)
                ):
                    current_opts[k] = v
                    updated_opts = True
            if updated_opts:
                self.hass.config_entries.async_update_entry(self.entry, options=current_opts)

        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self.last_fertilized_date = stored.get("last_fertilized_date")
            parsed_mowed = self._parse_finite_float(stored.get("mowed_minutes_today", 0.0))
            self.mowed_minutes_today = max(0.0, parsed_mowed) if parsed_mowed is not None else 0.0
            self.last_reset_date = stored.get("last_reset_date", today_str)
            parsed_runs = self._parse_finite_float(stored.get("total_runs_count", 0))
            self.total_runs_count = max(0, int(parsed_runs)) if parsed_runs is not None else 0
            self.edge_cut_next = bool(stored.get("edge_cut_next", False))
            self.auto_mow_enabled = bool(stored.get("auto_mow_enabled", False))
            self._moisture_initialized = bool(stored.get("moisture_initialized", False))
            if "internal_moisture_score" in stored:
                parsed_moist = self._parse_finite_float(stored["internal_moisture_score"])
                if parsed_moist is not None:
                    self.internal_moisture_score = max(0.0, min(100.0, parsed_moist))
                else:
                    self.internal_moisture_score = 0.0
                    self._moisture_initialized = False

            raw_lmu = stored.get("last_moisture_update")
            if isinstance(raw_lmu, str):
                parsed_lmu = self._ensure_aware(dt_util.parse_datetime(raw_lmu), now)
                if parsed_lmu and self._elapsed_seconds(parsed_lmu, now) >= 0:
                    self._last_moisture_update = parsed_lmu

            parsed_obs_max = self._parse_finite_float(stored.get("observed_t_max"))
            if parsed_obs_max is not None:
                self._observed_t_max = parsed_obs_max
            parsed_obs_min = self._parse_finite_float(stored.get("observed_t_min"))
            if parsed_obs_min is not None:
                self._observed_t_min = parsed_obs_min

            if stored.get("cached_forecast_date") == today_str:
                parsed_c_max = self._parse_finite_float(stored.get("cached_t_max"))
                parsed_c_min = self._parse_finite_float(stored.get("cached_t_min"))
                if parsed_c_max is not None:
                    self._cached_t_max = parsed_c_max
                if parsed_c_min is not None:
                    self._cached_t_min = parsed_c_min
                self._cached_forecast_date = today_str

            raw_sess = stored.get("session_start_time")
            if isinstance(raw_sess, str):
                parsed_sess = self._ensure_aware(dt_util.parse_datetime(raw_sess), now)
                if (
                    parsed_sess
                    and dt_util.as_local(parsed_sess).date().isoformat() == today_str
                    and self._elapsed_seconds(parsed_sess, now) >= 0
                ):
                    self._session_start_time = parsed_sess
                    self._session_restored = True
                    raw_seen = stored.get("session_last_seen")
                    if isinstance(raw_seen, str):
                        parsed_seen = self._ensure_aware(dt_util.parse_datetime(raw_seen), now)
                        if (
                            parsed_seen
                            and dt_util.as_local(parsed_seen).date().isoformat() == today_str
                            and self._elapsed_seconds(parsed_sess, parsed_seen) >= 0
                            and self._elapsed_seconds(parsed_seen, now) >= 0
                        ):
                            self._session_last_seen = parsed_seen
        self._store_loaded = True

        if self.last_reset_date != today_str:
            self.mowed_minutes_today = 0.0
            self._observed_t_max = None
            self._observed_t_min = None
            self._cached_t_max = None
            self._cached_t_min = None
            self._cached_forecast_date = None
            self._last_forecast_fetch = None
            self._session_start_time = None
            self._session_last_seen = None
            self._session_restored = False
            self.last_reset_date = today_str
            await self._async_save()

        mower_entity = self._get_opt(CONF_MOWER_ENTITY)
        if mower_entity:
            # Reconcile any restored session against the mower's current state
            st = self.hass.states.get(mower_entity)
            if st:
                init_val = (st.state or "").lower()
                if init_val in MOWING_STATES:
                    self._last_mower_state = init_val
                    self._session_restored = False
                    if self._session_start_time is None:
                        self._session_start_time = now
                    self._session_last_seen = now
                    await self._async_save()
                elif init_val not in UNAVAILABLE_STATES:
                    self._last_mower_state = init_val
                    if self._session_start_time is not None:
                        end_ref = self._session_last_seen or now
                        _LOGGER.info(
                            "MowMaster: Restored session closed on startup (mower state: %s).",
                            init_val,
                        )
                        self._close_session(end_ref)
                        await self._async_save()

            self._unsub_trackers.append(
                async_track_state_change_event(
                    self.hass, [mower_entity], self._handle_mower_state_change
                )
            )

        watch_list = [
            self._get_opt(CONF_WEATHER_ENTITY),
            self._get_opt(CONF_SENSOR_TEMP),
            self._get_opt(CONF_SENSOR_RAIN_RADAR),
            self._get_opt(CONF_SENSOR_RAIN),
            self._get_opt(CONF_SENSOR_MOWER_RAIN),
            self._get_opt(CONF_SENSOR_MOISTURE_SCORE),
        ]
        entities_to_watch = list(dict.fromkeys(e for e in watch_list if e))
        if entities_to_watch:
            self._unsub_trackers.append(
                async_track_state_change_event(
                    self.hass, entities_to_watch, self._handle_environment_change
                )
            )

    def _track_task(self, coro: Any) -> None:
        """Schedule and track a background task so unload can cancel pending work."""
        task = self.hass.async_create_task(coro)
        if task is not None:
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

    async def async_unload(self) -> None:
        """Unload listeners, cancel pending tasks, and save state."""
        for unsub in self._unsub_trackers:
            unsub()
        self._unsub_trackers.clear()
        pending = [t for t in self._bg_tasks if not t.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._bg_tasks.clear()
        if self._store_loaded:
            await self._async_save()

    async def _async_save(self) -> None:
        """Save state to storage."""
        mower_entity = self._get_opt(CONF_MOWER_ENTITY)
        mower_st = self.hass.states.get(mower_entity) if mower_entity else None
        if (
            self._session_start_time is not None
            and not self._session_restored
            and mower_st is not None
            and (mower_st.state or "").lower() in MOWING_STATES
        ):
            self._session_last_seen = dt_util.now()

        data = {
            "last_fertilized_date": self.last_fertilized_date,
            "mowed_minutes_today": round(self.mowed_minutes_today, 1),
            "last_reset_date": self.last_reset_date,
            "total_runs_count": self.total_runs_count,
            "edge_cut_next": self.edge_cut_next,
            "auto_mow_enabled": self.auto_mow_enabled,
            "internal_moisture_score": round(self.internal_moisture_score, 4),
            "moisture_initialized": self._moisture_initialized,
            "last_moisture_update": self._last_moisture_update.isoformat(),
            "session_start_time": (
                self._session_start_time.isoformat() if self._session_start_time else None
            ),
            "session_last_seen": (
                self._session_last_seen.isoformat() if self._session_last_seen else None
            ),
            "observed_t_max": self._observed_t_max,
            "observed_t_min": self._observed_t_min,
            "cached_t_max": self._cached_t_max,
            "cached_t_min": self._cached_t_min,
            "cached_forecast_date": self._cached_forecast_date,
        }
        await self._store.async_save(data)

    def _get_opt(self, key: str, default: Any = None) -> Any:
        """Get an option from options dict, falling back to entry data."""
        if key in self.entry.options:
            return self.entry.options[key]
        return self.entry.data.get(key, default)

    @staticmethod
    def _parse_finite_float(val: Any) -> float | None:
        """Parse a finite real float, rejecting bool, non-numeric, NaN, and inf."""
        if val is None or isinstance(val, bool):
            return None
        try:
            f_val = float(val)
        except (ValueError, TypeError):
            return None
        return f_val if math.isfinite(f_val) else None

    @staticmethod
    def _convert_wind_to_kmh(val: float, unit: str | None) -> float:
        """Normalize wind speed from m/s, mph, kn, ft/s, or Beaufort into km/h."""
        if not math.isfinite(val):
            return 0.0
        u = (unit or "").strip().lower()
        if u in ("m/s", "mps"):
            return round(val * 3.6, 1)
        if u in ("mph", "mi/h"):
            return round(val * 1.60934, 1)
        if u in ("kn", "kt", "kts", "knots"):
            return round(val * 1.852, 1)
        if u in ("ft/s", "fps"):
            return round(val * 1.09728, 1)
        if u in ("bft", "beaufort"):
            bft_kmh = (0.0, 3.0, 9.0, 16.0, 24.0, 34.0, 44.0, 56.0, 68.0, 81.0, 95.0, 110.0, 120.0)
            idx = max(0, min(12, int(round(val))))
            return bft_kmh[idx]
        return round(val, 1)

    @staticmethod
    def _convert_temp_delta_to_c(val: float, unit: str | None) -> float:
        """Normalize a temperature difference (ΔT) from °F to °C without offset shift."""
        if not math.isfinite(val):
            return 0.0
        u = (unit or "").strip().lower()
        if u in (UnitOfTemperature.FAHRENHEIT.lower(), "f", "fahrenheit"):
            return round(float(val) * 5.0 / 9.0, 2)
        return round(float(val), 2)

    @staticmethod
    def _convert_precip_to_mm(
        val: float, unit: str | None, round_result: bool = True
    ) -> float:
        """Normalize precipitation amount or rate from inches to millimeters."""
        if not math.isfinite(val):
            return 0.0
        u = (unit or "").strip().lower()
        converted = (
            float(val) * 25.4
            if u in ("in", "in/h", "in/hr", "inch", "inch/h", "inch/hr", "inches")
            else float(val)
        )
        return round(converted, 2) if round_result else converted

    @staticmethod
    def _elapsed_seconds(start: datetime, end: datetime) -> float:
        """Compute real elapsed seconds via UTC so DST transitions never skew durations."""
        return (dt_util.as_utc(end) - dt_util.as_utc(start)).total_seconds()

    @staticmethod
    def _ensure_aware(dt_obj: datetime | None, ref_now: datetime) -> datetime | None:
        """Attach reference timezone (preserving DST fold) if a parsed timestamp is naive."""
        if dt_obj is None:
            return None
        if dt_obj.tzinfo is None and ref_now.tzinfo is not None:
            return dt_obj.replace(tzinfo=ref_now.tzinfo, fold=ref_now.fold)
        return dt_obj

    @staticmethod
    def _convert_solar_to_wm2(val: float, unit: str | None) -> float:
        """Normalize solar illuminance (lx/lux/klx/klux) or kW/m² into irradiance (W/m²)."""
        if not math.isfinite(val):
            return 0.0
        u = (unit or "").strip().lower()
        if u in ("lx", "lux"):
            return round(float(val) / 120.0, 1)
        if u in ("klx", "klux"):
            return round(float(val) * 1000.0 / 120.0, 1)
        if u in ("kw/m²", "kw/m2"):
            return round(float(val) * 1000.0, 1)
        return round(float(val), 1)

    def _read_optional_float(self, entity_id: str | None) -> tuple[float | None, dict[str, Any]]:
        """Read a finite numeric entity state safely, returning (value, attributes)."""
        if not entity_id:
            return None, {}
        st = self.hass.states.get(entity_id)
        if not st or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None, {}
        return self._parse_finite_float(st.state), dict(st.attributes or {})

    def _read_rain_radar(
        self, now: datetime, radar_buffer: int
    ) -> tuple[float | None, float | None]:
        """Parse rain radar entity (timestamp, DWD data list, mm/in, %, or minutes countdown)."""
        rain_radar_sensor = self._get_opt(CONF_SENSOR_RAIN_RADAR)
        if not rain_radar_sensor:
            return None, None
        st = self.hass.states.get(rain_radar_sensor)
        if not st or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None, None

        radar_minutes: float | None = None
        radar_sum: float | None = None
        attrs = st.attributes or {}
        unit = str(attrs.get(ATTR_UNIT_OF_MEASUREMENT, "")).strip().lower()

        def _read_sum_attr() -> float | None:
            for sum_attr in ("sum", "precipitation", "rain"):
                if sum_attr in attrs and attrs[sum_attr] is not None:
                    f_attr = self._parse_finite_float(attrs[sum_attr])
                    if f_attr is not None:
                        return max(0.0, self._convert_precip_to_mm(f_attr, unit))
            return None

        parsed_time = self._ensure_aware(dt_util.parse_datetime(st.state), now)
        if parsed_time:
            diff_min = self._elapsed_seconds(now, parsed_time) / 60.0
            # Ignore stale timestamps more than 2 minutes in the past or beyond 24 h
            if -2.0 <= diff_min <= 1440.0:
                radar_minutes = max(0.1, round(diff_min, 1))
                if diff_min <= float(radar_buffer):
                    radar_sum = _read_sum_attr()
        elif isinstance(attrs.get("data"), list) and attrs.get("data"):
            # Parse DWD-style radar forecast list limited to the configured buffer.
            # Scale intensity units (mm/h, in/h) by bucket duration so rates are not summed as raw mm.
            is_rate_unit = unit in ("mm/h", "mm/hr", "l/m²/h", "l/m2/h", "in/h", "in/hr", "inch/h", "inch/hr")
            parsed_items: list[tuple[datetime, float]] = []
            prev_dt: datetime | None = None
            naive_fold = 0
            for item in attrs["data"]:
                if not isinstance(item, dict):
                    continue
                dt_raw = item.get("datetime")
                val_raw = self._parse_finite_float(item.get("value"))
                if dt_raw is None or val_raw is None:
                    continue
                f_val = max(0.0, self._convert_precip_to_mm(val_raw, unit, round_result=False))
                raw_dt = dt_util.parse_datetime(str(dt_raw))
                if raw_dt is None:
                    continue
                if raw_dt.tzinfo is None and now.tzinfo is not None:
                    p_dt = raw_dt.replace(tzinfo=now.tzinfo, fold=naive_fold)
                    if prev_dt is not None and self._elapsed_seconds(prev_dt, p_dt) < 0:
                        flipped = raw_dt.replace(tzinfo=now.tzinfo, fold=1)
                        if self._elapsed_seconds(prev_dt, flipped) >= 0:
                            naive_fold = 1
                            p_dt = flipped
                else:
                    p_dt = raw_dt
                prev_dt = p_dt
                parsed_items.append((p_dt, f_val))
            parsed_items.sort(key=lambda pair: dt_util.as_utc(pair[0]))

            default_step_h = 5.0 / 60.0
            future_sum = 0.0
            first_rain_min: float | None = None
            for idx, (p_dt, f_val) in enumerate(parsed_items):
                d_min = self._elapsed_seconds(now, p_dt) / 60.0
                in_window = (
                    (-5.0 <= d_min < float(radar_buffer))
                    if is_rate_unit
                    else (-5.0 <= d_min <= float(radar_buffer))
                )
                if in_window:
                    bucket_h = default_step_h
                    if is_rate_unit:
                        next_h = (
                            self._elapsed_seconds(p_dt, parsed_items[idx + 1][0]) / 3600.0
                            if idx + 1 < len(parsed_items)
                            else 0.0
                        )
                        prev_h = (
                            self._elapsed_seconds(parsed_items[idx - 1][0], p_dt) / 3600.0
                            if idx > 0
                            else 0.0
                        )
                        if prev_h > 0.0 and next_h > 0.0:
                            step_h = min(prev_h, next_h)
                        elif next_h > 0.0:
                            step_h = next_h
                        elif prev_h > 0.0:
                            step_h = prev_h
                        else:
                            step_h = default_step_h
                        bucket_h = min(step_h, 1.0)
                        bucket_start = max(0.0, d_min)
                        bucket_end = min(float(radar_buffer), d_min + (bucket_h * 60.0))
                        bucket_h = max(0.0, (bucket_end - bucket_start) / 60.0)
                        future_sum += f_val * bucket_h
                    else:
                        future_sum += f_val
                    if f_val > 0.0 and (not is_rate_unit or bucket_h > 0.0) and first_rain_min is None:
                        first_rain_min = max(0.1, round(d_min, 1))
            # Only report arrival time when buffer-scoped precipitation reaches the threshold,
            # preventing single trace blips from bypassing rate scaling.
            if first_rain_min is not None and future_sum >= RADAR_RAIN_THRESHOLD_MM:
                radar_minutes = first_rain_min
            radar_sum = round(future_sum, 2)
        else:
            val = self._parse_finite_float(st.state)
            if val is not None:
                if unit in (
                    "mm",
                    "l/m²",
                    "l/m2",
                    "mm/h",
                    "mm/hr",
                    "l/m²/h",
                    "l/m2/h",
                    "in",
                    "in/h",
                    "in/hr",
                    "inch",
                    "inch/h",
                    "inch/hr",
                    "inches",
                ):
                    radar_sum = max(0.0, self._convert_precip_to_mm(val, unit))
                elif unit == "%":
                    if val >= 65.0:
                        radar_sum = 0.5
                elif unit in (
                    "",
                    "min",
                    "mins",
                    "minute",
                    "minutes",
                    "s",
                    "sec",
                    "seconds",
                    "h",
                    "hr",
                    "hrs",
                    "hour",
                    "hours",
                    "std",
                    "stunde",
                    "stunden",
                ):
                    if unit in ("s", "sec", "seconds"):
                        val = val / 60.0
                    elif unit in ("h", "hr", "hrs", "hour", "hours", "std", "stunde", "stunden"):
                        val = val * 60.0
                    # Only treat positive values > 0 as a countdown; clamp tiny >0 s values above 0.0
                    if val > 0.0:
                        radar_minutes = max(0.1, round(val, 1))

        return radar_minutes, radar_sum

    @staticmethod
    def _convert_temp_to_c(val: float, unit: str | None) -> float:
        """Normalize temperature from °F, K, or °C into °C using HA TemperatureConverter."""
        u = (unit or "").strip().lower()
        if u in (UnitOfTemperature.FAHRENHEIT.lower(), "f", "fahrenheit"):
            from_unit = UnitOfTemperature.FAHRENHEIT
        elif u in (UnitOfTemperature.KELVIN.lower(), "k", "kelvin"):
            from_unit = UnitOfTemperature.KELVIN
        elif u in (UnitOfTemperature.CELSIUS.lower(), "c", "celsius"):
            from_unit = UnitOfTemperature.CELSIUS
        else:
            return round(float(val), 2)
        return round(
            TemperatureConverter.convert(float(val), from_unit, UnitOfTemperature.CELSIUS),
            2,
        )

    def _get_weather_temp_unit(self, weather_state: Any) -> str | None:
        """Return the temperature unit of a weather entity, falling back to HA config."""
        if weather_state and weather_state.attributes:
            unit = weather_state.attributes.get("temperature_unit")
            if unit:
                return str(unit)
        if hasattr(self.hass, "config") and hasattr(self.hass.config, "units"):
            return self.hass.config.units.temperature_unit
        return None

    def _close_session(self, end_time: datetime) -> None:
        """Finalize the active mowing session and add its duration to today's total."""
        if self._session_start_time is None:
            return
        duration_min = max(0.0, self._elapsed_seconds(self._session_start_time, end_time) / 60.0)
        self.mowed_minutes_today += duration_min
        _LOGGER.info(
            "MowMaster: Session finished. Duration: %.1f min. Today: %.1f min",
            duration_min,
            self.mowed_minutes_today,
        )
        self._session_start_time = None
        self._session_last_seen = None
        self._session_restored = False

    def _publish_data(self, data: dict[str, Any]) -> None:
        """Update coordinator data and notify listeners without resetting the refresh timer."""
        self.data = data
        self.async_update_listeners()

    @callback
    def _handle_mower_state_change(self, event: Event) -> None:
        """Handle real-time state changes of the robot mower."""
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if not new_state:
            return

        new_val = (new_state.state or "").lower()
        old_val = (old_state.state if old_state else "").lower()
        now = dt_util.now()

        # Ignore unavailable/unknown as the start or end of a session
        if new_val in UNAVAILABLE_STATES:
            if (
                old_val in MOWING_STATES
                and self._session_start_time is not None
                and not self._session_restored
            ):
                self._session_last_seen = now
                self._track_task(self._async_save())
            self._publish_data(self._calculate_all())
            return

        should_save = False
        if new_val in MOWING_STATES:
            self._pending_edge_cut_run = None
            self._pending_edge_cut_at = None
            if self._session_start_time is not None:
                # Split very long unavailable gaps (> 10 min) so offline time is not billed as mowing
                if (
                    old_val in UNAVAILABLE_STATES
                    and self._session_last_seen is not None
                    and self._elapsed_seconds(self._session_last_seen, now) > 600
                ):
                    self._close_session(self._session_last_seen)
                    self._session_start_time = now
                    self._session_last_seen = now
                    self._session_restored = False
                    should_save = True
                else:
                    # Session continued across restart, brief disconnect, or mowing sub-state change
                    self._session_restored = False
                    self._session_last_seen = now
            elif old_val in UNAVAILABLE_STATES or not old_val:
                # Do not count a new run or clear edge cut when transitioning from unavailable/unknown
                _LOGGER.info(
                    "MowMaster: Tracking active mowing session at %s (previous state: %s)",
                    now,
                    old_val or "none",
                )
                self._session_start_time = now
                self._session_last_seen = now
                self._session_restored = False
                should_save = True
            elif old_val not in MOWING_STATES:
                _LOGGER.info("MowMaster: Mower started mowing session at %s", now)
                self._session_start_time = now
                self._session_last_seen = now
                self._session_restored = False
                self.total_runs_count += 1
                if self.edge_cut_next:
                    self.edge_cut_next = False
                should_save = True
        elif self._session_start_time is not None:
            # Close active or restored session once mower reports a real non-mowing state.
            # When returning from unavailable/unknown (with or without HA restart), cap at last seen mowing time.
            end_ref = (
                (self._session_last_seen or now)
                if (self._session_restored or old_val in UNAVAILABLE_STATES)
                else now
            )
            if self._session_restored:
                _LOGGER.info(
                    "MowMaster: Restored session closed (mower reported %s).",
                    new_val,
                )
            self._close_session(end_ref)
            should_save = True

        self._last_mower_state = new_val
        if should_save:
            self._track_task(self._async_save())
        self._publish_data(self._calculate_all())

    @callback
    def _handle_environment_change(self, event: Event) -> None:
        """Handle real-time environmental changes (rain, radar, moisture score)."""
        data = self._calculate_all()
        self._publish_data(data)

        # Immediately recall mower if acute rain, heat, wildlife, or quiet hours occur while mowing
        if (
            self.auto_mow_enabled
            and data.get("current_mower_state") in MOWING_STATES
            and (
                data.get("rain_blocked")
                or data.get("heat_blocked")
                or data.get("wildlife_blocked")
                or data.get("quiet_hours_blocked")
            )
        ):
            self._track_task(self._async_manage_auto_mow(data))

    def _get_sun_times(self, now: datetime) -> tuple[datetime | None, datetime | None, float, bool]:
        """Get sunrise, sunset, elevation and horizon status."""
        sunrise: datetime | None = None
        sunset: datetime | None = None
        elevation: float = 10.0
        above_horizon: bool = True

        try:
            sr = sun.get_astral_event_date(self.hass, "sunrise", now.date())
            ss = sun.get_astral_event_date(self.hass, "sunset", now.date())
            if sr and ss:
                # For extreme UTC offsets (e.g. NZ/Eastern AU), sunrise/sunset for the same UTC
                # date can invert across midnight; align to the local solar day containing `now`.
                if sr > ss:
                    if now <= ss:
                        sr = sun.get_astral_event_date(
                            self.hass, "sunrise", now.date() - timedelta(days=1)
                        )
                    else:
                        ss = sun.get_astral_event_date(
                            self.hass, "sunset", now.date() + timedelta(days=1)
                        )
                if sr and ss and sr < ss:
                    sunrise, sunset = sr, ss
        except Exception:
            pass

        sun_state = self.hass.states.get("sun.sun")
        if sun_state and (sun_state.state or "").lower() not in UNAVAILABLE_STATES:
            above_horizon = sun_state.state.lower() != "below_horizon"
            if sun_state.attributes:
                if "elevation" in sun_state.attributes:
                    parsed_elev = self._parse_finite_float(sun_state.attributes["elevation"])
                    if parsed_elev is not None:
                        elevation = parsed_elev
                if not sunrise and "next_rising" in sun_state.attributes:
                    sunrise = self._ensure_aware(
                        dt_util.parse_datetime(str(sun_state.attributes["next_rising"])), now
                    )
                if not sunset and "next_setting" in sun_state.attributes:
                    sunset = self._ensure_aware(
                        dt_util.parse_datetime(str(sun_state.attributes["next_setting"])), now
                    )
                if sunrise and sunset and sunrise >= sunset:
                    sunrise, sunset = None, None
        elif sunrise and sunset:
            above_horizon = sunrise <= now <= sunset
            elevation = 10.0 if above_horizon else -10.0

        return sunrise, sunset, elevation, above_horizon

    async def _async_fetch_forecast(self, weather_entity: str | None) -> None:
        """Fetch daily or hourly max/min forecast from the configured weather entity."""
        if not weather_entity:
            return
        now = dt_util.now()
        today_str = now.date().isoformat()
        if (
            self._cached_forecast_date == today_str
            and self._last_forecast_fetch
            and self._elapsed_seconds(self._last_forecast_fetch, now) < 1800
            and self._cached_t_max is not None
        ):
            return

        st = self.hass.states.get(weather_entity)
        if not st or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return

        # Try daily forecast first, then hourly fallback
        for fc_type in ("daily", "hourly"):
            try:
                res = await self.hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"entity_id": weather_entity, "type": fc_type},
                    blocking=True,
                    return_response=True,
                )
                if isinstance(res, dict) and weather_entity in res:
                    fc_list = res[weather_entity].get("forecast")
                    if isinstance(fc_list, list) and len(fc_list) > 0:
                        weather_unit = self._get_weather_temp_unit(st)
                        if fc_type == "daily":
                            selected: dict[str, Any] | None = None
                            has_any_dates = False
                            all_utc_midnight = all(
                                not isinstance(it, dict)
                                or not it.get("datetime")
                                or str(it["datetime"]).endswith(("T00:00:00Z", "T00:00:00+00:00"))
                                for it in fc_list
                            )
                            for item in fc_list:
                                if not isinstance(item, dict):
                                    continue
                                if self._parse_finite_float(item.get("temperature")) is None:
                                    continue
                                item_date: str | None = None
                                raw_dt = item.get("datetime")
                                if raw_dt:
                                    raw_dt_str = str(raw_dt)
                                    if all_utc_midnight:
                                        try:
                                            item_date = date.fromisoformat(raw_dt_str[:10]).isoformat()
                                        except ValueError:
                                            item_date = None
                                    else:
                                        item_dt = self._ensure_aware(
                                            dt_util.parse_datetime(raw_dt_str), now
                                        )
                                        if item_dt:
                                            item_date = dt_util.as_local(item_dt).date().isoformat()
                                        else:
                                            try:
                                                item_date = date.fromisoformat(raw_dt_str[:10]).isoformat()
                                            except ValueError:
                                                item_date = None
                                if item_date is not None:
                                    has_any_dates = True
                                    if item_date == today_str:
                                        selected = item
                                        break
                            if selected is None and not has_any_dates and isinstance(fc_list[0], dict):
                                selected = fc_list[0]
                            sel_temp = (
                                self._parse_finite_float(selected.get("temperature"))
                                if selected
                                else None
                            )
                            if selected and sel_temp is not None:
                                self._cached_t_max = self._convert_temp_to_c(sel_temp, weather_unit)
                                low = self._parse_finite_float(selected.get("templow"))
                                self._cached_t_min = (
                                    self._convert_temp_to_c(low, weather_unit)
                                    if low is not None
                                    else self._cached_t_max - 6.0
                                )
                                self._cached_forecast_date = today_str
                                self._last_forecast_fetch = now
                                return
                        else:
                            today_temps: list[float] = []
                            has_any_dates = False
                            for item in fc_list:
                                if not isinstance(item, dict):
                                    continue
                                item_temp = self._parse_finite_float(item.get("temperature"))
                                if item_temp is None:
                                    continue
                                item_date = None
                                raw_dt = item.get("datetime")
                                if raw_dt:
                                    raw_dt_str = str(raw_dt)
                                    item_dt = self._ensure_aware(
                                        dt_util.parse_datetime(raw_dt_str), now
                                    )
                                    if item_dt:
                                        item_date = dt_util.as_local(item_dt).date().isoformat()
                                        has_any_dates = True
                                if item_date == today_str:
                                    today_temps.append(
                                        self._convert_temp_to_c(item_temp, weather_unit)
                                    )
                            temps = today_temps
                            if not temps and not has_any_dates:
                                for item in fc_list[:24]:
                                    if not isinstance(item, dict):
                                        continue
                                    item_temp = self._parse_finite_float(item.get("temperature"))
                                    if item_temp is not None:
                                        temps.append(
                                            self._convert_temp_to_c(item_temp, weather_unit)
                                        )
                            if temps:
                                self._cached_t_max = max(temps)
                                self._cached_t_min = min(temps)
                                self._cached_forecast_date = today_str
                                self._last_forecast_fetch = now
                                return
            except Exception as err:
                _LOGGER.debug("Could not get %s forecast from %s: %s", fc_type, weather_entity, err)

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch updated data and execute autonomous decision checks."""
        now = dt_util.now()
        today_str = now.date().isoformat()
        if self.last_reset_date != today_str:
            if self._session_start_time:
                mower_entity = self._get_opt(CONF_MOWER_ENTITY)
                mower_st = self.hass.states.get(mower_entity) if mower_entity else None
                live_val = (mower_st.state or "").lower() if mower_st else ""
                if live_val in MOWING_STATES and not self._session_restored:
                    self._session_start_time = now
                    self._session_last_seen = now
                else:
                    self._session_start_time = None
                    self._session_last_seen = None
                    self._session_restored = False
            self.mowed_minutes_today = 0.0
            self._observed_t_max = None
            self._observed_t_min = None
            self._cached_t_max = None
            self._cached_t_min = None
            self._cached_forecast_date = None
            self._last_forecast_fetch = None
            self._pending_edge_cut_run = None
            self._pending_edge_cut_at = None
            self.last_reset_date = today_str
            await self._async_save()

        # Fetch latest daily forecast from weather service
        weather_entity = self._get_opt(CONF_WEATHER_ENTITY)
        await self._async_fetch_forecast(weather_entity)

        data = self._calculate_all()
        await self._async_save()
        await self._async_manage_auto_mow(data)
        return data

    def _calculate_all(self) -> dict[str, Any]:
        """Perform all mathematical, physical rate and status evaluations."""
        now = dt_util.now()

        # 0. Astronomical location (latitude & day of year)
        latitude: float = 50.0
        if hasattr(self.hass, "config") and self.hass.config.latitude is not None:
            parsed_lat = self._parse_finite_float(self.hass.config.latitude)
            if parsed_lat is not None:
                latitude = parsed_lat
        day_of_year = now.timetuple().tm_yday

        # 1. Temperature: Prioritize local temperature sensor (also handles weather.* entities)
        current_temp: float | None = None
        has_local_temp = False
        temp_sensor = self._get_opt(CONF_SENSOR_TEMP)
        raw_temp, temp_attrs = self._read_optional_float(temp_sensor)
        if raw_temp is not None:
            t_unit = temp_attrs.get(ATTR_UNIT_OF_MEASUREMENT)
            if not t_unit and hasattr(self.hass, "config") and hasattr(self.hass.config, "units"):
                t_unit = getattr(self.hass.config.units, "temperature_unit", None)
            current_temp = self._convert_temp_to_c(raw_temp, t_unit)
            has_local_temp = True
        elif temp_attrs.get(ATTR_TEMPERATURE) is not None:
            parsed_attr_temp = self._parse_finite_float(temp_attrs[ATTR_TEMPERATURE])
            if parsed_attr_temp is not None:
                t_state = self.hass.states.get(temp_sensor) if temp_sensor else None
                t_unit = self._get_weather_temp_unit(t_state)
                current_temp = self._convert_temp_to_c(parsed_attr_temp, t_unit)
                has_local_temp = True

        # 2. Weather entity reading (strictly use configured entity)
        weather_entity = self._get_opt(CONF_WEATHER_ENTITY)
        weather_state = self.hass.states.get(weather_entity) if weather_entity else None

        current_humidity: float = 70.0
        weather_cond: str = "sunny"

        if weather_state and weather_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            weather_cond = weather_state.state
            attrs = weather_state.attributes or {}
            if current_temp is None and ATTR_TEMPERATURE in attrs:
                parsed_w_temp = self._parse_finite_float(attrs[ATTR_TEMPERATURE])
                if parsed_w_temp is not None:
                    weather_unit = self._get_weather_temp_unit(weather_state)
                    current_temp = self._convert_temp_to_c(parsed_w_temp, weather_unit)
            if "humidity" in attrs:
                parsed_w_hum = self._parse_finite_float(attrs["humidity"])
                if parsed_w_hum is not None:
                    current_humidity = parsed_w_hum

        has_real_temp = current_temp is not None
        if current_temp is None:
            current_temp = 10.0

        # Track actual observed daily min and max temperatures (skip fallback value)
        if has_real_temp:
            if self._observed_t_max is None or current_temp > self._observed_t_max:
                self._observed_t_max = current_temp
            if self._observed_t_min is None or current_temp < self._observed_t_min:
                self._observed_t_min = current_temp

        # Override humidity with local sensor if configured
        hum_sensor = self._get_opt(CONF_SENSOR_HUMIDITY)
        raw_hum, _ = self._read_optional_float(hum_sensor)
        if raw_hum is not None:
            current_humidity = raw_hum
        current_humidity = max(0.0, min(100.0, current_humidity))

        # 3. Forecast & Observed T_max and T_min for biological GDD (ignore stale forecasts from previous days)
        today_str = now.date().isoformat()
        if (
            self._cached_forecast_date == today_str
            and self._cached_t_max is not None
            and self._cached_t_min is not None
        ):
            t_max = (
                max(self._cached_t_max, self._observed_t_max)
                if self._observed_t_max is not None
                else self._cached_t_max
            )
            t_min = (
                min(self._cached_t_min, self._observed_t_min)
                if self._observed_t_min is not None
                else self._cached_t_min
            )
        else:
            t_max = self._observed_t_max if self._observed_t_max is not None else current_temp
            t_min = (
                self._observed_t_min
                if self._observed_t_min is not None and self._observed_t_min < t_max
                else (current_temp - 4.0)
            )

        # 4. Dew point calculation or measurement
        dew_point: float
        dew_sensor = self._get_opt(CONF_SENSOR_DEW_POINT)
        local_temp_and_hum = has_local_temp and (raw_hum is not None)
        if dew_sensor and not local_temp_and_hum:
            raw_dew, dew_attrs = self._read_optional_float(dew_sensor)
            if raw_dew is not None:
                dew_unit = dew_attrs.get(ATTR_UNIT_OF_MEASUREMENT)
                if not dew_unit and hasattr(self.hass, "config") and hasattr(self.hass.config, "units"):
                    dew_unit = getattr(self.hass.config.units, "temperature_unit", None)
                dew_c = self._convert_temp_to_c(raw_dew, dew_unit)
                # Physical bound: dew point cannot exceed local ambient air temperature
                dew_point = min(current_temp, dew_c)
            else:
                dew_point = calculate_dew_point(current_temp, current_humidity)
        else:
            dew_point = calculate_dew_point(current_temp, current_humidity)

        dew_spread = round(max(0.0, current_temp - dew_point), 2)

        # Rain rate sensor (supports mm/h, in/h, or binary on/off)
        rain_sensor = self._get_opt(CONF_SENSOR_RAIN)
        rain_rate: float = 0.0
        if rain_sensor:
            st = self.hass.states.get(rain_sensor)
            if st and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                attrs = st.attributes or {}
                if (
                    str(attrs.get("state_class", "")).lower() == "total_increasing"
                    and rain_sensor not in self._warned_cumulative_rain_sensors
                ):
                    self._warned_cumulative_rain_sensors.add(rain_sensor)
                    _LOGGER.warning(
                        "MowMaster: '%s' reports state_class 'total_increasing'; sensor_rain expects a rain rate or binary rain sensor, not a cumulative daily total.",
                        rain_sensor,
                    )
                r_unit = attrs.get(ATTR_UNIT_OF_MEASUREMENT)
                parsed_rain = self._parse_finite_float(st.state)
                if parsed_rain is not None:
                    rain_rate = max(0.0, self._convert_precip_to_mm(parsed_rain, r_unit))
                elif st.state.lower() in ("on", "true", "wet"):
                    rain_rate = 1.0

        # Mower hardware rain sensor
        mower_rain_active = False
        mower_rain_sensor = self._get_opt(CONF_SENSOR_MOWER_RAIN)
        if mower_rain_sensor:
            st = self.hass.states.get(mower_rain_sensor)
            if st and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                mower_rain_active = st.state.lower() in ("on", "true", "wet")

        # Wind sensor (with fallback to weather entity attributes and automatic unit conversion to km/h)
        wind_sensor = self._get_opt(CONF_SENSOR_WIND)
        wind_speed: float | None = None
        raw_wind, wind_attrs = self._read_optional_float(wind_sensor)
        if raw_wind is not None:
            wind_unit = wind_attrs.get(ATTR_UNIT_OF_MEASUREMENT)
            if not wind_unit and hasattr(self.hass, "config") and hasattr(self.hass.config, "units"):
                wind_unit = getattr(self.hass.config.units, "wind_speed_unit", None)
            wind_speed = self._convert_wind_to_kmh(raw_wind, wind_unit)
        if (
            wind_speed is None
            and weather_state
            and weather_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            and weather_state.attributes
        ):
            w_attr = self._parse_finite_float(weather_state.attributes.get("wind_speed"))
            if w_attr is not None:
                w_unit = weather_state.attributes.get("wind_speed_unit")
                if not w_unit and hasattr(self.hass, "config") and hasattr(self.hass.config, "units"):
                    w_unit = getattr(self.hass.config.units, "wind_speed_unit", None)
                wind_speed = self._convert_wind_to_kmh(w_attr, w_unit)
        if wind_speed is None:
            wind_speed = 0.0
        wind_speed = max(0.0, wind_speed)

        # Solar difference (ΔT converted from °F to °C if needed)
        solar_diff_sensor = self._get_opt(CONF_SENSOR_SOLAR_DIFF)
        diff_sonne: float = 0.0
        raw_diff, diff_attrs = self._read_optional_float(solar_diff_sensor)
        if raw_diff is not None:
            diff_unit = diff_attrs.get(ATTR_UNIT_OF_MEASUREMENT)
            if not diff_unit and hasattr(self.hass, "config") and hasattr(self.hass.config, "units"):
                diff_unit = getattr(self.hass.config.units, "temperature_unit", None)
            diff_sonne = self._convert_temp_delta_to_c(raw_diff, diff_unit)

        # Solar pyranometer (W/m²) or illuminance (lx/lux, converted to W/m²)
        solar_sensor = self._get_opt(CONF_SENSOR_SOLAR)
        solar_rad: float = 0.0
        raw_solar, solar_attrs = self._read_optional_float(solar_sensor)
        if raw_solar is not None:
            solar_rad = self._convert_solar_to_wm2(
                raw_solar, solar_attrs.get(ATTR_UNIT_OF_MEASUREMENT)
            )

        # Binary sun sensor (on/off fallback)
        solar_bin_sensor = self._get_opt(CONF_SENSOR_SOLAR_BINARY)
        solar_binary_on: bool = False
        if solar_bin_sensor:
            st = self.hass.states.get(solar_bin_sensor)
            if st and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                solar_binary_on = st.state.lower() in ("on", "true", "sunny", "1")

        solar_diff_threshold = float(
            self._get_opt(CONF_SOLAR_DIFF_THRESHOLD, DEFAULT_SOLAR_DIFF_THRESHOLD)
        )

        # Rain radar sensor limited to configured lead time
        radar_buffer = int(self._get_opt(CONF_RADAR_RAIN_BUFFER, DEFAULT_RADAR_RAIN_BUFFER))
        radar_minutes, radar_sum = self._read_rain_radar(now, radar_buffer)

        # Sun astronomical position
        sunrise, sunset, elevation, above_horizon = self._get_sun_times(now)

        # 5. Biological Growth & GDD (including location-based photoperiod & irrigation)
        gdd = calculate_gdd(t_max=t_max, t_min=t_min)
        days_since_fert: int | None = None
        if self.last_fertilized_date:
            try:
                fert_d = date.fromisoformat(self.last_fertilized_date)
                days_since_fert = (now.date() - fert_d).days
            except Exception:
                pass

        soil_sensor = self._get_opt(CONF_SENSOR_SOIL)
        soil_pct, _ = self._read_optional_float(soil_sensor)

        lawn_irrigated = bool(self._get_opt(CONF_LAWN_IRRIGATED, DEFAULT_LAWN_IRRIGATED))
        fert_factor = calculate_fertilizer_factor(days_since_fert)
        soil_factor = calculate_soil_factor(
            soil_moisture_percent=soil_pct,
            lawn_irrigated=lawn_irrigated,
            gdd=gdd,
        )
        growth_index, season_factor, daylight_hours = calculate_growth_index(
            gdd=gdd,
            latitude=latitude,
            day_of_year=day_of_year,
            fertilizer_factor=fert_factor,
            soil_factor=soil_factor,
        )

        # 6. Physical Drying & Wetting Rate Model (using local daylight hours)
        drying_rate = calculate_drying_rate(
            temp_c=current_temp,
            dew_c=dew_point,
            wind_kmh=wind_speed,
            diff_sonne=diff_sonne,
            solar_rad_wm2=solar_rad,
            solar_binary_on=solar_binary_on,
            solar_diff_threshold=solar_diff_threshold,
            rain_mm=rain_rate,
            mower_wet=mower_rain_active,
            weather_condition=weather_cond,
            sun_elevation=elevation,
            sun_below_horizon=not above_horizon,
            daylight_hours=daylight_hours,
        )

        wetting_rate = calculate_wetting_rate(
            temp_c=current_temp,
            dew_c=dew_point,
            humidity_percent=current_humidity,
            wind_kmh=wind_speed,
            diff_sonne=diff_sonne,
            rain_mm=rain_rate,
            mower_wet=mower_rain_active,
            weather_condition=weather_cond,
            sun_elevation=elevation,
            has_solar_diff_sensor=(raw_diff is not None),
        )

        # Moisture score determination (external helper or internal physical integration)
        score_sensor = self._get_opt(CONF_SENSOR_MOISTURE_SCORE)
        moisture_score: float
        if score_sensor:
            raw_score, _ = self._read_optional_float(score_sensor)
            if raw_score is not None:
                clamped_score = max(0.0, min(100.0, raw_score))
                moisture_score = round(clamped_score, 1)
                self.internal_moisture_score = clamped_score
                self._moisture_initialized = True
            else:
                moisture_score = round(self.internal_moisture_score, 1)
        else:
            elapsed_sec = max(0.0, self._elapsed_seconds(self._last_moisture_update, now))
            delta_hours = min(1.0, elapsed_sec / 3600.0)
            self._last_moisture_update = now

            rain_active = (
                rain_rate > 0.0
                or mower_rain_active
                or is_rain_condition(weather_cond)
            )
            has_valid_weather = bool(
                weather_state and weather_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            )

            # Defer cold-start seeding until at least one real temp or weather state is available
            if not self._moisture_initialized and (has_real_temp or has_valid_weather):
                sun_shining = (
                    diff_sonne >= solar_diff_threshold
                    or solar_rad >= 120.0
                    or solar_binary_on
                )
                if rain_active:
                    base_seed = 75.0
                elif is_fog_condition(weather_cond) or current_humidity >= 88.0 or dew_spread < 1.5:
                    base_seed = 50.0
                elif current_humidity >= 75.0 and (elevation < 25.0 or not sun_shining):
                    base_seed = 35.0
                elif current_humidity >= 68.0:
                    base_seed = 15.0
                else:
                    base_seed = 0.0

                # Estimate residual morning dew carryover (starts drying ~2.5h after sunrise from 55.0 pts)
                dew_carryover = 0.0
                if current_temp < 20.0 and (current_humidity >= 60.0 or daylight_hours <= 12.5):
                    drying_start = (
                        sunrise + timedelta(hours=2.5)
                        if sunrise is not None
                        else now.replace(hour=9, minute=30, second=0, microsecond=0)
                    )
                    if now <= drying_start:
                        dew_carryover = 55.0
                    else:
                        end_ref = min(now, sunset) if sunset is not None else now
                        drying_hours = max(0.0, self._elapsed_seconds(drying_start, end_ref) / 3600.0)
                        eff_drying = max(drying_rate, 3.0 if sun_shining else 1.5)
                        dew_carryover = max(0.0, 55.0 - (drying_hours * eff_drying))

                self.internal_moisture_score = round(max(base_seed, dew_carryover), 4)
                self._moisture_initialized = True
                _LOGGER.info(
                    "MowMaster: Seeded initial lawn moisture score to %.1f (base=%.1f, dew_carryover=%.1f, humidity=%.0f%%, spread=%.1f°C)",
                    self.internal_moisture_score,
                    base_seed,
                    dew_carryover,
                    current_humidity,
                    dew_spread,
                )

            if self._moisture_initialized:
                if rain_active:
                    self.internal_moisture_score = max(self.internal_moisture_score, 35.0)

                delta = (wetting_rate - drying_rate) * delta_hours
                ziel_max = 100.0 if rain_active else max(self.internal_moisture_score, 55.0)
                # Keep full floating-point precision in memory so slow drying at 1 s updates does not stall
                self.internal_moisture_score = min(
                    ziel_max, max(0.0, self.internal_moisture_score + delta)
                )
            moisture_score = round(self.internal_moisture_score, 1)

        moisture_threshold = float(self._get_opt(CONF_MOISTURE_THRESHOLD, DEFAULT_MOISTURE_THRESHOLD))
        dew_spread_min = float(self._get_opt(CONF_DEW_SPREAD_MIN, DEFAULT_DEW_SPREAD_MIN))
        is_dry, _ = is_surface_dry(
            moisture_score=moisture_score,
            moisture_threshold=moisture_threshold,
            dew_spread=dew_spread,
            dew_spread_threshold=dew_spread_min,
            mower_rain_sensor=mower_rain_active,
            sun_elevation=elevation,
        )

        if rain_rate > 0.0 or mower_rain_active:
            desc = "Rain / mower sensor wet"
        elif moisture_score >= 10.0:
            desc = "Wet / high moisture balance"
        elif not is_dry:
            desc = "Drying / morning dew"
        else:
            desc = "Dry"

        moisture_status = MoistureStatus(
            dew_point=dew_point,
            dew_spread=dew_spread,
            moisture_score=moisture_score,
            is_dry=is_dry,
            state_description=desc,
            drying_rate=drying_rate,
            wetting_rate=wetting_rate,
        )

        # 7. Daily Mowing Budget
        lawn_area = float(self._get_opt(CONF_LAWN_AREA, DEFAULT_LAWN_AREA))
        mower_type = self._get_opt(CONF_MOWER_TYPE, DEFAULT_MOWER_TYPE)
        custom_cap = self._get_opt(CONF_MOWER_CAPACITY)

        target_minutes = calculate_daily_target_minutes(
            lawn_area_m2=lawn_area,
            mower_type=mower_type,
            growth_index=growth_index,
            custom_capacity_m2h=custom_cap,
        )

        # 8. Mower & Battery status
        mower_entity = self._get_opt(CONF_MOWER_ENTITY)
        mower_state = self.hass.states.get(mower_entity) if mower_entity else None
        current_mower_state = (mower_state.state or "unknown").lower() if mower_state else "unknown"

        elapsed_today = self.mowed_minutes_today
        if self._session_start_time:
            end_ref = (
                now
                if (not self._session_restored and current_mower_state in MOWING_STATES)
                else (self._session_last_seen or self._session_start_time)
            )
            ongoing_min = max(0.0, self._elapsed_seconds(self._session_start_time, end_ref) / 60.0)
            elapsed_today += ongoing_min

        remaining_minutes = max(0, int(round(target_minutes - elapsed_today)))

        battery_level: float | None = None
        batt_sensor = self._get_opt(CONF_SENSOR_BATTERY)
        if batt_sensor:
            battery_level, _ = self._read_optional_float(batt_sensor)
        elif mower_state and mower_state.attributes:
            b_val = mower_state.attributes.get(ATTR_BATTERY_LEVEL)
            if b_val is None:
                b_val = mower_state.attributes.get("battery")
            battery_level = self._parse_finite_float(b_val)

        # 9. Slot Evaluation
        min_temp = float(self._get_opt(CONF_MIN_TEMP, DEFAULT_MIN_TEMP))
        heat_limit = float(self._get_opt(CONF_HEAT_LIMIT, DEFAULT_HEAT_LIMIT))

        slot = evaluate_slot(
            now=now,
            current_temp=current_temp,
            dew_point=dew_point,
            weather_condition=weather_cond,
            moisture_score=moisture_score,
            moisture_threshold=moisture_threshold,
            rain_rate_mmh=rain_rate,
            mower_rain_sensor=mower_rain_active,
            rain_radar_minutes=radar_minutes,
            rain_radar_sum=radar_sum,
            radar_buffer_minutes=radar_buffer,
            battery_level=battery_level,
            sunrise=sunrise,
            sunset=sunset,
            sun_elevation=elevation,
            sun_above_horizon=above_horizon,
            growth_index=growth_index,
            dew_spread_threshold=dew_spread_min,
            min_temp=min_temp,
            heat_limit=heat_limit,
            wildlife_enabled=bool(self._get_opt(CONF_WILDLIFE_ENABLED, True)),
            wildlife_sunrise_offset=int(self._get_opt(CONF_WILDLIFE_SUNRISE_OFFSET, DEFAULT_WILDLIFE_SUNRISE)),
            wildlife_sunset_offset=int(self._get_opt(CONF_WILDLIFE_SUNSET_OFFSET, DEFAULT_WILDLIFE_SUNSET)),
            quiet_start=str(self._get_opt(CONF_QUIET_HOURS_START, DEFAULT_QUIET_HOURS_START)),
            quiet_end=str(self._get_opt(CONF_QUIET_HOURS_END, DEFAULT_QUIET_HOURS_END)),
            min_battery=int(self._get_opt(CONF_MIN_BATTERY_LEVEL, DEFAULT_MIN_BATTERY)),
            remaining_minutes_today=remaining_minutes,
            target_daily_minutes=target_minutes,
        )

        return {
            "mowing_permitted": slot.permitted,
            "blocking_reasons": slot.blocking_reasons,
            "rain_blocked": slot.rain_blocked,
            "dew_blocked": slot.dew_blocked,
            "surface_wet": slot.surface_wet,
            "dew_spread_low": slot.dew_spread_low,
            "heat_blocked": slot.heat_blocked,
            "cold_blocked": slot.cold_blocked,
            "wildlife_blocked": slot.wildlife_blocked,
            "quiet_hours_blocked": slot.quiet_hours_blocked,
            "battery_blocked": slot.battery_blocked,
            "seasonal_time_blocked": slot.seasonal_time_blocked,
            "growth_dormant_blocked": slot.growth_dormant_blocked,
            "urgency_score": slot.urgency_score,
            "moisture_status": moisture_status,
            "growth_index": growth_index,
            "season_factor": season_factor,
            "daylight_hours": daylight_hours,
            "latitude": latitude,
            "gdd": gdd,
            "days_since_fertilized": days_since_fert,
            "target_daily_minutes": target_minutes,
            "mowed_minutes_today": round(elapsed_today, 1),
            "remaining_minutes_today": remaining_minutes,
            "total_runs_count": self.total_runs_count,
            "edge_cut_next": self.edge_cut_next,
            "auto_mow_enabled": self.auto_mow_enabled,
            "current_mower_state": current_mower_state,
            "battery_level": battery_level,
            "temperature": current_temp,
            "humidity": current_humidity,
            "dew_point": dew_point,
            "dew_spread": dew_spread,
            "drying_rate": drying_rate,
            "wetting_rate": wetting_rate,
        }

    async def _async_manage_auto_mow(self, data: dict[str, Any]) -> None:
        """Autonomously dispatch or recall mower if auto_mow is enabled."""
        if not self.auto_mow_enabled:
            return

        mower_entity = self._get_opt(CONF_MOWER_ENTITY)
        if not mower_entity:
            return

        now = dt_util.now()
        current_state = data.get("current_mower_state", "unknown")
        is_permitted = data.get("mowing_permitted", False)
        remaining_min = data.get("remaining_minutes_today", 0)

        # Mower is active - check limits and acute weather changes
        # Only throttle recalls against a recent dock command so acute stops after a start are never dropped.
        if current_state in MOWING_STATES:
            if self._last_dock_cmd_time and self._elapsed_seconds(self._last_dock_cmd_time, now) < 45:
                return
            max_run = int(self._get_opt(CONF_MAX_RUN_TIME, 0))
            if max_run > 0 and self._session_start_time:
                ongoing_min = self._elapsed_seconds(self._session_start_time, now) / 60.0
                if ongoing_min >= max_run:
                    _LOGGER.info("MowMaster: Max session limit reached (%.1f min). Recalling.", ongoing_min)
                    self._last_dock_cmd_time = now
                    await self.async_dock_mower()
                    return

            if remaining_min <= 0:
                _LOGGER.info("MowMaster: Daily budget finished. Recalling mower to dock.")
                self._last_dock_cmd_time = now
                await self.async_dock_mower()
                return

            if (
                data.get("rain_blocked")
                or data.get("heat_blocked")
                or data.get("wildlife_blocked")
                or data.get("quiet_hours_blocked")
            ):
                _LOGGER.warning(
                    "MowMaster: Unsafe condition (%s). Calling mower home immediately.",
                    data.get("blocking_reasons"),
                )
                self._last_dock_cmd_time = now
                await self.async_dock_mower()
                return

        # Mower is docked - check if conditions are green
        elif current_state in DOCKED_STATES:
            if self._last_start_cmd_time and self._elapsed_seconds(self._last_start_cmd_time, now) < 45:
                return
            multi_cycle = bool(self._get_opt(CONF_MULTI_CYCLE, True))
            if is_permitted and remaining_min >= 15:
                if self.mowed_minutes_today < 1.0 or multi_cycle:
                    _LOGGER.info(
                        "MowMaster: Optimal slot! Remaining: %d min. Dispatching mower.",
                        remaining_min,
                    )
                    self._last_start_cmd_time = now
                    await self.async_start_mowing()

    async def async_start_mowing(self, manual: bool = False) -> None:
        """Trigger mower start, executing edge-cutting service if scheduled."""
        mower_entity = self._get_opt(CONF_MOWER_ENTITY)
        if not mower_entity:
            return

        edge_interval = int(self._get_opt(CONF_EDGE_CUT_INTERVAL, 0))
        next_run_number = self.total_runs_count + 1
        interval_edge_due = edge_interval > 0 and (next_run_number % edge_interval == 0)
        should_cut_edge = self.edge_cut_next or interval_edge_due

        now = dt_util.now()
        if (
            not manual
            and not self.edge_cut_next
            and interval_edge_due
            and self._pending_edge_cut_run == next_run_number
            and self._pending_edge_cut_at is not None
            and self._elapsed_seconds(self._pending_edge_cut_at, now) < 900
        ):
            _LOGGER.debug(
                "MowMaster: Skipping duplicate interval edge cut for run #%d while awaiting mower start.",
                next_run_number,
            )
            return

        edge_service = self._get_opt(CONF_EDGE_CUT_SERVICE)
        if should_cut_edge and edge_service and "." in str(edge_service):
            edge_str = str(edge_service).strip()
            edge_lookup = edge_str.lower()
            prefix, target_part = edge_str.split(".", 1)
            prefix_low = prefix.lower()
            raw_data = self._get_opt(CONF_EDGE_CUT_DATA)

            # Support direct entity IDs (e.g. button.mower_edge_cut, script.*, switch.*, input_boolean.*)
            target_low = target_part.lower()
            is_generic_action = target_low in ("press", "turn_on", "turn_off", "toggle")
            direct_state = (
                self.hass.states.get(edge_lookup)
                if prefix_low in ("button", "input_button", "script", "switch", "input_boolean")
                and not is_generic_action
                else None
            )
            if prefix_low in ("button", "input_button") and not is_generic_action:
                if direct_state is not None and (direct_state.state or "").lower() != STATE_UNAVAILABLE:
                    domain = prefix_low
                    svc = "press"
                    call_data: dict[str, Any] = {"entity_id": edge_lookup}
                else:
                    _LOGGER.warning(
                        "MowMaster: Configured edge-cut entity '%s' is missing or unavailable; falling back to lawn_mower.start_mowing.",
                        edge_str,
                    )
                    domain = ""
                    svc = ""
                    call_data = {}
            elif prefix_low in ("script", "switch", "input_boolean") and not is_generic_action:
                if direct_state is not None and (direct_state.state or "").lower() != STATE_UNAVAILABLE:
                    domain = prefix_low
                    svc = "turn_on"
                    call_data = {"entity_id": edge_lookup}
                else:
                    _LOGGER.warning(
                        "MowMaster: Configured edge-cut entity '%s' is missing or unavailable; falling back to lawn_mower.start_mowing.",
                        edge_str,
                    )
                    domain = ""
                    svc = ""
                    call_data = {}
            else:
                domain = prefix_low
                svc = target_low
                call_data = {"entity_id": mower_entity}
                # If user entered "button.press" without JSON entity_id, resolve companion edge button
                if domain in ("button", "input_button") and svc == "press":
                    discovered = discover_companion_sensors(self.hass, mower_entity, None)
                    if CONF_EDGE_CUT_SERVICE in discovered:
                        call_data["entity_id"] = discovered[CONF_EDGE_CUT_SERVICE]

            if domain:
                if raw_data:
                    try:
                        if isinstance(raw_data, str):
                            parsed = json.loads(raw_data)
                            if not isinstance(parsed, dict):
                                raise ValueError("edge_cut_data must be a JSON object")
                            call_data.update(parsed)
                    except Exception as err:
                        _LOGGER.warning(
                            "Could not parse edge cut service data for '%s' (%s); aborting edge cut call.",
                            edge_str,
                            err,
                        )
                        if not manual and not self.edge_cut_next and interval_edge_due:
                            self._pending_edge_cut_run = next_run_number
                            self._pending_edge_cut_at = now
                        return

                target_eid = call_data.get("entity_id")
                target_is_generic = (
                    domain in ("button", "input_button", "script", "switch", "input_boolean", "homeassistant")
                    and svc in ("press", "turn_on", "turn_off", "toggle")
                )
                mower_low = mower_entity.lower()
                invalid_target = False
                if target_is_generic:
                    if isinstance(target_eid, str):
                        t_list = [target_eid]
                    elif isinstance(target_eid, list) and target_eid:
                        t_list = target_eid
                    else:
                        t_list = []
                        invalid_target = True
                    for t_id in t_list:
                        if not isinstance(t_id, str) or not t_id.strip():
                            invalid_target = True
                            break
                        t_low = t_id.strip().lower()
                        t_state = self.hass.states.get(t_low)
                        if (
                            t_low == mower_low
                            or t_state is None
                            or (t_state.state or "").lower() == STATE_UNAVAILABLE
                        ):
                            invalid_target = True
                            break
                if target_is_generic and invalid_target:
                    _LOGGER.warning(
                        "MowMaster: No available target %s entity found for '%s'; falling back to lawn_mower.start_mowing.",
                        domain,
                        edge_str,
                    )
                else:
                    _LOGGER.info("MowMaster: Calling edge cut %s.%s with %s", domain, svc, call_data)
                    try:
                        await self.hass.services.async_call(domain, svc, call_data, blocking=True)
                    except (HomeAssistantError, vol.Invalid) as err:
                        _LOGGER.warning(
                            "MowMaster: Edge cut call %s.%s failed for %s: %s",
                            domain,
                            svc,
                            mower_entity,
                            err,
                        )
                        return
                    if interval_edge_due:
                        self._pending_edge_cut_run = next_run_number
                        self._pending_edge_cut_at = now
                    self.edge_cut_next = False
                    await self._async_save()
                    self._publish_data(self._calculate_all())
                    return

        _LOGGER.info("MowMaster: Calling lawn_mower.start_mowing for %s", mower_entity)
        try:
            await self.hass.services.async_call(
                "lawn_mower",
                "start_mowing",
                {"entity_id": mower_entity},
                blocking=True,
            )
        except (HomeAssistantError, vol.Invalid) as err:
            _LOGGER.warning("MowMaster: Failed to start mower %s: %s", mower_entity, err)

    async def async_dock_mower(self) -> None:
        """Recall mower to dock."""
        mower_entity = self._get_opt(CONF_MOWER_ENTITY)
        if not mower_entity:
            return

        _LOGGER.info("MowMaster: Calling lawn_mower.dock for %s", mower_entity)
        try:
            await self.hass.services.async_call(
                "lawn_mower",
                "dock",
                {"entity_id": mower_entity},
                blocking=True,
            )
        except (HomeAssistantError, vol.Invalid) as err:
            _LOGGER.warning("MowMaster: Failed to dock mower %s: %s", mower_entity, err)

    async def async_set_fertilized(self, d: date | None = None) -> None:
        """Record fertilization date."""
        target_d = d or dt_util.now().date()
        self.last_fertilized_date = target_d.isoformat()
        await self._async_save()
        await self.async_refresh()

    async def async_toggle_auto_mow(self, enabled: bool) -> None:
        """Enable or disable autonomous mowing switch."""
        self.auto_mow_enabled = enabled
        await self._async_save()
        await self.async_refresh()

    async def async_set_edge_cut_next(self, enabled: bool) -> None:
        """Set or clear the edge cut next run flag."""
        self.edge_cut_next = enabled
        await self._async_save()
        await self.async_refresh()

    async def async_reset_daily_budget(self) -> None:
        """Reset mowed minutes counter for today while keeping any active mowing session tracked."""
        now = dt_util.now()
        self.mowed_minutes_today = 0.0
        mower_entity = self._get_opt(CONF_MOWER_ENTITY)
        mower_st = self.hass.states.get(mower_entity) if mower_entity else None
        live_val = (mower_st.state or "").lower() if mower_st else ""
        if live_val in MOWING_STATES and not self._session_restored:
            self._session_start_time = now
            self._session_last_seen = now
        else:
            self._session_start_time = None
            self._session_last_seen = None
            self._session_restored = False
        self._pending_edge_cut_run = None
        self._pending_edge_cut_at = None
        await self._async_save()
        await self.async_refresh()

    async def async_set_moisture_score(self, score: float) -> None:
        """Manually calibrate or set the internal lawn moisture score."""
        parsed = self._parse_finite_float(score)
        if parsed is None:
            return
        self.internal_moisture_score = round(max(0.0, min(100.0, parsed)), 1)
        self._moisture_initialized = True
        self._last_moisture_update = dt_util.now()
        await self._async_save()
        await self.async_refresh()
