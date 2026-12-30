"""Unit tests for coordinator, discovery, options flow, and service targeting."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import sys
import types
import unittest
from unittest.mock import AsyncMock

from tests.ha_stubs import DEFAULT_NOW, FakeHass, FakeState, install_ha_stubs, make_event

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
    CONF_SENSOR_DEW_POINT,
    CONF_SENSOR_HUMIDITY,
    CONF_SENSOR_MOWER_RAIN,
    CONF_SENSOR_RAIN,
    CONF_SENSOR_RAIN_RADAR,
    CONF_SENSOR_SOLAR,
    CONF_SENSOR_SOLAR_DIFF,
    CONF_SENSOR_TEMP,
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
        flow.hass = hass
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

        # Explicit JSON entity_id override still dispatches button.press
        hass.services.calls.clear()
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
