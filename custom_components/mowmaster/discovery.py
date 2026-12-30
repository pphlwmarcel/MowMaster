"""Companion sensor auto-discovery for MowMaster."""
from __future__ import annotations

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
                mower_state.attributes.get("battery_level") is not None
                or mower_state.attributes.get("battery") is not None
            )
        )

        candidate_ids: list[str] = []
        if ent_reg and mower_device_id:
            for entry in er.async_entries_for_device(ent_reg, mower_device_id):
                if not entry.disabled_by:
                    candidate_ids.append(entry.entity_id)

        for st in all_states:
            eid = st.entity_id.lower()
            if (
                eid.startswith(f"binary_sensor.{mower_slug}_")
                or eid.startswith(f"sensor.{mower_slug}_")
                or eid.startswith(f"button.{mower_slug}_")
            ):
                if st.entity_id not in candidate_ids:
                    candidate_ids.append(st.entity_id)

        for cid in candidate_ids:
            cid_low = cid.lower()
            st = hass.states.get(cid)
            dc = str(st.attributes.get("device_class", "")).lower() if st and st.attributes else ""

            if cid_low.startswith("binary_sensor.") and CONF_SENSOR_MOWER_RAIN not in discovered:
                is_non_sensor_flag = any(
                    x in cid_low for x in ("delay", "wait", "pause", "verzoeger", "verzöger", "warte")
                )
                if dc == "moisture" or (
                    any(k in cid_low for k in ("regensensor", "regen", "rain"))
                    and not is_non_sensor_flag
                ):
                    discovered[CONF_SENSOR_MOWER_RAIN] = cid
            elif (
                cid_low.startswith("sensor.")
                and not has_native_battery
                and CONF_SENSOR_BATTERY not in discovered
            ):
                if dc == "battery" or any(k in cid_low for k in ("battery", "akku", "batterie")):
                    discovered[CONF_SENSOR_BATTERY] = cid
            elif cid_low.startswith("button.") and CONF_EDGE_CUT_SERVICE not in discovered:
                if any(
                    k in cid_low
                    for k in ("kantenschnitt", "edge_cut", "edgecut", "border_cut", "border")
                ):
                    discovered[CONF_EDGE_CUT_SERVICE] = cid

    # 2. Discover Weather companion entities (Dew point, Rain radar, Rain rate, Wind speed)
    if weather_entity and "." in weather_entity:
        weather_slug = weather_entity.split(".", 1)[1].lower()
        weather_device_id: str | None = None
        weather_config_id: str | None = None
        if ent_reg:
            w_entry = ent_reg.async_get(weather_entity)
            if w_entry:
                weather_device_id = w_entry.device_id
                weather_config_id = w_entry.config_entry_id

        w_candidates: list[str] = []
        if ent_reg and weather_device_id:
            for entry in er.async_entries_for_device(ent_reg, weather_device_id):
                if not entry.disabled_by and entry.entity_id.startswith("sensor."):
                    w_candidates.append(entry.entity_id)
        if ent_reg and weather_config_id and not w_candidates:
            for entry in er.async_entries_for_config_entry(ent_reg, weather_config_id):
                if not entry.disabled_by and entry.entity_id.startswith("sensor."):
                    w_candidates.append(entry.entity_id)

        for st in all_states:
            eid = st.entity_id.lower()
            if eid.startswith(f"sensor.{weather_slug}_") and st.entity_id not in w_candidates:
                w_candidates.append(st.entity_id)

        for cid in w_candidates:
            cid_low = cid.lower()
            if CONF_SENSOR_DEW_POINT not in discovered and any(
                cid_low.endswith(s) or s in cid_low
                for s in ("_taupunkt", "_dew_point", "_dewpoint")
            ):
                discovered[CONF_SENSOR_DEW_POINT] = cid
            elif any(
                k in cid_low for k in ("nachster_niederschlag", "naechster_niederschlag", "next_rain")
            ):
                # Always prefer "next rain" timestamp sensor over "current radar" sensor
                discovered[CONF_SENSOR_RAIN_RADAR] = cid
            elif (
                CONF_SENSOR_RAIN_RADAR not in discovered
                and "radar" in cid_low
                and not any(
                    x in cid_low
                    for x in ("wahrscheinlichkeit", "probability", "update", "last_", "letzte", "dauer", "duration")
                )
            ):
                discovered[CONF_SENSOR_RAIN_RADAR] = cid
            elif (
                CONF_SENSOR_RAIN not in discovered
                and any(cid_low.endswith(s) for s in ("_niederschlag", "_precipitation", "_rain_rate"))
                and not any(
                    x in cid_low
                    for x in ("wahrscheinlichkeit", "probability", "radar", "nachster", "naechster", "next_rain")
                )
            ):
                discovered[CONF_SENSOR_RAIN] = cid
            elif (
                CONF_SENSOR_WIND not in discovered
                and any(cid_low.endswith(s) for s in ("_windgeschwindigkeit", "_wind_speed"))
            ):
                discovered[CONF_SENSOR_WIND] = cid

    return discovered
