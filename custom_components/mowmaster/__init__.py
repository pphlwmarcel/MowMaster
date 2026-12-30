"""MowMaster - The Intelligent Lawn Mower Slot & Growth Controller for Home Assistant."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_DATE
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, selector
from homeassistant.helpers.storage import Store

from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_MOISTURE_SCORE,
    DOMAIN,
    PLATFORMS,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .coordinator import MowMasterCoordinator

_LOGGER = logging.getLogger(__name__)

type MowMasterConfigEntry = ConfigEntry[MowMasterCoordinator]

SERVICE_SET_FERTILIZED = "set_fertilized"
SERVICE_START_MOWING = "start_mowing"
SERVICE_DOCK_MOWER = "dock_mower"
SERVICE_RESET_BUDGET = "reset_daily_budget"
SERVICE_SET_MOISTURE_SCORE = "set_moisture_score"

ALL_SERVICES = (
    SERVICE_SET_FERTILIZED,
    SERVICE_START_MOWING,
    SERVICE_DOCK_MOWER,
    SERVICE_RESET_BUDGET,
    SERVICE_SET_MOISTURE_SCORE,
)

CONFIG_ENTRY_FIELD = {
    vol.Optional(ATTR_CONFIG_ENTRY_ID): selector.ConfigEntrySelector(
        selector.ConfigEntrySelectorConfig(integration=DOMAIN)
    )
}

SCHEMA_TARGET_ONLY = vol.Schema(CONFIG_ENTRY_FIELD)

SCHEMA_SET_FERTILIZED = vol.Schema(
    {
        **CONFIG_ENTRY_FIELD,
        vol.Optional(ATTR_DATE): cv.date,
    }
)

SCHEMA_SET_MOISTURE_SCORE = vol.Schema(
    {
        **CONFIG_ENTRY_FIELD,
        vol.Required(ATTR_MOISTURE_SCORE): vol.All(
            vol.Coerce(float), vol.Range(min=0.0, max=100.0)
        ),
    }
)


def _get_target_coordinators(
    hass: HomeAssistant, call: ServiceCall
) -> list[MowMasterCoordinator]:
    """Return the targeted coordinator or all loaded coordinators when omitted."""
    entry_id: str | None = call.data.get(ATTR_CONFIG_ENTRY_ID)
    if entry_id:
        entry = hass.config_entries.async_get_entry(entry_id)
        if (
            not entry
            or entry.domain != DOMAIN
            or not isinstance(getattr(entry, "runtime_data", None), MowMasterCoordinator)
        ):
            raise ServiceValidationError(
                f"MowMaster config entry '{entry_id}' is not loaded."
            )
        return [entry.runtime_data]
    return [
        entry.runtime_data
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
        if isinstance(getattr(entry, "runtime_data", None), MowMasterCoordinator)
    ]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the MowMaster integration from configuration.yaml (not used, purely UI config)."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MowMasterConfigEntry) -> bool:
    """Set up MowMaster from a config entry."""
    coordinator = MowMasterCoordinator(hass, entry)
    try:
        await coordinator.async_setup()
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await coordinator.async_unload()
        raise

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    # Register integration-level services
    async def handle_set_fertilized(call: ServiceCall) -> None:
        """Service call to record fertilization."""
        d = call.data.get(ATTR_DATE)
        for coord in _get_target_coordinators(hass, call):
            await coord.async_set_fertilized(d)

    async def handle_start_mowing(call: ServiceCall) -> None:
        """Service call to trigger mowing."""
        for coord in _get_target_coordinators(hass, call):
            await coord.async_start_mowing(manual=True)

    async def handle_dock_mower(call: ServiceCall) -> None:
        """Service call to dock mower."""
        for coord in _get_target_coordinators(hass, call):
            await coord.async_dock_mower()

    async def handle_reset_budget(call: ServiceCall) -> None:
        """Service call to reset budget."""
        for coord in _get_target_coordinators(hass, call):
            await coord.async_reset_daily_budget()

    async def handle_set_moisture_score(call: ServiceCall) -> None:
        """Service call to calibrate internal moisture score."""
        score = float(call.data[ATTR_MOISTURE_SCORE])
        for coord in _get_target_coordinators(hass, call):
            await coord.async_set_moisture_score(score)

    if not hass.services.has_service(DOMAIN, SERVICE_SET_FERTILIZED):
        hass.services.async_register(
            DOMAIN, SERVICE_SET_FERTILIZED, handle_set_fertilized, schema=SCHEMA_SET_FERTILIZED
        )
    if not hass.services.has_service(DOMAIN, SERVICE_START_MOWING):
        hass.services.async_register(
            DOMAIN, SERVICE_START_MOWING, handle_start_mowing, schema=SCHEMA_TARGET_ONLY
        )
    if not hass.services.has_service(DOMAIN, SERVICE_DOCK_MOWER):
        hass.services.async_register(
            DOMAIN, SERVICE_DOCK_MOWER, handle_dock_mower, schema=SCHEMA_TARGET_ONLY
        )
    if not hass.services.has_service(DOMAIN, SERVICE_RESET_BUDGET):
        hass.services.async_register(
            DOMAIN, SERVICE_RESET_BUDGET, handle_reset_budget, schema=SCHEMA_TARGET_ONLY
        )
    if not hass.services.has_service(DOMAIN, SERVICE_SET_MOISTURE_SCORE):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_MOISTURE_SCORE,
            handle_set_moisture_score,
            schema=SCHEMA_SET_MOISTURE_SCORE,
        )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: MowMasterConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_unload()

        # Remove services if last loaded entry is unloaded
        remaining = [
            loaded
            for loaded in hass.config_entries.async_loaded_entries(DOMAIN)
            if loaded.entry_id != entry.entry_id
        ]
        if not remaining:
            for svc in ALL_SERVICES:
                if hass.services.has_service(DOMAIN, svc):
                    hass.services.async_remove(DOMAIN, svc)

    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: MowMasterConfigEntry) -> None:
    """Remove persisted storage when a config entry is deleted."""
    await Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}_{entry.entry_id}").async_remove()


async def async_reload_entry(hass: HomeAssistant, entry: MowMasterConfigEntry) -> None:
    """Reload config entry after options change."""
    await hass.config_entries.async_reload(entry.entry_id)
