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

    def test_smooth_season_factor_across_summer_solstice(self) -> None:
        from custom_components.mowmaster.engine import calculate_seasonal_growth_factor

        sf_171, _ = calculate_seasonal_growth_factor(49.33, 171)
        sf_172, _ = calculate_seasonal_growth_factor(49.33, 172)
        sf_173, _ = calculate_seasonal_growth_factor(49.33, 173)
        self.assertLess(abs(sf_171 - sf_173), 0.05)
        self.assertLess(abs(sf_172 - sf_173), 0.05)

    def test_radar_buffer_precedence_and_surface_vs_dew_flags(self) -> None:
        now = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
        far_rain = evaluate_slot(
            now=now,
            current_temp=20.0,
            dew_point=10.0,
            weather_condition="sunny",
            moisture_score=0.0,
            rain_radar_minutes=180.0,
            rain_radar_sum=0.5,
            radar_buffer_minutes=60,
            sunrise=now.replace(hour=4),
            sunset=now.replace(hour=20),
            sun_elevation=40.0,
            sun_above_horizon=True,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertTrue(far_rain.permitted)
        self.assertFalse(far_rain.rain_blocked)

        sum_only = evaluate_slot(
            now=now,
            current_temp=20.0,
            dew_point=10.0,
            weather_condition="sunny",
            moisture_score=0.0,
            rain_radar_minutes=None,
            rain_radar_sum=0.5,
            radar_buffer_minutes=60,
            sunrise=now.replace(hour=4),
            sunset=now.replace(hour=20),
            sun_elevation=40.0,
            sun_above_horizon=True,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertTrue(sum_only.rain_blocked)

        wet_surface_dry_dew = evaluate_slot(
            now=now,
            current_temp=20.0,
            dew_point=16.4,
            weather_condition="sunny",
            moisture_score=10.0,
            moisture_threshold=3.0,
            dew_spread_threshold=2.5,
            sunrise=now.replace(hour=4),
            sunset=now.replace(hour=20),
            sun_elevation=40.0,
            sun_above_horizon=True,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertTrue(wet_surface_dry_dew.dew_blocked)
        self.assertTrue(wet_surface_dry_dew.surface_wet)
        self.assertFalse(wet_surface_dry_dew.dew_spread_low)

    def test_equator_seasonality_constant_and_tropics_smooth(self) -> None:
        from custom_components.mowmaster.engine import calculate_seasonal_growth_factor

        # Equator keeps constant daylight (~12 h) and constant season_factor year-round
        eq_mar, eq_dl_mar = calculate_seasonal_growth_factor(0.0, 81)
        eq_jun, _ = calculate_seasonal_growth_factor(0.0, 172)
        eq_sep, eq_dl_sep = calculate_seasonal_growth_factor(0.0, 264)
        self.assertEqual(eq_dl_mar, 12.0)
        self.assertEqual(eq_dl_sep, 12.0)
        self.assertEqual(eq_mar, eq_jun)
        self.assertEqual(eq_jun, eq_sep)

        # Mid-latitudes (outside ±23.5°) retain full seasonal amplitude
        mid_mar, _ = calculate_seasonal_growth_factor(50.0, 81)
        mid_sep, _ = calculate_seasonal_growth_factor(50.0, 264)
        self.assertGreater(mid_mar, mid_sep)

    def test_lightning_nebel_nan_inf_and_seconds(self) -> None:
        self.assertTrue(is_rain_condition("lightning"))
        self.assertTrue(is_fog_condition("nebel"))
        self.assertIsInstance(calculate_dew_point(-237.7, 50.0), float)
        self.assertEqual(calculate_daily_target_minutes(250.0, "chaos", float("nan")), 0)
        self.assertFalse(is_time_in_range(time(22, 0, 15), "22:00:30", "08:00:00"))
        self.assertTrue(is_time_in_range(time(22, 0, 30), "22:00:30", "08:00:00"))
        res = evaluate_slot(
            now=datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc),
            current_temp=float("nan"),
            dew_point=float("nan"),
            weather_condition="sunny",
            moisture_score=float("nan"),
            rain_rate_mmh=float("inf"),
            battery_level=float("nan"),
            sun_above_horizon=True,
            growth_index=float("nan"),
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertFalse(res.permitted)
        self.assertTrue(res.growth_dormant_blocked)
        self.assertFalse(res.battery_blocked)

    def test_direct_nan_inf_guards_round4(self) -> None:
        self.assertEqual(calculate_photoperiod(float("nan"), 150), (12.0, 0.0))
        self.assertEqual(
            calculate_drying_rate(20.0, 10.0, wind_kmh=float("inf"), sun_elevation=30.0),
            0.0,
        )
        self.assertEqual(calculate_gdd(20.0, float("nan")), 0.0)
        idx, _, _ = calculate_growth_index(float("nan"))
        self.assertEqual(idx, 0.0)
        # Non-finite custom capacity falls back safely to default mower capacity (50 m²/h -> 107 min)
        self.assertEqual(
            calculate_daily_target_minutes(250.0, "chaos", 1.0, custom_capacity_m2h=float("inf")),
            107,
        )
        res = evaluate_slot(
            now=datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc),
            current_temp=30.0,
            dew_point=10.0,
            weather_condition="sunny",
            moisture_score=10.0,
            moisture_threshold=float("nan"),
            dew_spread_threshold=float("nan"),
            heat_limit=float("nan"),
            min_temp=float("nan"),
            sun_above_horizon=True,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertTrue(res.heat_blocked)
        self.assertTrue(res.dew_blocked)

        # Round 5 fail-closed checks on non-finite direct engine calls
        from custom_components.mowmaster.engine import calculate_wetting_rate

        self.assertEqual(is_surface_dry(float("nan"), 3.0, float("nan"), 2.5), (False, "lawn_surface_wet"))
        self.assertEqual(calculate_wetting_rate(float("nan"), 10.0, 95.0, diff_sonne=-2.0, sun_elevation=0.0), 0.0)
        self.assertEqual(calculate_soil_factor(float("nan")), 1.0)
        self.assertEqual(calculate_photoperiod(50.0, float("nan")), (12.0, 0.0))
        res_wet_nan = evaluate_slot(
            now=datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc),
            current_temp=20.0,
            dew_point=10.0,
            weather_condition="sunny",
            moisture_score=float("nan"),
            rain_rate_mmh=float("inf"),
            rain_radar_minutes=10.0,
            radar_buffer_minutes=float("nan"),
            sun_above_horizon=True,
            growth_index=1.0,
            remaining_minutes_today=60,
            target_daily_minutes=60,
        )
        self.assertFalse(res_wet_nan.permitted)
        self.assertTrue(res_wet_nan.rain_blocked)
        self.assertTrue(res_wet_nan.dew_blocked)

