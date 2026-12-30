"""Unit tests for coordinator, discovery, options flow, and service targeting."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import sys
import types
import unittest
from unittest.mock import AsyncMock

from tests.ha_stubs import DEFAULT_NOW, FakeHass, FakeServices, FakeState, install_ha_stubs, make_event

CLOCK = install_ha_stubs()

from custom_components.mowmaster import (  # noqa: E402
    _get_target_coordinators,
    async_remove_entry,
    async_unload_entry,
)
from custom_components.mowmaster.config_flow import (  # noqa: E402
    MowMasterConfigFlow,
    MowMasterOptionsFlow,
)
from custom_components.mowmaster.const import (  # noqa: E402
    CONF_CLEARED_SENSORS,
    CONF_EDGE_CUT_DATA,
    CONF_EDGE_CUT_INTERVAL,
    CONF_EDGE_CUT_SERVICE,
    CONF_LAWN_AREA,
    CONF_LAWN_IRRIGATED,
    CONF_MOWER_CAPACITY,
    CONF_MOWER_ENTITY,
    CONF_MOWER_TYPE,
    CONF_RADAR_RAIN_BUFFER,
    CONF_SENSOR_BATTERY,
    CONF_SENSOR_DEW_POINT,
    CONF_SENSOR_HUMIDITY,
    CONF_SENSOR_MOISTURE_SCORE,
    CONF_SENSOR_MOWER_RAIN,
    CONF_SENSOR_RAIN,
    CONF_SENSOR_RAIN_RADAR,
    CONF_SENSOR_SOLAR,
    CONF_SENSOR_SOLAR_DIFF,
    CONF_SENSOR_TEMP,
    CONF_SENSOR_WIND,
    CONF_WEATHER_ENTITY,
    CONF_WILDLIFE_ENABLED,
    DOMAIN,
    MOWER_TYPE_CHAOS,
    MOWER_TYPE_SYSTEMATIC,
)
from custom_components.mowmaster.coordinator import MowMasterCoordinator  # noqa: E402
from custom_components.mowmaster.discovery import discover_companion_sensors  # noqa: E402

ConfigEntry = sys.modules["homeassistant.config_entries"].ConfigEntry
ServiceValidationError = sys.modules["homeassistant.exceptions"].ServiceValidationError


def _make_coord(hass: FakeHass, options: dict | None = None, entry_id: str = "e1") -> MowMasterCoordinator:
    entry = ConfigEntry(
        entry_id=entry_id,
        title=f"MowMaster ({entry_id})",
        data={
            CONF_MOWER_ENTITY: "lawn_mower.test",
            CONF_WEATHER_ENTITY: "weather.test",
            CONF_LAWN_AREA: 250.0,
            CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
            CONF_LAWN_IRRIGATED: False,
        },
        options=options or {},
    )
    coord = MowMasterCoordinator(hass, entry)
    entry.runtime_data = coord
    hass.config_entries.add(entry)
    return coord


class TestCoordinatorAndIntegration(unittest.IsolatedAsyncioTestCase):
    """Verify unit conversions, session recovery, radar, quiet hours, options, and services."""

    def setUp(self) -> None:
        CLOCK["now"] = DEFAULT_NOW

    async def test_fahrenheit_kelvin_lux_inches_and_delta_conversions(self) -> None:
        hass = FakeHass(
            temp_unit="°F",
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState(
                    "weather.test",
                    "sunny",
                    {"temperature": 68.0, "temperature_unit": "°F", "humidity": 50},
                ),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
                "sensor.temp_f": FakeState("sensor.temp_f", "68.0", {"unit_of_measurement": "°F"}),
                "sensor.dew_f": FakeState("sensor.dew_f", "50.0", {"unit_of_measurement": "°F"}),
                "sensor.solar_lx": FakeState("sensor.solar_lx", "5000", {"unit_of_measurement": "lx"}),
                "sensor.diff_f": FakeState("sensor.diff_f", "18.0", {"unit_of_measurement": "°F"}),
                "sensor.rain_in": FakeState("sensor.rain_in", "0.1", {"unit_of_measurement": "in/h"}),
            },
            forecast_response={
                "weather.test": {"forecast": [{"temperature": 77.0, "templow": 59.0}]}
            },
        )
        c = _make_coord(
            hass,
            {
                CONF_SENSOR_TEMP: "sensor.temp_f",
                CONF_SENSOR_DEW_POINT: "sensor.dew_f",
                CONF_SENSOR_SOLAR: "sensor.solar_lx",
                CONF_SENSOR_SOLAR_DIFF: "sensor.diff_f",
            },
        )
        await c._async_fetch_forecast("weather.test")
        self.assertEqual(c._cached_t_max, 25.0)
        self.assertEqual(c._cached_t_min, 15.0)
        data = c._calculate_all()
        self.assertEqual(data["temperature"], 20.0)
        self.assertEqual(data["dew_point"], 10.0)
        self.assertEqual(data["dew_spread"], 10.0)
        self.assertFalse(data["heat_blocked"])
        self.assertEqual(c._convert_temp_to_c(293.15, "K"), 20.0)
        self.assertEqual(c._convert_temp_delta_to_c(18.0, "°F"), 10.0)
        self.assertEqual(c._convert_solar_to_wm2(5000.0, "lx"), 41.7)
        self.assertEqual(c._convert_solar_to_wm2(14400.0, "lux"), 120.0)
        self.assertEqual(c._convert_precip_to_mm(0.1, "in/h"), 2.54)

    async def test_hourly_forecast_conversion_and_no_unconfigured_fallback(self) -> None:
        hass = FakeHass(
            temp_unit="°F",
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState(
                    "weather.test",
                    "sunny",
                    {"temperature": 68.0, "temperature_unit": "°F", "humidity": 50},
                ),
                "weather.forecast_home": FakeState(
                    "weather.forecast_home",
                    "rainy",
                    {"temperature": 5.0, "temperature_unit": "°C", "humidity": 99},
                ),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            },
            forecast_response={
                "weather.test": {"forecast": [{"temperature": 59.0}, {"temperature": 77.0}]}
            },
        )
        orig = hass.services.async_call

        async def daily_fails(domain, service, data, blocking=False, return_response=False):
            if data.get("type") == "daily":
                raise RuntimeError("unsupported")
            return await orig(domain, service, data, blocking=blocking, return_response=return_response)

        hass.services.async_call = daily_fails
        c = _make_coord(hass)
        await c._async_fetch_forecast("weather.test")
        self.assertEqual((c._cached_t_max, c._cached_t_min), (25.0, 15.0))

        # Unconfigured weather.forecast_home must NOT be used when weather.test is unavailable
        hass.states._states["weather.test"] = FakeState("weather.test", "unavailable")
        data = c._calculate_all()
        self.assertFalse(data["rain_blocked"])

    async def test_invalid_weather_attrs_and_battery_zero_percent(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 0}),
                "weather.test": FakeState(
                    "weather.test",
                    "sunny",
                    {"temperature": "invalid", "humidity": "bad"},
                ),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            }
        )
        c = _make_coord(hass)
        data = c._calculate_all()
        self.assertEqual(data["battery_level"], 0.0)
        self.assertTrue(data["battery_blocked"])
        self.assertFalse(data["mowing_permitted"])

    async def test_rain_radar_respects_buffer_and_inches_and_zero_countdown(self) -> None:
        far_time = (DEFAULT_NOW + timedelta(minutes=120)).isoformat()
        near_time = (DEFAULT_NOW + timedelta(minutes=20)).isoformat()
        hass = FakeHass(
            states={
                "sensor.radar_list": FakeState(
                    "sensor.radar_list",
                    "0",
                    {
                        "unit_of_measurement": "mm",
                        "data": [{"datetime": far_time, "value": 2.0}],
                    },
                ),
                "sensor.radar_in": FakeState("sensor.radar_in", "0.02", {"unit_of_measurement": "in"}),
                "sensor.radar_zero": FakeState("sensor.radar_zero", "0", {"unit_of_measurement": "min"}),
                "sensor.radar_near": FakeState(
                    "sensor.radar_near",
                    "0",
                    {
                        "unit_of_measurement": "mm",
                        "data": [{"datetime": near_time, "value": 0.5}],
                    },
                ),
            }
        )
        c = _make_coord(hass, {CONF_SENSOR_RAIN_RADAR: "sensor.radar_list", CONF_RADAR_RAIN_BUFFER: 60})
        self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), (None, 0.0))

        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.radar_in"
        _, r_sum = c._read_rain_radar(DEFAULT_NOW, 60)
        self.assertAlmostEqual(r_sum, 0.51, places=2)

        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.radar_zero"
        self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), (None, None))

        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.radar_near"
        r_min, r_sum_near = c._read_rain_radar(DEFAULT_NOW, 60)
        self.assertEqual((r_min, r_sum_near), (20.0, 0.5))

    async def test_session_recovery_and_unavailable_transitions(self) -> None:
        t0 = DEFAULT_NOW - timedelta(minutes=30)
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "unavailable", {"battery_level": 90}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            }
        )
        c = _make_coord(hass)
        c._store.initial = {
            "last_reset_date": DEFAULT_NOW.date().isoformat(),
            "mowed_minutes_today": 10.0,
            "total_runs_count": 2,
            "edge_cut_next": True,
            "session_start_time": t0.isoformat(),
            "session_last_seen": (DEFAULT_NOW - timedelta(minutes=2)).isoformat(),
        }
        await c.async_setup()
        self.assertEqual(c._session_start_time, t0)
        self.assertTrue(c._session_restored)

        # unavailable -> mowing preserves session, run count, and queued edge cut
        c._handle_mower_state_change(make_event("unavailable", "mowing"))
        self.assertEqual(c._session_start_time, t0)
        self.assertEqual(c.total_runs_count, 2)
        self.assertTrue(c.edge_cut_next)
        self.assertFalse(c._session_restored)

        # live drop mowing -> unavailable -> mowing
        c._handle_mower_state_change(make_event("mowing", "unavailable"))
        c._handle_mower_state_change(make_event("unavailable", "mowing"))
        self.assertEqual(c.total_runs_count, 2)

        # live drop then dock credits live duration (30 min + 10 min = 40 min)
        c._handle_mower_state_change(make_event("mowing", "unknown"))
        c._handle_mower_state_change(make_event("unknown", "docked"))
        self.assertIsNone(c._session_start_time)
        self.assertAlmostEqual(c.mowed_minutes_today, 40.0, places=1)

        # Mower docked while HA was down closes using session_last_seen (not hours of downtime)
        CLOCK["now"] = DEFAULT_NOW + timedelta(hours=5)
        hass_dock = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked"),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            }
        )
        c2 = _make_coord(hass_dock, entry_id="e2")
        c2._store.initial = {
            "last_reset_date": DEFAULT_NOW.date().isoformat(),
            "mowed_minutes_today": 5.0,
            "total_runs_count": 1,
            "session_start_time": DEFAULT_NOW.isoformat(),
            "session_last_seen": (DEFAULT_NOW + timedelta(minutes=25)).isoformat(),
        }
        await c2.async_setup()
        self.assertIsNone(c2._session_start_time)
        self.assertAlmostEqual(c2.mowed_minutes_today, 30.0, places=1)

        # Unavailable at startup -> docked closes restored session
        hass_wait = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "unavailable"),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            }
        )
        c3 = _make_coord(hass_wait, entry_id="e3")
        c3._store.initial = {
            "last_reset_date": DEFAULT_NOW.date().isoformat(),
            "mowed_minutes_today": 0.0,
            "session_start_time": DEFAULT_NOW.isoformat(),
            "session_last_seen": (DEFAULT_NOW + timedelta(minutes=20)).isoformat(),
        }
        await c3.async_setup()
        c3._handle_mower_state_change(make_event("unavailable", "docked"))
        self.assertIsNone(c3._session_start_time)
        self.assertAlmostEqual(c3.mowed_minutes_today, 20.0, places=1)

    async def test_quiet_hours_recall_and_edge_cut_refresh(self) -> None:
        CLOCK["now"] = DEFAULT_NOW.replace(hour=20, minute=15)
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "mowing", {"battery_level": 90}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 10.0}),
                "button.test_edge_cut": FakeState("button.test_edge_cut", "unknown"),
            }
        )
        c = _make_coord(hass, {CONF_WILDLIFE_ENABLED: False, CONF_EDGE_CUT_SERVICE: "button.test_edge_cut"})
        c.auto_mow_enabled = True
        data = c._calculate_all()
        self.assertTrue(data["quiet_hours_blocked"])
        await c._async_manage_auto_mow(data)
        self.assertIn(("lawn_mower", "dock", {"entity_id": "lawn_mower.test"}), hass.services.calls)

        hass.services.calls.clear()
        c._last_auto_cmd_time = None
        c._handle_environment_change(make_event("20.0", "20.1", "sensor.temp"))
        await asyncio.gather(*hass.tasks)
        self.assertIn(("lawn_mower", "dock", {"entity_id": "lawn_mower.test"}), hass.services.calls)

        c.edge_cut_next = True
        await c.async_start_mowing()
        self.assertFalse(c.edge_cut_next)
        self.assertFalse(c.data["edge_cut_next"])

    async def test_stale_forecast_cleared_on_midnight_rollover(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            }
        )
        c = _make_coord(hass)
        c._cached_t_max = 32.0
        c._cached_t_min = 20.0
        c._cached_forecast_date = (DEFAULT_NOW - timedelta(days=1)).date().isoformat()
        c._last_forecast_fetch = DEFAULT_NOW
        c._observed_t_max = 15.0
        c._observed_t_min = 10.0
        # Even before midnight reset runs, _calculate_all ignores yesterday's forecast
        data_ignored = c._calculate_all()
        self.assertLess(data_ignored["gdd"], 10.0)
        # Midnight rollover clears the cached forecast explicitly
        c.last_reset_date = (DEFAULT_NOW - timedelta(days=1)).date().isoformat()
        await c._async_update_data()
        self.assertIsNone(c._cached_t_max)
        self.assertIsNone(c._cached_forecast_date)

    async def test_discovery_and_options_entity_switch_cleanup(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.old": FakeState("lawn_mower.old", "docked", {"battery_level": 80}),
                "binary_sensor.old_rain": FakeState("binary_sensor.old_rain", "off"),
                "button.old_edge_cut": FakeState("button.old_edge_cut", "unknown"),
                "weather.old_w": FakeState("weather.old_w", "sunny"),
                "sensor.old_w_dew_point": FakeState("sensor.old_w_dew_point", "10"),
            }
        )
        found = discover_companion_sensors(hass, "lawn_mower.old", "weather.old_w")
        self.assertEqual(found[CONF_SENSOR_MOWER_RAIN], "binary_sensor.old_rain")
        self.assertEqual(found[CONF_EDGE_CUT_SERVICE], "button.old_edge_cut")
        self.assertEqual(found[CONF_SENSOR_DEW_POINT], "sensor.old_w_dew_point")

        entry = ConfigEntry(
            entry_id="opt1",
            title="Test",
            data={CONF_MOWER_ENTITY: "lawn_mower.old", CONF_WEATHER_ENTITY: "weather.old_w"},
            options={
                CONF_SENSOR_MOWER_RAIN: "binary_sensor.old_rain",
                CONF_SENSOR_DEW_POINT: "sensor.manual_dew",
                CONF_CLEARED_SENSORS: [CONF_EDGE_CUT_SERVICE],
            },
        )
        flow = MowMasterOptionsFlow()
        flow.hass = hass
        flow.config_entry = entry
        result = await flow.async_step_basic(
            {
                CONF_MOWER_ENTITY: "lawn_mower.new",
                CONF_WEATHER_ENTITY: "weather.old_w",
                CONF_LAWN_AREA: 300.0,
                CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
                CONF_LAWN_IRRIGATED: False,
            }
        )
        saved = result["data"]
        self.assertNotIn(CONF_SENSOR_MOWER_RAIN, saved)
        self.assertEqual(saved[CONF_SENSOR_DEW_POINT], "sensor.manual_dew")
        self.assertNotIn(CONF_EDGE_CUT_SERVICE, saved[CONF_CLEARED_SENSORS])

    async def test_runtime_data_multi_entry_service_targeting_and_unload(self) -> None:
        hass = FakeHass()
        c1 = _make_coord(hass, entry_id="m1")
        c2 = _make_coord(hass, entry_id="m2")
        c1.async_unload = AsyncMock()
        c2.async_unload = AsyncMock()
        hass.services.async_register(DOMAIN, "start_mowing", lambda call: None)

        Call = types.SimpleNamespace
        self.assertEqual(
            [c.entry.entry_id for c in _get_target_coordinators(hass, Call(data={"config_entry_id": "m1"}))],
            ["m1"],
        )
        self.assertEqual(
            sorted(c.entry.entry_id for c in _get_target_coordinators(hass, Call(data={}))),
            ["m1", "m2"],
        )
        with self.assertRaises(ServiceValidationError):
            _get_target_coordinators(hass, Call(data={"config_entry_id": "unknown"}))

        await async_unload_entry(hass, c1.entry)
        self.assertTrue(hass.services.has_service(DOMAIN, "start_mowing"))
        c1.entry.runtime_data = None
        await async_unload_entry(hass, c2.entry)
        self.assertFalse(hass.services.has_service(DOMAIN, "start_mowing"))

    async def test_push_handlers_do_not_reset_refresh_timer(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
                "button.test_edge_cut": FakeState("button.test_edge_cut", "unknown"),
            }
        )
        c = _make_coord(hass, {CONF_EDGE_CUT_SERVICE: "button.test_edge_cut"})

        # 1. unavailable/unknown mower state
        c._handle_mower_state_change(make_event("docked", "unavailable"))
        # 2. normal mower state transition
        c._handle_mower_state_change(make_event("docked", "mowing"))
        # 3. frequent local sensor / environment update
        c._handle_environment_change(make_event("20.0", "20.1", "sensor.temp"))
        # 4. edge-cut start path
        c.edge_cut_next = True
        await c.async_start_mowing()

        self.assertEqual(c.set_updated_data_calls, 0)
        self.assertEqual(c.update_listeners_calls, 4)

    async def test_naive_radar_timestamps_and_weather_entity_as_sensor_temp(self) -> None:
        naive_near = (DEFAULT_NOW + timedelta(minutes=15)).replace(tzinfo=None).isoformat()
        hass = FakeHass(
            temp_unit="°F",
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState(
                    "weather.test",
                    "sunny",
                    {"temperature": 68.0, "temperature_unit": "°F", "humidity": 50},
                ),
                "weather.local_station": FakeState(
                    "weather.local_station",
                    "partlycloudy",
                    {"temperature": 71.6, "temperature_unit": "°F"},
                ),
                "sensor.radar_naive": FakeState("sensor.radar_naive", naive_near),
                "sensor.radar_list_naive": FakeState(
                    "sensor.radar_list_naive",
                    "0",
                    {
                        "unit_of_measurement": "mm",
                        "data": [{"datetime": naive_near, "value": 0.4}],
                    },
                ),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            },
        )
        c = _make_coord(
            hass,
            {
                CONF_SENSOR_TEMP: "weather.local_station",
                CONF_SENSOR_RAIN_RADAR: "sensor.radar_naive",
                CONF_RADAR_RAIN_BUFFER: 60,
            },
        )
        r_min, _ = c._read_rain_radar(DEFAULT_NOW, 60)
        self.assertEqual(r_min, 15.0)
        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.radar_list_naive"
        self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), (15.0, 0.4))
        data = c._calculate_all()
        self.assertEqual(data["temperature"], 22.0)

    async def test_session_last_seen_not_bumped_while_unavailable_on_save(self) -> None:
        t0 = DEFAULT_NOW - timedelta(minutes=30)
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "mowing"),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            }
        )
        c = _make_coord(hass)
        c._session_start_time = t0
        c._session_last_seen = DEFAULT_NOW - timedelta(minutes=10)
        c._last_mower_state = "mowing"
        # Mower drops to unavailable for 2 hours before shutdown save
        hass.states._states["lawn_mower.test"] = FakeState("lawn_mower.test", "unavailable")
        CLOCK["now"] = DEFAULT_NOW + timedelta(hours=2)
        await c._async_save()
        self.assertEqual(c._session_last_seen, DEFAULT_NOW - timedelta(minutes=10))

    async def test_sun_times_inverted_utc_date_alignment(self) -> None:
        sun_mod = sys.modules["homeassistant.helpers.sun"]
        orig_fn = sun_mod.get_astral_event_date
        try:
            def nz_astral(hass, event, d):
                # Mimic Auckland (UTC+12) where sunset/sunrise for a single UTC date invert
                if event == "sunrise":
                    return DEFAULT_NOW.replace(year=d.year, month=d.month, day=d.day, hour=19, minute=30)
                return DEFAULT_NOW.replace(year=d.year, month=d.month, day=d.day, hour=5, minute=10)

            sun_mod.get_astral_event_date = nz_astral
            CLOCK["now"] = DEFAULT_NOW.replace(hour=22, minute=0)
            hass = FakeHass(
                states={"sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 25.0})}
            )
            c = _make_coord(hass)
            sr, ss, _, _ = c._get_sun_times(CLOCK["now"])
            self.assertIsNotNone(sr)
            self.assertIsNotNone(ss)
            self.assertLess(sr, ss)
            self.assertEqual(ss.date(), (CLOCK["now"].date() + timedelta(days=1)))
        finally:
            sun_mod.get_astral_event_date = orig_fn

    async def test_sun_times_next_rising_afternoon_fallback_cleared(self) -> None:
        sun_mod = sys.modules["homeassistant.helpers.sun"]
        orig_fn = sun_mod.get_astral_event_date
        try:
            sun_mod.get_astral_event_date = lambda hass, event, d: None
            hass = FakeHass(
                states={
                    "sun.sun": FakeState(
                        "sun.sun",
                        "above_horizon",
                        {
                            "elevation": 35.0,
                            "next_rising": (DEFAULT_NOW + timedelta(hours=15)).isoformat(),
                            "next_setting": (DEFAULT_NOW + timedelta(hours=6)).isoformat(),
                        },
                    )
                }
            )
            c = _make_coord(hass)
            sr, ss, _, _ = c._get_sun_times(DEFAULT_NOW)
            self.assertIsNone(sr)
            self.assertIsNone(ss)
        finally:
            sun_mod.get_astral_event_date = orig_fn

    async def test_radar_rate_list_scaled_by_bucket_duration(self) -> None:
        items = [
            {"datetime": (DEFAULT_NOW + timedelta(minutes=i * 5)).isoformat(), "value": 0.05}
            for i in range(12)
        ]
        trace_blip = [
            {"datetime": (DEFAULT_NOW + timedelta(minutes=5)).isoformat(), "value": 0.0},
            {"datetime": (DEFAULT_NOW + timedelta(minutes=30)).isoformat(), "value": 0.1},
            {"datetime": (DEFAULT_NOW + timedelta(minutes=35)).isoformat(), "value": 0.0},
        ]
        short_shower = [
            {"datetime": (DEFAULT_NOW + timedelta(minutes=50)).isoformat(), "value": 0.0},
            {"datetime": (DEFAULT_NOW + timedelta(minutes=55)).isoformat(), "value": 3.0},
            {"datetime": (DEFAULT_NOW + timedelta(minutes=60)).isoformat(), "value": 0.0},
        ]
        steady_light = [
            {"datetime": (DEFAULT_NOW + timedelta(minutes=10 + i * 5)).isoformat(), "value": 0.5}
            for i in range(6)
        ]
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
                "sensor.dwd_rate": FakeState(
                    "sensor.dwd_rate",
                    "0.05",
                    {"unit_of_measurement": "mm/h", "data": items},
                ),
                "sensor.dwd_blip": FakeState(
                    "sensor.dwd_blip",
                    "0",
                    {"unit_of_measurement": "mm/h", "sum": 0.8, "data": trace_blip},
                ),
                "sensor.dwd_shower": FakeState(
                    "sensor.dwd_shower",
                    "0",
                    {"unit_of_measurement": "mm/h", "data": short_shower},
                ),
                "sensor.dwd_steady": FakeState(
                    "sensor.dwd_steady",
                    "0",
                    {"unit_of_measurement": "mm/h", "data": steady_light},
                ),
            }
        )
        c = _make_coord(hass, {CONF_SENSOR_RAIN_RADAR: "sensor.dwd_rate", CONF_RADAR_RAIN_BUFFER: 60})
        r_min, r_sum = c._read_rain_radar(DEFAULT_NOW, 60)
        self.assertIsNone(r_min)
        self.assertAlmostEqual(r_sum, 0.05, places=2)

        # Single 0.1 mm/h blip (0.008 mm) must not block even if an unscoped sum attr is >= 0.2
        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.dwd_blip"
        self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), (None, 0.01))
        self.assertFalse(c._calculate_all()["rain_blocked"])

        # Short real shower (3.0 mm/h * 5/60 h = 0.25 mm) inside buffer must still block
        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.dwd_shower"
        self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), (55.0, 0.25))
        self.assertTrue(c._calculate_all()["rain_blocked"])

        # Steady light rain (6 * 0.5 mm/h * 5/60 h = 0.25 mm) must still block
        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.dwd_steady"
        self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), (10.0, 0.25))
        self.assertTrue(c._calculate_all()["rain_blocked"])

    async def test_unavailable_solar_diff_keeps_night_cooling_fallback(self) -> None:
        CLOCK["now"] = DEFAULT_NOW.replace(hour=23, minute=0)
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "clear-night", {"temperature": 5.0, "humidity": 93}),
                "sensor.solar_diff_unavail": FakeState("sensor.solar_diff_unavail", "unavailable", {"unit_of_measurement": "°C"}),
                "sensor.dew_c": FakeState("sensor.dew_c", "4.0", {"unit_of_measurement": "°C"}),
                "sun.sun": FakeState("sun.sun", "below_horizon", {"elevation": -10.0}),
            }
        )
        c = _make_coord(
            hass,
            {CONF_SENSOR_SOLAR_DIFF: "sensor.solar_diff_unavail", CONF_SENSOR_DEW_POINT: "sensor.dew_c"},
        )
        data = c._calculate_all()
        self.assertGreater(data["wetting_rate"], 0.0)

    async def test_forecast_date_matching_and_persistence(self) -> None:
        yesterday = (DEFAULT_NOW - timedelta(days=1)).replace(hour=12).isoformat()
        today_noon = DEFAULT_NOW.replace(hour=12).isoformat()
        tomorrow_noon = (DEFAULT_NOW + timedelta(days=1)).replace(hour=12).isoformat()
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "temperature_unit": "°C", "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            },
            forecast_response={
                "weather.test": {
                    "forecast": [
                        {"datetime": yesterday, "temperature": 35.0, "templow": 25.0},
                        {"datetime": today_noon, "temperature": 22.0, "templow": 12.0},
                        {"datetime": tomorrow_noon, "temperature": 30.0, "templow": 18.0},
                    ]
                }
            },
        )
        c = _make_coord(hass)
        await c._async_fetch_forecast("weather.test")
        self.assertEqual((c._cached_t_max, c._cached_t_min), (22.0, 12.0))
        await c._async_save()
        saved = c._store.saved[-1]
        self.assertEqual(saved["cached_forecast_date"], DEFAULT_NOW.date().isoformat())

        c_reloaded = _make_coord(hass, entry_id="reloaded")
        c_reloaded._store.initial = saved
        await c_reloaded.async_setup()
        self.assertEqual((c_reloaded._cached_t_max, c_reloaded._cached_t_min), (22.0, 12.0))

        # Hourly fallback filters to today instead of taking tomorrow's entries
        hass_hr = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "temperature_unit": "°C", "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            },
            forecast_response={
                "weather.test": {
                    "forecast": [
                        {"datetime": DEFAULT_NOW.replace(hour=10).isoformat(), "temperature": 18.0},
                        {"datetime": DEFAULT_NOW.replace(hour=15).isoformat(), "temperature": 21.0},
                        {"datetime": (DEFAULT_NOW + timedelta(days=1)).replace(hour=12).isoformat(), "temperature": 33.0},
                    ]
                }
            },
        )
        orig = hass_hr.services.async_call

        async def daily_err(domain, service, data, blocking=False, return_response=False):
            if data.get("type") == "daily":
                raise RuntimeError("no daily")
            return await orig(domain, service, data, blocking=blocking, return_response=return_response)

        hass_hr.services.async_call = daily_err
        c_hr = _make_coord(hass_hr, entry_id="hr")
        await c_hr._async_fetch_forecast("weather.test")
        self.assertEqual((c_hr._cached_t_max, c_hr._cached_t_min), (21.0, 18.0))

    async def test_interval_edge_cut_guard_and_config_flow_capacity_and_remove_entry(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "button.test_edge_cut": FakeState("button.test_edge_cut", "unknown"),
                "binary_sensor.test_rain_delay_active": FakeState("binary_sensor.test_rain_delay_active", "off"),
                "sensor.w_radar_probability": FakeState("sensor.w_radar_probability", "10"),
                "sensor.w_radar_last_update": FakeState("sensor.w_radar_last_update", "2026-06-15T12:00:00Z"),
                "weather.w": FakeState("weather.w", "sunny"),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            }
        )
        found = discover_companion_sensors(hass, "lawn_mower.test", "weather.w")
        self.assertNotIn(CONF_SENSOR_MOWER_RAIN, found)
        self.assertNotIn(CONF_SENSOR_RAIN_RADAR, found)

        # Duplicate interval edge-cut prevented until mower starts mowing
        c = _make_coord(hass, {CONF_EDGE_CUT_INTERVAL: 1, CONF_EDGE_CUT_SERVICE: "button.test_edge_cut"})
        await c.async_start_mowing()
        await c.async_start_mowing()
        edge_calls = [call for call in hass.services.calls if call[0] == "button"]
        self.assertEqual(len(edge_calls), 1)
        c._handle_mower_state_change(make_event("docked", "mowing"))
        self.assertIsNone(c._pending_edge_cut_run)

        # New setup doesn't pin default capacity in entry.data
        flow = MowMasterConfigFlow()
        flow.hass = FakeHass(states=hass.states._states)
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = lambda: None
        created = await flow.async_step_user(
            {
                CONF_MOWER_ENTITY: "lawn_mower.test",
                CONF_WEATHER_ENTITY: "weather.w",
                CONF_LAWN_AREA: 200.0,
                CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
                CONF_LAWN_IRRIGATED: False,
            }
        )
        self.assertNotIn(CONF_MOWER_CAPACITY, created["data"])

        # OptionsFlow updates legacy pinned default capacity on mower_type switch
        opt_entry = ConfigEntry(
            entry_id="cap1",
            title="Test",
            data={
                CONF_MOWER_ENTITY: "lawn_mower.test",
                CONF_WEATHER_ENTITY: "weather.w",
                CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
                CONF_MOWER_CAPACITY: 50.0,
            },
        )
        opt_flow = MowMasterOptionsFlow()
        opt_flow.hass = hass
        opt_flow.config_entry = opt_entry
        res = await opt_flow.async_step_basic(
            {
                CONF_MOWER_ENTITY: "lawn_mower.test",
                CONF_WEATHER_ENTITY: "weather.w",
                CONF_LAWN_AREA: 200.0,
                CONF_MOWER_TYPE: MOWER_TYPE_SYSTEMATIC,
                CONF_LAWN_IRRIGATED: False,
            }
        )
        self.assertEqual(res["data"][CONF_MOWER_CAPACITY], 120.0)

        # Custom override (75.0) is preserved across mower_type switch
        opt_entry_custom = ConfigEntry(
            entry_id="cap2",
            title="Test",
            data={
                CONF_MOWER_ENTITY: "lawn_mower.test",
                CONF_WEATHER_ENTITY: "weather.w",
                CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
                CONF_MOWER_CAPACITY: 75.0,
            },
        )
        opt_flow2 = MowMasterOptionsFlow()
        opt_flow2.hass = hass
        opt_flow2.config_entry = opt_entry_custom
        res2 = await opt_flow2.async_step_basic(
            {
                CONF_MOWER_ENTITY: "lawn_mower.test",
                CONF_WEATHER_ENTITY: "weather.w",
                CONF_LAWN_AREA: 200.0,
                CONF_MOWER_TYPE: MOWER_TYPE_SYSTEMATIC,
                CONF_LAWN_IRRIGATED: False,
            }
        )
        self.assertNotIn(CONF_MOWER_CAPACITY, res2["data"])

        # async_remove_entry cleans up storage
        removed = []
        store_cls = sys.modules["homeassistant.helpers.storage"].Store
        orig_rm = store_cls.async_remove

        async def track_rm(self_store):
            removed.append(self_store.key)

        store_cls.async_remove = track_rm
        try:
            await async_remove_entry(hass, opt_entry)
        finally:
            store_cls.async_remove = orig_rm
        self.assertEqual(removed, ["mowmaster_data_cap1"])

    async def test_temp_fallback_does_not_pollute_observed_minmax_and_dew_fallback(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "unavailable"),
                "sensor.temp": FakeState("sensor.temp", "unavailable", {"unit_of_measurement": "°C"}),
                "sensor.hum": FakeState("sensor.hum", "unavailable", {"unit_of_measurement": "%"}),
                "sensor.dew": FakeState("sensor.dew", "14.0", {"unit_of_measurement": "°C"}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
            }
        )
        c = _make_coord(
            hass,
            {
                CONF_SENSOR_TEMP: "sensor.temp",
                CONF_SENSOR_HUMIDITY: "sensor.hum",
                CONF_SENSOR_DEW_POINT: "sensor.dew",
            },
        )
        data = c._calculate_all()
        self.assertEqual(data["temperature"], 10.0)
        self.assertIsNone(c._observed_t_max)
        self.assertIsNone(c._observed_t_min)

        # Real temperature arrives: observed bounds must not retain the 10.0 °C fallback
        hass.states._states["weather.test"] = FakeState(
            "weather.test", "sunny", {"temperature": 25.0, "humidity": 50}
        )
        c._calculate_all()
        self.assertEqual((c._observed_t_max, c._observed_t_min), (25.0, 25.0))

        # Local dew point sensor must still be used while local humidity sensor is unavailable
        hass.states._states["sensor.temp"] = FakeState(
            "sensor.temp", "22.0", {"unit_of_measurement": "°C"}
        )
        self.assertEqual(c._calculate_all()["dew_point"], 14.0)

        # Once both local temp and humidity are available, calculate from them instead
        hass.states._states["sensor.hum"] = FakeState(
            "sensor.hum", "50", {"unit_of_measurement": "%"}
        )
        self.assertAlmostEqual(c._calculate_all()["dew_point"], 11.1, delta=0.2)

    async def test_radar_negative_clamp_hour_unit_and_button_press_fallback(self) -> None:
        noisy_shower = [
            {"datetime": (DEFAULT_NOW + timedelta(minutes=10)).isoformat(), "value": -2.0},
            {"datetime": (DEFAULT_NOW + timedelta(minutes=20)).isoformat(), "value": 3.0},
            {"datetime": (DEFAULT_NOW + timedelta(minutes=25)).isoformat(), "value": 0.0},
        ]
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.w": FakeState("weather.w", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
                "sensor.dwd_noisy": FakeState(
                    "sensor.dwd_noisy",
                    "0",
                    {"unit_of_measurement": "mm/h", "data": noisy_shower},
                ),
                "sensor.radar_hours": FakeState(
                    "sensor.radar_hours", "0.5", {"unit_of_measurement": "h"}
                ),
                "sensor.w_naechster_niederschlag": FakeState(
                    "sensor.w_naechster_niederschlag", "unknown"
                ),
            }
        )
        c = _make_coord(
            hass,
            {CONF_SENSOR_RAIN_RADAR: "sensor.dwd_noisy", CONF_RADAR_RAIN_BUFFER: 60},
        )
        self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), (20.0, 0.25))

        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.radar_hours"
        self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), (30.0, None))

        found = discover_companion_sensors(hass, "lawn_mower.test", "weather.w")
        self.assertEqual(found.get(CONF_SENSOR_RAIN_RADAR), "sensor.w_naechster_niederschlag")
        self.assertNotIn(CONF_SENSOR_RAIN, found)

        # "button.press" without discovered button or JSON entity_id falls back cleanly
        c.entry.options[CONF_EDGE_CUT_INTERVAL] = 1
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "button.press"
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls[-1][:2], ("lawn_mower", "start_mowing"))

        # Explicit JSON entity_id override still dispatches button.press when target exists
        hass.services.calls.clear()
        hass.states._states["button.custom_edge"] = FakeState("button.custom_edge", "unknown")
        c.entry.options[CONF_EDGE_CUT_DATA] = '{"entity_id": "button.custom_edge"}'
        await c.async_start_mowing()
        self.assertEqual(
            hass.services.calls[-1],
            ("button", "press", {"entity_id": "button.custom_edge"}),
        )

    async def test_empty_edge_service_does_not_block_later_discovery(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.mower_a": FakeState("lawn_mower.mower_a", "docked"),
                "lawn_mower.mower_b": FakeState("lawn_mower.mower_b", "docked"),
                "button.mower_b_edge_cut": FakeState("button.mower_b_edge_cut", "unknown"),
                "weather.w": FakeState("weather.w", "sunny"),
            }
        )
        entry_a = ConfigEntry(
            entry_id="edge_a",
            title="Mower A",
            data={
                CONF_MOWER_ENTITY: "lawn_mower.mower_a",
                CONF_WEATHER_ENTITY: "weather.w",
                CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
            },
        )
        flow_a = MowMasterOptionsFlow()
        flow_a.hass = hass
        flow_a.config_entry = entry_a
        saved_a = await flow_a.async_step_mower_management({CONF_EDGE_CUT_SERVICE: ""})
        self.assertNotIn(CONF_EDGE_CUT_SERVICE, saved_a["data"][CONF_CLEARED_SENSORS])

        # Clearing an actually discovered button on mower_b records it in cleared_sensors
        entry_b = ConfigEntry(
            entry_id="edge_b",
            title="Mower B",
            data={
                CONF_MOWER_ENTITY: "lawn_mower.mower_b",
                CONF_WEATHER_ENTITY: "weather.w",
                CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
            },
        )
        flow_b = MowMasterOptionsFlow()
        flow_b.hass = hass
        flow_b.config_entry = entry_b
        saved_b = await flow_b.async_step_mower_management({CONF_EDGE_CUT_SERVICE: ""})
        self.assertIn(CONF_EDGE_CUT_SERVICE, saved_b["data"][CONF_CLEARED_SENSORS])

    async def test_adversarial_discovery_battery_siblings_and_buttons(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.mow": FakeState("lawn_mower.mow", "docked"),
                "lawn_mower.mow_mini": FakeState("lawn_mower.mow_mini", "docked"),
                "binary_sensor.mow_mini_rain": FakeState("binary_sensor.mow_mini_rain", "off"),
                "sensor.mow_battery_voltage": FakeState(
                    "sensor.mow_battery_voltage", "20.4", {"device_class": "voltage", "unit_of_measurement": "V"}
                ),
                "sensor.mow_battery_temperature": FakeState(
                    "sensor.mow_battery_temperature", "24.0", {"device_class": "temperature", "unit_of_measurement": "°C"}
                ),
                "sensor.mow_battery_cycles": FakeState("sensor.mow_battery_cycles", "142"),
                "sensor.mow_battery_charge": FakeState(
                    "sensor.mow_battery_charge", "92", {"unit_of_measurement": "%"}
                ),
                "sensor.mow_battery": FakeState(
                    "sensor.mow_battery", "95", {"device_class": "battery", "unit_of_measurement": "%"}
                ),
                "button.mow_border_cut_reset": FakeState("button.mow_border_cut_reset", "unknown"),
                "button.mow_edge_cut_disable": FakeState("button.mow_edge_cut_disable", "unknown"),
                "button.mow_edge_cut": FakeState("button.mow_edge_cut", "unknown"),
                "weather.home": FakeState("weather.home", "sunny"),
                "weather.home_garden": FakeState("weather.home_garden", "rainy"),
                "sensor.home_garden_dew_point": FakeState("sensor.home_garden_dew_point", "12.0"),
                "sensor.home_dew_point": FakeState("sensor.home_dew_point", "10.0"),
            }
        )
        found = discover_companion_sensors(hass, "lawn_mower.mow", "weather.home")
        self.assertNotIn(CONF_SENSOR_MOWER_RAIN, found)
        self.assertEqual(found.get(CONF_SENSOR_BATTERY), "sensor.mow_battery")
        self.assertEqual(found.get(CONF_EDGE_CUT_SERVICE), "button.mow_edge_cut")
        self.assertEqual(found.get(CONF_SENSOR_DEW_POINT), "sensor.home_dew_point")

        # When device registry provides candidates, slug fallback must not pull sibling entities
        er_mod = sys.modules["homeassistant.helpers.entity_registry"]
        orig_get = er_mod.async_get
        orig_for_dev = er_mod.async_entries_for_device
        try:
            class _FakeRegEntry:
                def __init__(self, entity_id, device_id=None, config_entry_id=None, disabled_by=None):
                    self.entity_id = entity_id
                    self.device_id = device_id
                    self.config_entry_id = config_entry_id
                    self.disabled_by = disabled_by

            class _FakeReg:
                def async_get(self, eid):
                    if eid == "lawn_mower.mow":
                        return _FakeRegEntry(eid, device_id="dev_mow")
                    return None

            er_mod.async_get = lambda h: _FakeReg()
            er_mod.async_entries_for_device = lambda reg, dev_id: (
                [_FakeRegEntry("sensor.mow_battery_charge", device_id="dev_mow")]
                if dev_id == "dev_mow"
                else []
            )
            found_reg = discover_companion_sensors(hass, "lawn_mower.mow", None)
            self.assertEqual(found_reg.get(CONF_SENSOR_BATTERY), "sensor.mow_battery_charge")
            self.assertNotIn(CONF_EDGE_CUT_SERVICE, found_reg)
        finally:
            er_mod.async_get = orig_get
            er_mod.async_entries_for_device = orig_for_dev

    async def test_deleted_edge_entity_and_service_errors_and_units_and_rain_warn(self) -> None:
        ha_exc = sys.modules["homeassistant.exceptions"].HomeAssistantError
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
                "sensor.wind_bft": FakeState("sensor.wind_bft", "5", {"unit_of_measurement": "Bft"}),
                "sensor.solar_klx": FakeState("sensor.solar_klx", "50", {"unit_of_measurement": "klx"}),
                "sensor.rain_today": FakeState(
                    "sensor.rain_today",
                    "0.0",
                    {"unit_of_measurement": "mm", "state_class": "total_increasing"},
                ),
            }
        )
        c = _make_coord(
            hass,
            {
                CONF_EDGE_CUT_INTERVAL: 1,
                CONF_EDGE_CUT_SERVICE: "button.old_mower_edge_cut",
                CONF_SENSOR_WIND: "sensor.wind_bft",
                CONF_SENSOR_SOLAR: "sensor.solar_klx",
                CONF_SENSOR_RAIN: "sensor.rain_today",
            },
        )
        # Deleted direct button entity falls back to lawn_mower.start_mowing instead of calling button.old_mower_edge_cut
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls[-1][:2], ("lawn_mower", "start_mowing"))

        # Unit conversions: 5 Bft -> 34 km/h, 50 klx -> ~416.7 W/m²
        self.assertEqual(c._convert_wind_to_kmh(5.0, "Bft"), 34.0)
        self.assertEqual(c._convert_wind_to_kmh(15.0, "beaufort"), 120.0)
        self.assertAlmostEqual(c._convert_solar_to_wm2(50.0, "klx"), 416.7, delta=0.1)

        # Cumulative rain sensor logs warning once per entity
        with self.assertLogs("custom_components.mowmaster.coordinator", level="WARNING") as cm:
            c._calculate_all()
        self.assertTrue(any("total_increasing" in msg for msg in cm.output))
        c._calculate_all()
        self.assertIn("sensor.rain_today", c._warned_cumulative_rain_sensors)

        # HomeAssistantError on edge-cut, start_mowing, and dock_mower must not propagate or clear edge_cut_next
        async def fail_call(domain, service, data, blocking=False, return_response=False):
            raise ha_exc("cloud timeout")

        hass.services.async_call = fail_call
        hass.states._states["button.live_edge"] = FakeState("button.live_edge", "unknown")
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "button.live_edge"
        c.edge_cut_next = True
        await c.async_start_mowing()
        self.assertTrue(c.edge_cut_next)
        self.assertIsNone(c._pending_edge_cut_run)

        c.entry.options[CONF_EDGE_CUT_SERVICE] = ""
        await c.async_start_mowing()
        await c.async_dock_mower()

    async def test_adversarial_discovery_round2(self) -> None:
        hass = FakeHass(
            states={
                "lawn_mower.luba": FakeState("lawn_mower.luba", "docked", {"battery": {"percent": 80}}),
                "button.luba_delete_border": FakeState("button.luba_delete_border", "unknown"),
                "button.luba_border_cut_off": FakeState("button.luba_border_cut_off", "unknown"),
                "button.luba_edge_cut": FakeState("button.luba_edge_cut", "unknown"),
                "binary_sensor.luba_terrain_mode": FakeState("binary_sensor.luba_terrain_mode", "on"),
                "binary_sensor.luba_rain_sensor_enabled": FakeState("binary_sensor.luba_rain_sensor_enabled", "on"),
                "binary_sensor.luba_rain_delay": FakeState(
                    "binary_sensor.luba_rain_delay", "off", {"device_class": "moisture"}
                ),
                "binary_sensor.luba_rain_detected": FakeState(
                    "binary_sensor.luba_rain_detected", "off", {"device_class": "moisture"}
                ),
                "sensor.luba_rtk_battery": FakeState(
                    "sensor.luba_rtk_battery", "40", {"device_class": "battery", "unit_of_measurement": "%"}
                ),
                "sensor.luba_battery_wear": FakeState(
                    "sensor.luba_battery_wear", "12", {"unit_of_measurement": "%"}
                ),
                "sensor.luba_battery": FakeState(
                    "sensor.luba_battery", "95", {"device_class": "battery", "unit_of_measurement": "%"}
                ),
                "weather.home": FakeState("weather.home", "sunny"),
                "sensor.home_dew_point_tomorrow": FakeState("sensor.home_dew_point_tomorrow", "15.0"),
                "sensor.home_dew_point": FakeState("sensor.home_dew_point", "10.0"),
                "sensor.home_next_rain": FakeState("sensor.home_next_rain", "unknown"),
                "sensor.home_next_rain_probability": FakeState(
                    "sensor.home_next_rain_probability", "20", {"unit_of_measurement": "%"}
                ),
                "sensor.home_radar_distance": FakeState(
                    "sensor.home_radar_distance", "12", {"unit_of_measurement": "km"}
                ),
                "sensor.home_daily_precipitation": FakeState(
                    "sensor.home_daily_precipitation",
                    "5.2",
                    {"unit_of_measurement": "mm", "state_class": "total_increasing"},
                ),
                "sensor.home_max_wind_speed": FakeState("sensor.home_max_wind_speed", "30"),
                "sensor.home_wind_speed": FakeState("sensor.home_wind_speed", "10"),
                "sensor.other_city_dew_point": FakeState("sensor.other_city_dew_point", "8.0"),
            }
        )
        found = discover_companion_sensors(hass, "lawn_mower.luba", "weather.home")
        self.assertEqual(found.get(CONF_EDGE_CUT_SERVICE), "button.luba_edge_cut")
        self.assertEqual(found.get(CONF_SENSOR_MOWER_RAIN), "binary_sensor.luba_rain_detected")
        self.assertEqual(found.get(CONF_SENSOR_BATTERY), "sensor.luba_battery")
        self.assertEqual(found.get(CONF_SENSOR_DEW_POINT), "sensor.home_dew_point")
        self.assertEqual(found.get(CONF_SENSOR_RAIN_RADAR), "sensor.home_next_rain")
        self.assertNotIn(CONF_SENSOR_RAIN, found)
        self.assertEqual(found.get(CONF_SENSOR_WIND), "sensor.home_wind_speed")

        # Multi-station weather config entry must not leak other_city sensors
        er_mod = sys.modules["homeassistant.helpers.entity_registry"]
        orig_get = er_mod.async_get
        orig_for_dev = er_mod.async_entries_for_device
        orig_for_cfg = er_mod.async_entries_for_config_entry
        try:
            class _RegEntry:
                def __init__(self, entity_id, device_id=None, config_entry_id=None, disabled_by=None):
                    self.entity_id = entity_id
                    self.device_id = device_id
                    self.config_entry_id = config_entry_id
                    self.disabled_by = disabled_by

            class _Reg:
                def async_get(self, eid):
                    if eid == "weather.home":
                        return _RegEntry(eid, device_id="dev_home", config_entry_id="cfg_1")
                    return None

            er_mod.async_get = lambda h: _Reg()
            er_mod.async_entries_for_device = lambda reg, dev_id: []
            er_mod.async_entries_for_config_entry = lambda reg, cfg_id: [
                _RegEntry("sensor.other_city_dew_point", device_id="dev_other", config_entry_id="cfg_1")
            ]
            hass_cfg = FakeHass(
                states={
                    "weather.home": FakeState("weather.home", "sunny"),
                    "sensor.other_city_dew_point": FakeState("sensor.other_city_dew_point", "8.0"),
                }
            )
            found_cfg = discover_companion_sensors(hass_cfg, None, "weather.home")
            self.assertNotIn(CONF_SENSOR_DEW_POINT, found_cfg)
        finally:
            er_mod.async_get = orig_get
            er_mod.async_entries_for_device = orig_for_dev
            er_mod.async_entries_for_config_entry = orig_for_cfg

    async def test_adversarial_radar_nan_inf_edge_and_sessions(self) -> None:
        import voluptuous as vol

        CLOCK["now"] = DEFAULT_NOW
        far_33h = (DEFAULT_NOW + timedelta(hours=33)).isoformat()
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery": True}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 50}),
                "sun.sun": FakeState("sun.sun", "above_horizon", {"elevation": 45.0}),
                "sensor.radar_33h": FakeState("sensor.radar_33h", far_33h, {"sum": 3.0}),
                "sensor.radar_zero_attr": FakeState(
                    "sensor.radar_zero_attr", "0", {"unit_of_measurement": "min", "precipitation": 2.0}
                ),
                "sensor.radar_pct_low": FakeState(
                    "sensor.radar_pct_low", "10", {"unit_of_measurement": "%", "sum": 5.0}
                ),
                "sensor.radar_2s": FakeState("sensor.radar_2s", "2", {"unit_of_measurement": "s"}),
                "sensor.radar_2d": FakeState("sensor.radar_2d", "2", {"unit_of_measurement": "d"}),
                "sensor.radar_15km": FakeState("sensor.radar_15km", "15", {"unit_of_measurement": "km"}),
                "sensor.radar_2std": FakeState("sensor.radar_2std", "2", {"unit_of_measurement": "Std"}),
                "sensor.radar_3h_rate": FakeState(
                    "sensor.radar_3h_rate",
                    "0",
                    {
                        "unit_of_measurement": "mm/h",
                        "data": [
                            {"datetime": (DEFAULT_NOW + timedelta(minutes=15)).isoformat(), "value": 0.5},
                            {"datetime": (DEFAULT_NOW + timedelta(hours=3, minutes=15)).isoformat(), "value": 0.5},
                        ],
                    },
                ),
                "sensor.wind_inf": FakeState("sensor.wind_inf", "inf", {"unit_of_measurement": "Bft"}),
                "sensor.temp_nan": FakeState("sensor.temp_nan", "nan", {"unit_of_measurement": "°C"}),
                "sensor.score_nan": FakeState("sensor.score_nan", "nan"),
                "button.m_unavail": FakeState("button.m_unavail", "unavailable"),
                "button.m_edge": FakeState("button.m_edge", "unknown"),
            }
        )
        c = _make_coord(hass, {CONF_RADAR_RAIN_BUFFER: 60})
        for ent, expected in (
            ("sensor.radar_33h", (None, None)),
            ("sensor.radar_zero_attr", (None, None)),
            ("sensor.radar_pct_low", (None, None)),
            ("sensor.radar_2s", (0.1, None)),
            ("sensor.radar_2d", (None, None)),
            ("sensor.radar_15km", (None, None)),
            ("sensor.radar_2std", (120.0, None)),
        ):
            c.entry.options[CONF_SENSOR_RAIN_RADAR] = ent
            self.assertEqual(c._read_rain_radar(DEFAULT_NOW, 60), expected, ent)

        c.entry.options[CONF_SENSOR_RAIN_RADAR] = "sensor.radar_3h_rate"
        r_min, r_sum = c._read_rain_radar(DEFAULT_NOW, 60)
        self.assertEqual((r_min, r_sum), (15.0, 0.38))

        self.assertAlmostEqual(c._convert_precip_to_mm(0.5, "in/hr"), 12.7, places=1)
        self.assertEqual(c._convert_solar_to_wm2(0.8, "kW/m²"), 800.0)
        self.assertEqual(c._convert_wind_to_kmh(float("inf"), "Bft"), 0.0)

        # NaN/inf sensors & bool battery attribute must not crash or poison state
        c.entry.options.update(
            {
                CONF_SENSOR_WIND: "sensor.wind_inf",
                CONF_SENSOR_TEMP: "sensor.temp_nan",
                CONF_SENSOR_MOISTURE_SCORE: "sensor.score_nan",
            }
        )
        data = c._calculate_all()
        self.assertIsNone(data["battery_level"])
        self.assertEqual(data["temperature"], 20.0)
        self.assertEqual(c.internal_moisture_score, 0.0)

        # Edge-cut guards: switch.turn_on without entity_id, unavailable button, invalid JSON, vol.Invalid
        c.entry.options.pop(CONF_SENSOR_MOISTURE_SCORE, None)
        c.entry.options[CONF_EDGE_CUT_INTERVAL] = 1
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "switch.turn_on"
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls[-1][:2], ("lawn_mower", "start_mowing"))

        hass.services.calls.clear()
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "button.m_unavail"
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls[-1][:2], ("lawn_mower", "start_mowing"))

        hass.services.calls.clear()
        c.edge_cut_next = True
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "landroid_cloud.ots"
        c.entry.options[CONF_EDGE_CUT_DATA] = "{bad json"
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls, [])
        self.assertTrue(c.edge_cut_next)

        async def raise_vol(domain, service, data, blocking=False, return_response=False):
            raise vol.Invalid("bad key")

        hass.services.async_call = raise_vol
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "button.m_edge"
        c.entry.options.pop(CONF_EDGE_CUT_DATA, None)
        await c.async_start_mowing()
        self.assertTrue(c.edge_cut_next)

        # Session tracking: in-process unavailable outage, midnight rollover, ongoing_min, reset while mowing
        hass.services.async_call = FakeServices().async_call
        c._session_start_time = DEFAULT_NOW - timedelta(minutes=20)
        c._session_last_seen = DEFAULT_NOW - timedelta(minutes=20)
        c._session_restored = False
        hass.states._states["lawn_mower.test"] = FakeState("lawn_mower.test", "unavailable")
        CLOCK["now"] = DEFAULT_NOW + timedelta(hours=3)
        c._handle_mower_state_change(make_event("unavailable", "docked"))
        self.assertAlmostEqual(c.mowed_minutes_today, 0.0, delta=0.1)

        # Restored session at midnight rollover must clear instead of inventing phantom hours
        c.last_reset_date = (DEFAULT_NOW - timedelta(days=1)).date().isoformat()
        c._session_start_time = DEFAULT_NOW - timedelta(minutes=30)
        c._session_last_seen = DEFAULT_NOW - timedelta(minutes=20)
        c._session_restored = True
        hass.states._states["lawn_mower.test"] = FakeState("lawn_mower.test", "unavailable")
        await c._async_update_data()
        self.assertIsNone(c._session_start_time)

        # async_reset_daily_budget preserves active mowing session
        hass.states._states["lawn_mower.test"] = FakeState("lawn_mower.test", "mowing")
        c._session_start_time = CLOCK["now"] - timedelta(minutes=15)
        c._session_restored = False
        await c.async_reset_daily_budget()
        self.assertEqual(c._session_start_time, CLOCK["now"])

        # Slow drying over 1 s updates does not freeze at rounded value
        c.entry.options.pop(CONF_SENSOR_MOISTURE_SCORE, None)
        c.entry.options.pop(CONF_SENSOR_TEMP, None)
        c.entry.options.pop(CONF_SENSOR_WIND, None)
        c.entry.options.pop(CONF_SENSOR_RAIN_RADAR, None)
        c._moisture_initialized = True
        c.internal_moisture_score = 10.0
        c._last_moisture_update = CLOCK["now"]
        for i in range(60):
            CLOCK["now"] = CLOCK["now"] + timedelta(seconds=1)
            c._calculate_all()
        self.assertLess(c.internal_moisture_score, 10.0)

        # Date-only daily forecast matches today; tomorrow-only forecast is not cached under today
        today_only = CLOCK["now"].date().isoformat()
        tomorrow_only = (CLOCK["now"].date() + timedelta(days=1)).isoformat()
        c._cached_t_max = None
        c._cached_t_min = None
        c._cached_forecast_date = None
        c._last_forecast_fetch = None
        hass.services = FakeServices(
            forecast_response={
                "weather.test": {"forecast": [{"datetime": today_only, "temperature": 24.0, "templow": 14.0}]}
            }
        )
        await c._async_fetch_forecast("weather.test")
        self.assertEqual((c._cached_t_max, c._cached_t_min), (24.0, 14.0))

        c._cached_t_max = None
        c._cached_forecast_date = None
        c._last_forecast_fetch = None
        hass.services = FakeServices(
            forecast_response={
                "weather.test": {"forecast": [{"datetime": tomorrow_only, "temperature": 31.0, "templow": 20.0}]}
            }
        )
        await c._async_fetch_forecast("weather.test")
        self.assertIsNone(c._cached_forecast_date)

        # OptionsFlow rejects switching to a mower owned by another entry & sensors step skips edge_cut_service
        other = ConfigEntry(
            entry_id="other_1",
            title="Other",
            data={CONF_MOWER_ENTITY: "lawn_mower.luba", CONF_WEATHER_ENTITY: "weather.test"},
        )
        cur = ConfigEntry(
            entry_id="cur_1",
            title="Current",
            data={CONF_MOWER_ENTITY: "lawn_mower.test", CONF_WEATHER_ENTITY: "weather.test"},
        )
        hass.config_entries.add(other)
        hass.config_entries.add(cur)
        of = MowMasterOptionsFlow()
        of.hass = hass
        of.config_entry = cur
        res = await of.async_step_basic(
            {
                CONF_MOWER_ENTITY: "lawn_mower.luba",
                CONF_WEATHER_ENTITY: "weather.test",
                CONF_LAWN_AREA: 200.0,
                CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
                CONF_LAWN_IRRIGATED: False,
            }
        )
        self.assertEqual(res["errors"].get("base"), "already_configured")

        hass.states._states["button.test_edge_cut"] = FakeState("button.test_edge_cut", "unknown")
        of_s = MowMasterOptionsFlow()
        of_s.hass = hass
        of_s.config_entry = cur
        await of_s.async_step_sensors()
        self.assertNotIn(CONF_EDGE_CUT_SERVICE, of_s._get_options())

        # Setup failure unloads coordinator trackers instead of leaking them
        from custom_components.mowmaster import async_setup_entry as _setup_entry
        from custom_components.mowmaster.coordinator import MowMasterCoordinator as _Coord

        unloaded = []
        orig_first = _Coord.async_config_entry_first_refresh
        orig_unload = _Coord.async_unload

        async def boom(self_c):
            raise RuntimeError("refresh failed")

        async def track_unload(self_c):
            unloaded.append(True)

        _Coord.async_config_entry_first_refresh = boom
        _Coord.async_unload = track_unload
        try:
            with self.assertRaises(RuntimeError):
                await _setup_entry(hass, cur)
        finally:
            _Coord.async_config_entry_first_refresh = orig_first
            _Coord.async_unload = orig_unload
        self.assertEqual(unloaded, [True])

    async def test_round3_review_regressions(self) -> None:
        # 1. Slug words ("gartenhaus", "office", "maple", "base_mower") must NOT trigger exclusions
        for slug, btn, exp_btn in (
            ("gartenhaus", "button.gartenhaus_kantenschnitt", "button.gartenhaus_kantenschnitt"),
            ("office", "button.office_edge_cut", "button.office_edge_cut"),
            ("maple", "button.maple_edge_cut", "button.maple_edge_cut"),
            ("mow", "button.mow_border_settings", None),
            ("mow", "button.mow_border_wire_check", None),
            ("mow", "button.mow_border_mow", "button.mow_border_mow"),
        ):
            h = FakeHass(states={f"lawn_mower.{slug}": FakeState(f"lawn_mower.{slug}", "docked"), btn: FakeState(btn, "unknown")})
            f = discover_companion_sensors(h, f"lawn_mower.{slug}", None)
            self.assertEqual(f.get(CONF_EDGE_CUT_SERVICE), exp_btn, btn)

        h_base = FakeHass(
            states={
                "lawn_mower.base_mower": FakeState("lawn_mower.base_mower", "docked"),
                "sensor.base_mower_battery": FakeState(
                    "sensor.base_mower_battery", "88", {"device_class": "battery", "unit_of_measurement": "%"}
                ),
                "sensor.base_mower_battery_reserve": FakeState(
                    "sensor.base_mower_battery_reserve", "20", {"unit_of_measurement": "%"}
                ),
            }
        )
        self.assertEqual(
            discover_companion_sensors(h_base, "lawn_mower.base_mower", None).get(CONF_SENSOR_BATTERY),
            "sensor.base_mower_battery",
        )

        # Weather exclusions (dew_point, rain, wind, radar)
        h_wx = FakeHass(
            states={
                "weather.wx": FakeState("weather.wx", "sunny"),
                "sensor.wx_max_dew_point": FakeState("sensor.wx_max_dew_point", "15"),
                "sensor.wx_tomorrow_dew_point": FakeState("sensor.wx_tomorrow_dew_point", "14"),
                "sensor.wx_dew_point": FakeState("sensor.wx_dew_point", "10"),
                "sensor.wx_forecast_precipitation": FakeState("sensor.wx_forecast_precipitation", "5"),
                "sensor.wx_precipitation_total": FakeState(
                    "sensor.wx_precipitation_total", "5", {"state_class": "total"}
                ),
                "sensor.wx_precipitation": FakeState("sensor.wx_precipitation", "0.2"),
                "sensor.wx_max_windgeschwindigkeit": FakeState("sensor.wx_max_windgeschwindigkeit", "40"),
                "sensor.wx_peak_wind_speed": FakeState("sensor.wx_peak_wind_speed", "35"),
                "sensor.wx_wind_speed": FakeState("sensor.wx_wind_speed", "10"),
                "sensor.wx_radar_sum": FakeState("sensor.wx_radar_sum", "0.5"),
                "sensor.wx_next_rain_chance": FakeState("sensor.wx_next_rain_chance", "20"),
                "sensor.wx_next_rain_update": FakeState("sensor.wx_next_rain_update", "2026-06-15T12:00:00Z"),
            }
        )
        fw = discover_companion_sensors(h_wx, None, "weather.wx")
        self.assertEqual(fw.get(CONF_SENSOR_DEW_POINT), "sensor.wx_dew_point")
        self.assertEqual(fw.get(CONF_SENSOR_RAIN), "sensor.wx_precipitation")
        self.assertEqual(fw.get(CONF_SENSOR_WIND), "sensor.wx_wind_speed")
        self.assertNotIn(CONF_SENSOR_RAIN_RADAR, fw)

        # 2. DWD rounding accumulation, mixed spacing & buffer edge clipping, unit "m" excluded
        CLOCK["now"] = DEFAULT_NOW.replace(hour=2, minute=0)
        hass = FakeHass(
            states={
                "lawn_mower.test": FakeState("lawn_mower.test", "docked", {"battery_level": 100}),
                "weather.test": FakeState("weather.test", "sunny", {"temperature": 20.0, "humidity": 150.0, "wind_speed": -10.0}),
                "sensor.ext_score": FakeState("sensor.ext_score", "150.0"),
                "sensor.radar_0196": FakeState(
                    "sensor.radar_0196",
                    "0",
                    {"unit_of_measurement": "mm", "data": [{"datetime": (CLOCK["now"] + timedelta(minutes=10)).isoformat(), "value": 0.196}]},
                ),
                "sensor.radar_30x": FakeState(
                    "sensor.radar_30x",
                    "0",
                    {
                        "unit_of_measurement": "mm",
                        "data": [{"datetime": (CLOCK["now"] + timedelta(minutes=i)).isoformat(), "value": 0.006} for i in range(1, 31)],
                    },
                ),
                "sensor.radar_60x": FakeState(
                    "sensor.radar_60x",
                    "0",
                    {
                        "unit_of_measurement": "mm",
                        "data": [{"datetime": (CLOCK["now"] + timedelta(minutes=i)).isoformat(), "value": 0.004} for i in range(0, 60)],
                    },
                ),
                "sensor.radar_mixed": FakeState(
                    "sensor.radar_mixed",
                    "0",
                    {
                        "unit_of_measurement": "mm/h",
                        "data": [
                            {"datetime": (CLOCK["now"] + timedelta(minutes=50)).isoformat(), "value": 0.0},
                            {"datetime": (CLOCK["now"] + timedelta(minutes=55)).isoformat(), "value": 1.0},
                            {"datetime": (CLOCK["now"] + timedelta(minutes=115)).isoformat(), "value": 1.0},
                        ],
                    },
                ),
                "sensor.radar_hourly": FakeState(
                    "sensor.radar_hourly",
                    "0",
                    {
                        "unit_of_measurement": "mm/h",
                        "data": [
                            {"datetime": CLOCK["now"].isoformat(), "value": 0.0},
                            {"datetime": (CLOCK["now"] + timedelta(minutes=60)).isoformat(), "value": 0.3},
                            {"datetime": (CLOCK["now"] + timedelta(minutes=120)).isoformat(), "value": 0.0},
                        ],
                    },
                ),
                "sensor.radar_meters": FakeState("sensor.radar_meters", "30", {"unit_of_measurement": "m"}),
                "button.m_case": FakeState("button.m_case", "unknown"),
                "switch.m_unknown": FakeState("switch.m_unknown", "unknown"),
            }
        )
        hass.config.latitude = float("nan")
        c = _make_coord(hass, {CONF_RADAR_RAIN_BUFFER: 60, CONF_SENSOR_MOISTURE_SCORE: "sensor.ext_score"})
        for ent, exp_min, exp_sum in (
            ("sensor.radar_0196", None, 0.2),
            ("sensor.radar_30x", None, 0.18),
            ("sensor.radar_60x", 0.1, 0.24),
            ("sensor.radar_mixed", None, 0.08),
            ("sensor.radar_hourly", None, 0.0),
            ("sensor.radar_meters", None, None),
        ):
            c.entry.options[CONF_SENSOR_RAIN_RADAR] = ent
            self.assertEqual(c._read_rain_radar(CLOCK["now"], 60), (exp_min, exp_sum), ent)

        # Missing sun.sun at 02:00 gives negative elevation & below horizon
        sr, ss, elev, above = c._get_sun_times(CLOCK["now"])
        self.assertIsNotNone(sr)
        self.assertIsNotNone(ss)
        self.assertFalse(above)
        self.assertLess(elev, 0.0)

        # Clamped latitude, humidity, wind, and external moisture score
        d = c._calculate_all()
        self.assertEqual(d["latitude"], 50.0)
        self.assertEqual(d["humidity"], 100.0)
        self.assertEqual(d["moisture_status"].moisture_score, 100.0)

        # Edge-cut: mixed-case button, unknown switch, deleted JSON entity_id, null entity_id
        c.entry.options[CONF_EDGE_CUT_INTERVAL] = 1
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "Button.M_Case"
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls[-1], ("button", "press", {"entity_id": "button.m_case"}))

        c._pending_edge_cut_run = None
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "switch.m_unknown"
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls[-1], ("switch", "turn_on", {"entity_id": "switch.m_unknown"}))

        c._pending_edge_cut_run = None
        c.entry.options[CONF_EDGE_CUT_SERVICE] = "switch.turn_on"
        c.entry.options[CONF_EDGE_CUT_DATA] = '{"entity_id": "switch.deleted"}'
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls[-1][:2], ("lawn_mower", "start_mowing"))

        c._pending_edge_cut_run = None
        c.entry.options[CONF_EDGE_CUT_DATA] = '{"entity_id": null}'
        await c.async_start_mowing()
        self.assertEqual(hass.services.calls[-1][:2], ("lawn_mower", "start_mowing"))

        # Duplicate mower rejected in ConfigFlow after switching in OptionsFlow
        existing = ConfigEntry(
            entry_id="ex1",
            title="Existing",
            data={CONF_MOWER_ENTITY: "lawn_mower.a", CONF_WEATHER_ENTITY: "weather.test"},
            options={CONF_MOWER_ENTITY: "lawn_mower.b"},
        )
        hass.config_entries.add(existing)
        cf = MowMasterConfigFlow()
        cf.hass = hass
        res = await cf.async_step_user(
            {
                CONF_MOWER_ENTITY: "lawn_mower.b",
                CONF_WEATHER_ENTITY: "weather.test",
                CONF_LAWN_AREA: 200.0,
                CONF_MOWER_TYPE: MOWER_TYPE_CHAOS,
                CONF_LAWN_IRRIGATED: False,
            }
        )
        self.assertEqual(res, {"type": "abort", "reason": "already_configured"})

        # ConfigFlow.async_step_pro_mower strips/clears auto-discovered edge_cut_service
        cf2 = MowMasterConfigFlow()
        cf2.hass = hass
        cf2._basic_data = {CONF_MOWER_ENTITY: "lawn_mower.c", CONF_MOWER_TYPE: MOWER_TYPE_CHAOS}
        cf2._pro_options = {CONF_EDGE_CUT_SERVICE: "button.c_edge"}
        created = await cf2.async_step_pro_mower({CONF_EDGE_CUT_SERVICE: ""})
        self.assertNotIn(CONF_EDGE_CUT_SERVICE, created["options"])
        self.assertIn(CONF_EDGE_CUT_SERVICE, created["options"][CONF_CLEARED_SENSORS])
