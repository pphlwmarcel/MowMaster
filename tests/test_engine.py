"""Unit tests for the pure calculation engine (no HA runtime required)."""
from __future__ import annotations

from datetime import datetime, time, timezone
import unittest

from tests.ha_stubs import install_ha_stubs

install_ha_stubs()

from custom_components.mowmaster.engine import (  # noqa: E402
    calculate_daily_target_minutes,
    calculate_dew_point,
    calculate_drying_rate,
    calculate_fertilizer_factor,
    calculate_gdd,
    calculate_growth_index,
    calculate_photoperiod,
    calculate_soil_factor,
    calculate_wetting_rate,
    evaluate_slot,
    is_fog_condition,
    is_rain_condition,
    is_surface_dry,
    is_time_in_range,
)


class TestEngine(unittest.TestCase):
    """Verify pure meteorological, biological, and slot evaluation logic."""

    def test_rain_and_fog_conditions_consistent_en_de(self) -> None:
        self.assertTrue(is_rain_condition("rainy"))
        self.assertTrue(is_rain_condition("Regen"))
        self.assertTrue(is_rain_condition("Gewitter"))
        self.assertFalse(is_rain_condition("sunny"))
        self.assertTrue(is_fog_condition("fog"))
        self.assertTrue(is_fog_condition("dense_fog"))
        self.assertFalse(is_fog_condition("cloudy"))

    def test_drying_and_wetting_rates_match_shared_keywords(self) -> None:
        self.assertEqual(
            calculate_drying_rate(
                temp_c=18.0,
                dew_c=10.0,
                weather_condition="Regen",
                sun_elevation=30.0,
            ),
            0.0,
        )
        self.assertEqual(
            calculate_drying_rate(
                temp_c=18.0,
                dew_c=10.0,
                weather_condition="dense_fog",
                sun_elevation=30.0,
            ),
            0.0,
        )
        self.assertEqual(
            calculate_wetting_rate(
                temp_c=15.0,
                dew_c=14.0,
                weather_condition="dense_fog",
                sun_elevation=15.0,
            ),
            10.0,
        )
        self.assertGreaterEqual(
            calculate_wetting_rate(
                temp_c=15.0,
                dew_c=10.0,
                weather_condition="Gewitter",
                sun_elevation=25.0,
            ),
            35.0,
        )

    def test_photoperiod_hemispheres(self) -> None:
        north_summer, north_trend = calculate_photoperiod(50.0, 172)
        south_winter, south_trend = calculate_photoperiod(-34.0, 172)
        self.assertGreater(north_summer, 15.0)
        self.assertLess(south_winter, 11.0)
        self.assertAlmostEqual(north_trend, -south_trend, places=5)

    def test_dew_point_and_surface_dry_relaxation(self) -> None:
        dp = calculate_dew_point(20.0, 50.0)
        self.assertAlmostEqual(dp, 9.27, delta=0.2)
        dry, reason = is_surface_dry(0.1, 3.0, 1.8, 2.5, sun_elevation=30.0)
        self.assertTrue(dry)
        self.assertIsNone(reason)
        wet, reason_wet = is_surface_dry(0.1, 3.0, 1.8, 2.5, sun_elevation=10.0)
        self.assertFalse(wet)
        self.assertEqual(reason_wet, "dew_spread_low")

    def test_growth_and_budget(self) -> None:
        gdd = calculate_gdd(24.0, 12.0)
        self.assertEqual(gdd, 12.0)
        fert = calculate_fertilizer_factor(0)
        self.assertEqual(fert, 1.7)
        soil = calculate_soil_factor(None, lawn_irrigated=True, gdd=12.0)
        self.assertEqual(soil, 1.15)
        idx, _, _ = calculate_growth_index(gdd=gdd, latitude=50.0, day_of_year=172)
        self.assertGreater(idx, 1.0)
        self.assertEqual(calculate_daily_target_minutes(250.0, "chaos", 0.05), 0)
        self.assertGreater(calculate_daily_target_minutes(250.0, "chaos", 1.0), 60)

    def test_quiet_hours_wrap_midnight(self) -> None:
        self.assertTrue(is_time_in_range(time(22, 0), "20:00", "08:00"))
        self.assertTrue(is_time_in_range(time(6, 30), "20:00", "08:00"))
        self.assertFalse(is_time_in_range(time(12, 0), "20:00", "08:00"))
        self.assertTrue(is_time_in_range(time(22, 0), "22:00:00", "08:00:00"))
        self.assertFalse(is_time_in_range(time(0, 0), "00:00", "00:00"))
        self.assertFalse(is_time_in_range(time(12, 0), "invalid", "08:00"))

    def test_evaluate_slot_battery_and_horizon_and_radar(self) -> None:
        now = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
        res = evaluate_slot(
            now=now,
            current_temp=20.0,
            dew_point=10.0,
            weather_condition="sunny",
            moisture_score=0.0,
            battery_level=0.0,
            min_battery=80,
            sunrise=now.replace(hour=4),
            sunset=now.replace(hour=20),
            sun_elevation=40.0,
            sun_above_horizon=True,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertFalse(res.permitted)
        self.assertTrue(res.battery_blocked)
        self.assertIn("battery_low", res.blocking_reasons)

        res_night = evaluate_slot(
            now=now,
            current_temp=20.0,
            dew_point=10.0,
            weather_condition="sunny",
            moisture_score=0.0,
            battery_level=100.0,
            sunrise=now.replace(hour=4),
            sunset=now.replace(hour=20),
            sun_elevation=-5.0,
            sun_above_horizon=False,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertTrue(res_night.seasonal_time_blocked)
        self.assertIn("sun_below_horizon", res_night.blocking_reasons)

        res_ok = evaluate_slot(
            now=now,
            current_temp=20.0,
            dew_point=10.0,
            weather_condition="sunny",
            moisture_score=0.0,
            battery_level=100.0,
            sunrise=now.replace(hour=4),
            sunset=now.replace(hour=20),
            sun_elevation=40.0,
            sun_above_horizon=True,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertTrue(res_ok.permitted)
        self.assertEqual(res_ok.blocking_reasons, [])

        # Inverted sunrise/sunset (e.g. extreme timezone offset or future next_rising) must not block 24/7
        res_inv = evaluate_slot(
            now=now,
            current_temp=20.0,
            dew_point=10.0,
            weather_condition="sunny",
            moisture_score=0.0,
            battery_level=100.0,
            sunrise=now.replace(hour=21),
            sunset=now.replace(hour=19),
            sun_elevation=30.0,
            sun_above_horizon=True,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertFalse(res_inv.wildlife_blocked)
        self.assertTrue(res_inv.permitted)

    def test_extreme_climate_and_polar_night_and_humidity_zero(self) -> None:
        self.assertIsInstance(calculate_dew_point(-5.0, 0.0), float)
        daylight, _ = calculate_photoperiod(75.0, 355)
        self.assertEqual(daylight, 0.0)
        idx, factor, _ = calculate_growth_index(gdd=10.0, latitude=75.0, day_of_year=355)
        self.assertEqual((idx, factor), (0.0, 0.0))
