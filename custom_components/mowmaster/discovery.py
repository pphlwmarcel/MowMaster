"""Companion sensor auto-discovery for MowMaster."""
from __future__ import annotations

import math
import re

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_EDGE_CUT_SERVICE,
    CONF_SENSOR_BATTERY,
    CONF_SENSOR_DEW_POINT,
    CONF_SENSOR_MOWER_RAIN,
    CONF_SENSOR_RAIN,
    CONF_SENSOR_RAIN_RADAR,
    CONF_SENSOR_WIND,
)

_RAIN_WORD_RE = re.compile(r"(?:^|_)(regensensor|regen|rain)(?:_|$)")


def _is_finite_number(val: object) -> bool:
    """Return True if val is a finite real number (excluding bool, dict, NaN, inf)."""
    if val is None or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except (ValueError, TypeError):
        return False


_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9äöüß]+")
_NON_RADAR_UNITS = frozenset(
    {
        "km",
        "m",
        "mi",
        "ft",
        "yd",
        "nm",
        "°",
        "°c",
        "°f",
        "k",
        "deg",
        "hpa",
        "mb",
        "km/h",
        "m/s",
        "mph",
        "kn",
        "kts",
        "bft",
        "mm/d",
        "in/d",
    }
)
_RADAR_EXCLUDED_TOKENS = frozenset(
    {
        "wahrscheinlichkeit",
        "probability",
        "chance",
        "update",
        "last",
        "letzte",
        "dauer",
        "duration",
        "distance",
        "entfernung",
        "end",
        "ende",
        "amount",
        "menge",
        "range",
        "radius",
        "speed",
        "richtung",
        "direction",
        "sum",
        "summe",
        "max",
        "min",
        "avg",
        "intensity",
        "intensitaet",
        "intensität",
    }
)


def _suffix_tokens(entity_id: str, own_slug: str) -> tuple[str, set[str]]:
    """Return (suffix_after_slug, tokens) so exclusions never match words inside the entity slug."""
    object_id = entity_id.lower().split(".", 1)[1]
    prefix = f"{own_slug}_"
    suffix = object_id[len(prefix) :] if object_id.startswith(prefix) else object_id
    tokens = {tok for tok in _TOKEN_SPLIT_RE.split(suffix) if tok}
    return suffix, tokens


def _longer_sibling_slugs(
    all_states: list,
    domain: str,
    own_slug: str,
    extra_entity_ids: list[str] | None = None,
) -> set[str]:
    """Return slugs of other entities in the same domain that extend own_slug (e.g. mow_mini)."""
    prefix = f"{own_slug}_"
    siblings: set[str] = set()
    eids = [st.entity_id for st in all_states]
    if extra_entity_ids:
        eids.extend(extra_entity_ids)
    for eid in eids:
        eid_low = eid.lower()
        if not eid_low.startswith(f"{domain}."):
            continue
        other = eid_low.split(".", 1)[1]
        if other != own_slug and other.startswith(prefix):
            siblings.add(other)
    return siblings


def discover_companion_sensors(
    hass: HomeAssistant,
    mower_entity: str | None,
    weather_entity: str | None,
) -> dict[str, str]:
    """Auto-discover companion sensors from mower and weather devices/entities."""
    discovered: dict[str, str] = {}
    try:
        ent_reg = er.async_get(hass)
    except Exception:
        ent_reg = None

    all_states = hass.states.async_all() if hasattr(hass, "states") else []

    # 1. Discover Mower companion entities (Rain sensor, Battery sensor, Edge-cut button)
    if mower_entity and "." in mower_entity:
        mower_slug = mower_entity.split(".", 1)[1].lower()
        mower_device_id: str | None = None
        if ent_reg:
            m_entry = ent_reg.async_get(mower_entity)
            if m_entry:
                mower_device_id = m_entry.device_id

        mower_state = hass.states.get(mower_entity)
        has_native_battery = bool(
            mower_state
            and mower_state.attributes
            and (
                _is_finite_number(mower_state.attributes.get("battery_level"))
                or _is_finite_number(mower_state.attributes.get("battery"))
            )
        )

        candidate_ids: list[str] = []
        if ent_reg and mower_device_id:
            for entry in er.async_entries_for_device(ent_reg, mower_device_id):
                if not entry.disabled_by:
                    candidate_ids.append(entry.entity_id)

        if not candidate_ids:
            mower_siblings = _longer_sibling_slugs(all_states, "lawn_mower", mower_slug)
            for st in all_states:
                eid = st.entity_id.lower()
                if any(
                    eid.startswith(f"{dom}.{sib}_")
                    for dom in ("binary_sensor", "sensor", "button")
                    for sib in mower_siblings
                ):
                    continue
                if (
                    eid.startswith(f"binary_sensor.{mower_slug}_")
                    or eid.startswith(f"sensor.{mower_slug}_")
                    or eid.startswith(f"button.{mower_slug}_")
                ):
                    if st.entity_id not in candidate_ids:
                        candidate_ids.append(st.entity_id)

        mower_rain_fallback: str | None = None
        battery_primary: str | None = None
        battery_aux: str | None = None
        battery_fallback: str | None = None
        edge_fallback: str | None = None

        for cid in candidate_ids:
            cid_low = cid.lower()
            suffix, tokens = _suffix_tokens(cid_low, mower_slug)
            st = hass.states.get(cid)
            attrs = st.attributes if st and st.attributes else {}
            dc = str(attrs.get("device_class", "")).lower()
            unit = str(attrs.get("unit_of_measurement", "")).strip()

            if cid_low.startswith("binary_sensor.") and CONF_SENSOR_MOWER_RAIN not in discovered:
                is_non_sensor_flag = bool(
                    tokens
                    & {
                        "delay",
                        "wait",
                        "pause",
                        "enabled",
                        "enable",
                        "disable",
                        "disabled",
                        "verzoeger",
                        "verzöger",
                        "verzoegerung",
                        "verzögerung",
                        "warte",
                        "wartezeit",
                        "setting",
                        "settings",
                        "config",
                        "override",
                        "threshold",
                        "sensitivity",
                        "fault",
                        "error",
                        "problem",
                        "offline",
                        "warning",
                        "warnung",
                        "störung",
                        "stoerung",
                        "defekt",
                    }
                )
                is_non_rain_moisture = bool(tokens & {"soil", "boden", "leak", "leck"})
                if not is_non_sensor_flag:
                    if dc == "moisture" and not is_non_rain_moisture:
                        discovered[CONF_SENSOR_MOWER_RAIN] = cid
                    elif (
                        mower_rain_fallback is None
                        and not is_non_rain_moisture
                        and _RAIN_WORD_RE.search(suffix)
                    ):
                        mower_rain_fallback = cid
            elif cid_low.startswith("sensor.") and not has_native_battery:
                is_aux_battery = bool(
                    tokens
                    & {
                        "rtk",
                        "base",
                        "dock",
                        "station",
                        "hub",
                        "beacon",
                        "remote",
                        "antenna",
                        "charger",
                    }
                )
                if dc == "battery":
                    if not is_aux_battery and battery_primary is None:
                        battery_primary = cid
                    elif battery_aux is None:
                        battery_aux = cid
                elif (
                    battery_fallback is None
                    and unit == "%"
                    and any(k in suffix for k in ("battery", "akku", "batterie"))
                    and not (
                        tokens
                        & {
                            "voltage",
                            "spannung",
                            "temperature",
                            "temperatur",
                            "cycle",
                            "cycles",
                            "zyklus",
                            "zyklen",
                            "current",
                            "strom",
                            "health",
                            "power",
                            "charging",
                            "laden",
                            "status",
                            "state",
                            "error",
                            "wear",
                            "life",
                            "soh",
                            "degrad",
                            "degradation",
                            "capacity",
                            "threshold",
                            "zustand",
                            "return",
                            "reserve",
                            "target",
                            "limit",
                            "min",
                            "max",
                            "minimum",
                            "grenze",
                            "schwelle",
                        }
                    )
                    and not is_aux_battery
                ):
                    battery_fallback = cid
            elif cid_low.startswith("button.") and CONF_EDGE_CUT_SERVICE not in discovered:
                is_non_start_button = bool(
                    tokens
                    & {
                        "reset",
                        "disable",
                        "disabled",
                        "stop",
                        "cancel",
                        "pause",
                        "clear",
                        "enable",
                        "enabled",
                        "delete",
                        "erase",
                        "remove",
                        "off",
                        "skip",
                        "aus",
                        "abort",
                        "calibrate",
                        "map",
                        "edit",
                        "save",
                        "zuruck",
                        "zurück",
                        "abbruch",
                        "abbrechen",
                        "deaktiv",
                        "deaktivieren",
                        "deaktiviert",
                        "setting",
                        "settings",
                        "config",
                        "lock",
                        "unlock",
                        "check",
                        "test",
                        "update",
                        "wire",
                        "mapping",
                        "loeschen",
                        "löschen",
                        "entfernen",
                        "stopp",
                        "kalibrieren",
                        "karte",
                        "speichern",
                        "bearbeiten",
                    }
                )
                if not is_non_start_button:
                    if any(
                        k in suffix
                        for k in ("kantenschnitt", "edge_cut", "edgecut", "border_cut", "bordercut")
                    ):
                        discovered[CONF_EDGE_CUT_SERVICE] = cid
                    elif (
                        edge_fallback is None
                        and "border" in tokens
                        and bool(tokens & {"cut", "mow", "trim", "schnitt", "start", "run"})
                    ):
                        edge_fallback = cid

        if CONF_SENSOR_MOWER_RAIN not in discovered and mower_rain_fallback:
            discovered[CONF_SENSOR_MOWER_RAIN] = mower_rain_fallback
        if not has_native_battery:
            chosen_batt = battery_primary or battery_fallback or battery_aux
            if chosen_batt:
                discovered[CONF_SENSOR_BATTERY] = chosen_batt
        if CONF_EDGE_CUT_SERVICE not in discovered and edge_fallback:
            discovered[CONF_EDGE_CUT_SERVICE] = edge_fallback

    # 2. Discover Weather companion entities (Dew point, Rain radar, Rain rate, Wind speed)
    if weather_entity and "." in weather_entity:
        weather_slug = weather_entity.split(".", 1)[1].lower()
        weather_device_id: str | None = None
        weather_config_id: str | None = None
        reg_weather_eids: list[str] = []
        dev_entries: list = []
        cfg_entries: list = []
        dev_weather_eids: list[str] = []
        if ent_reg:
            w_entry = ent_reg.async_get(weather_entity)
            if w_entry:
                weather_device_id = w_entry.device_id
                weather_config_id = w_entry.config_entry_id
            if weather_device_id:
                dev_entries = er.async_entries_for_device(ent_reg, weather_device_id)
                dev_weather_eids = [
                    e.entity_id for e in dev_entries if e.entity_id.lower().startswith("weather.")
                ]
                reg_weather_eids.extend(dev_weather_eids)
            if weather_config_id:
                cfg_entries = er.async_entries_for_config_entry(ent_reg, weather_config_id)
                reg_weather_eids.extend(
                    e.entity_id for e in cfg_entries if e.entity_id.lower().startswith("weather.")
                )

        weather_siblings = _longer_sibling_slugs(
            all_states, "weather", weather_slug, reg_weather_eids
        )
        shared_weather_device = len(
            {e.lower() for e in dev_weather_eids} | {weather_entity.lower()}
        ) > 1

        w_candidates: list[str] = []
        if ent_reg and weather_device_id:
            for entry in dev_entries:
                if entry.disabled_by or not entry.entity_id.startswith("sensor."):
                    continue
                eid_low = entry.entity_id.lower()
                if any(eid_low.startswith(f"sensor.{sib}_") for sib in weather_siblings):
                    continue
                if shared_weather_device and not eid_low.startswith(f"sensor.{weather_slug}_"):
                    continue
                w_candidates.append(entry.entity_id)
        if ent_reg and weather_config_id and not w_candidates:
            for entry in cfg_entries:
                if entry.disabled_by or not entry.entity_id.startswith("sensor."):
                    continue
                eid_low = entry.entity_id.lower()
                if any(eid_low.startswith(f"sensor.{sib}_") for sib in weather_siblings):
                    continue
                if eid_low.startswith(f"sensor.{weather_slug}_"):
                    w_candidates.append(entry.entity_id)

        if not w_candidates:
            for st in all_states:
                eid = st.entity_id.lower()
                if any(eid.startswith(f"sensor.{sib}_") for sib in weather_siblings):
                    continue
                if eid.startswith(f"sensor.{weather_slug}_") and st.entity_id not in w_candidates:
                    w_candidates.append(st.entity_id)

        radar_is_next_rain = False
        for cid in w_candidates:
            cid_low = cid.lower()
            suffix, tokens = _suffix_tokens(cid_low, weather_slug)
            st = hass.states.get(cid)
            attrs = st.attributes if st and st.attributes else {}
            state_class = str(attrs.get("state_class", "")).lower()
            unit_low = str(attrs.get("unit_of_measurement", "")).strip().lower()

            if (
                CONF_SENSOR_DEW_POINT not in discovered
                and any(suffix.endswith(s) for s in ("_taupunkt", "_dew_point", "_dewpoint", "taupunkt", "dew_point", "dewpoint"))
                and not (
                    tokens
                    & {
                        "max",
                        "min",
                        "avg",
                        "average",
                        "mean",
                        "high",
                        "low",
                        "tomorrow",
                        "yesterday",
                        "morgen",
                        "gestern",
                        "forecast",
                        "prognose",
                    }
                )
            ):
                discovered[CONF_SENSOR_DEW_POINT] = cid
            elif (
                not radar_is_next_rain
                and any(
                    k in suffix
                    for k in ("nachster_niederschlag", "naechster_niederschlag", "next_rain")
                )
                and not (tokens & _RADAR_EXCLUDED_TOKENS)
                and unit_low not in _NON_RADAR_UNITS
            ):
                # Always prefer "next rain" timestamp sensor over "current radar" sensor
                discovered[CONF_SENSOR_RAIN_RADAR] = cid
                radar_is_next_rain = True
            elif (
                CONF_SENSOR_RAIN_RADAR not in discovered
                and "radar" in tokens
                and not (tokens & _RADAR_EXCLUDED_TOKENS)
                and unit_low not in _NON_RADAR_UNITS
            ):
                discovered[CONF_SENSOR_RAIN_RADAR] = cid
            elif (
                CONF_SENSOR_RAIN not in discovered
                and any(cid_low.endswith(s) for s in ("_niederschlag", "_precipitation", "_rain_rate"))
                and state_class not in ("total_increasing", "total")
                and unit_low not in ("mm/d", "in/d", "mm/day", "in/day", "l/m²/d", "l/m2/d")
                and not (
                    tokens
                    & {
                        "wahrscheinlichkeit",
                        "probability",
                        "chance",
                        "radar",
                        "nachster",
                        "naechster",
                        "next",
                        "daily",
                        "today",
                        "heute",
                        "total",
                        "gesamt",
                        "tagessumme",
                        "yesterday",
                        "gestern",
                        "tomorrow",
                        "morgen",
                        "forecast",
                        "prognose",
                        "max",
                        "min",
                        "avg",
                        "week",
                        "month",
                        "year",
                    }
                )
            ):
                discovered[CONF_SENSOR_RAIN] = cid
            elif (
                CONF_SENSOR_WIND not in discovered
                and any(cid_low.endswith(s) for s in ("_windgeschwindigkeit", "_wind_speed"))
                and not (
                    tokens
                    & {
                        "max",
                        "maximum",
                        "min",
                        "minimum",
                        "avg",
                        "average",
                        "mean",
                        "peak",
                        "gust",
                        "gusts",
                        "boe",
                        "böe",
                        "boen",
                        "böen",
                        "mittel",
                        "spitze",
                        "durchschnitt",
                        "durchschnittliche",
                        "forecast",
                        "prognose",
                        "tomorrow",
                        "morgen",
                    }
                )
            ):
                discovered[CONF_SENSOR_WIND] = cid

    return discovered
