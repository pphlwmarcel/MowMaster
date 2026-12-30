"""Lightweight Home Assistant stubs for isolated unit tests."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from enum import StrEnum
import sys
import types

DEFAULT_NOW = datetime(2026, 6, 15, 14, 0, 0, tzinfo=timezone.utc)


class FakeState:
    """Minimal HA State replacement."""

    def __init__(self, entity_id: str, state: str, attributes: dict | None = None) -> None:
        self.entity_id = entity_id
        self.state = state
        self.attributes = dict(attributes or {})
        self.name = entity_id


class FakeStates:
    """Minimal HA StateMachine replacement."""

    def __init__(self, states: dict[str, FakeState] | None = None) -> None:
        self._states = dict(states or {})

    def get(self, entity_id: str) -> FakeState | None:
        return self._states.get(entity_id)

    def async_all(self) -> list[FakeState]:
        return list(self._states.values())


class FakeServices:
    """Minimal HA ServiceRegistry replacement."""

    def __init__(self, forecast_response=None) -> None:
        self.registered: dict[tuple[str, str], tuple] = {}
        self.calls: list[tuple[str, str, dict]] = []
        self.forecast_response = forecast_response

    def has_service(self, domain: str, service: str) -> bool:
        return (domain, service) in self.registered

    def async_register(self, domain: str, service: str, handler, schema=None) -> None:
        self.registered[(domain, service)] = (handler, schema)

    def async_remove(self, domain: str, service: str) -> None:
        self.registered.pop((domain, service), None)

    async def async_call(self, domain: str, service: str, data: dict, blocking=False, return_response=False):
        self.calls.append((domain, service, dict(data)))
        if return_response and domain == "weather" and service == "get_forecasts":
            return self.forecast_response
        return None


class FakeConfigEntries:
    """Minimal HA ConfigEntries manager replacement."""

    def __init__(self) -> None:
        self._entries: dict[str, object] = {}

    def add(self, entry) -> None:
        self._entries[entry.entry_id] = entry

    def async_get_entry(self, entry_id: str):
        return self._entries.get(entry_id)

    def async_loaded_entries(self, domain: str) -> list:
        return [
            e
            for e in self._entries.values()
            if getattr(e, "domain", None) == domain and getattr(e, "runtime_data", None) is not None
        ]

    def async_entries(self, domain: str) -> list:
        return [e for e in self._entries.values() if getattr(e, "domain", None) == domain]

    def async_update_entry(self, entry, options=None, unique_id=None) -> None:
        if options is not None:
            entry.options = dict(options)
        if unique_id is not None:
            entry.unique_id = unique_id

    async def async_forward_entry_setups(self, entry, platforms) -> None:
        return None

    async def async_unload_platforms(self, entry, platforms) -> bool:
        return True

    async def async_reload(self, entry_id: str) -> None:
        return None


class FakeHass:
    """Minimal HomeAssistant replacement."""

    def __init__(
        self,
        states: dict[str, FakeState] | None = None,
        temp_unit: str = "°C",
        forecast_response=None,
    ) -> None:
        self.states = FakeStates(states)
        self.services = FakeServices(forecast_response)
        self.config_entries = FakeConfigEntries()
        self.data: dict = {}
        self.config = types.SimpleNamespace(
            latitude=50.0,
            units=types.SimpleNamespace(temperature_unit=temp_unit),
        )
        self.tasks: list[asyncio.Task] = []

    def async_create_task(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self.tasks.append(task)
        return task


_SHARED_CLOCK: dict[str, datetime] = {"now": DEFAULT_NOW}


def install_ha_stubs(dt_clock: dict[str, datetime] | None = None) -> dict[str, datetime]:
    """Register minimal homeassistant & voluptuous modules in sys.modules (idempotent)."""
    if "homeassistant.helpers.sun" in sys.modules and "homeassistant.util.dt" in sys.modules:
        return _SHARED_CLOCK
    clock = dt_clock if dt_clock is not None else _SHARED_CLOCK

    def mod(name: str, **attrs):
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        sys.modules[name] = m
        return m

    class UnitOfTemperature(StrEnum):
        CELSIUS = "°C"
        FAHRENHEIT = "°F"
        KELVIN = "K"

    class UnitOfTime(StrEnum):
        DAYS = "d"
        MINUTES = "min"

    class Platform(StrEnum):
        SENSOR = "sensor"
        BINARY_SENSOR = "binary_sensor"
        SWITCH = "switch"
        BUTTON = "button"

    class TemperatureConverter:
        @staticmethod
        def convert(value: float, from_unit: str, to_unit: str) -> float:
            if from_unit == to_unit:
                return float(value)
            if from_unit == UnitOfTemperature.FAHRENHEIT:
                c = (value - 32.0) * 5.0 / 9.0
            elif from_unit == UnitOfTemperature.KELVIN:
                c = value - 273.15
            elif from_unit == UnitOfTemperature.CELSIUS:
                c = float(value)
            else:
                raise ValueError(f"Unknown from_unit: {from_unit}")
            if to_unit == UnitOfTemperature.CELSIUS:
                return c
            if to_unit == UnitOfTemperature.FAHRENHEIT:
                return c * 9.0 / 5.0 + 32.0
            if to_unit == UnitOfTemperature.KELVIN:
                return c + 273.15
            raise ValueError(f"Unknown to_unit: {to_unit}")

    class HomeAssistantError(Exception):
        pass

    class ServiceValidationError(HomeAssistantError):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, logger, name, update_interval):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = {}
            self.set_updated_data_calls = 0
            self.update_listeners_calls = 0

        def async_set_updated_data(self, data):
            self.set_updated_data_calls += 1
            self.data = data

        def async_update_listeners(self):
            self.update_listeners_calls += 1

        async def async_refresh(self):
            self.data = self._calculate_all()

        async def async_config_entry_first_refresh(self):
            await self.async_refresh()

    class Store:
        def __init__(self, hass, version, key):
            self.hass = hass
            self.version = version
            self.key = key
            self.saved = []
            self.initial = None

        async def async_load(self):
            return self.initial

        async def async_save(self, data):
            self.saved.append(dict(data))

        async def async_remove(self):
            self.removed = True

    class ConfigEntry:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, entry_id, title, domain="mowmaster", data=None, options=None):
            self.entry_id = entry_id
            self.title = title
            self.domain = domain
            self.data = dict(data or {})
            self.options = dict(options or {})
            self.runtime_data = None
            self._unsub = []

        def async_on_unload(self, cb):
            self._unsub.append(cb)

        def add_update_listener(self, cb):
            return cb

    class Event:
        def __init__(self, data):
            self.data = data

    class ConfigFlow:
        def __init_subclass__(cls, domain=None, **kwargs):
            super().__init_subclass__(**kwargs)

        def async_show_form(self, step_id, data_schema=None, errors=None):
            return {"type": "form", "step_id": step_id, "errors": errors or {}}

        def async_create_entry(self, title="", data=None, options=None):
            return {"type": "create_entry", "title": title, "data": data, "options": options}

        def async_abort(self, reason=""):
            return {"type": "abort", "reason": reason}

    class OptionsFlow:
        config_entry = None

        def async_show_form(self, step_id, data_schema=None, errors=None):
            return {"type": "form", "step_id": step_id, "errors": errors or {}}

        def async_show_menu(self, step_id, menu_options):
            return {"type": "menu", "step_id": step_id, "menu_options": menu_options}

        def async_create_entry(self, title="", data=None):
            return {"type": "create_entry", "title": title, "data": data}

    class DummySelector:
        def __init__(self, config=None):
            self.config = config

    class DummyConfig:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class _VolSchema:
        def __init__(self, schema):
            self.schema = schema

    class _VolKey:
        def __init__(self, key, default=None, description=None):
            self.key = key
            self.default = default
            self.description = description

    class _VolInvalid(Exception):
        pass

    mod(
        "voluptuous",
        Invalid=_VolInvalid,
        MultipleInvalid=_VolInvalid,
        Schema=_VolSchema,
        Optional=_VolKey,
        Required=_VolKey,
        All=lambda *args: args,
        Range=lambda **kwargs: kwargs,
        Coerce=lambda t: t,
        UNDEFINED=object(),
    )

    ha_pkg = mod("homeassistant")
    ha_pkg.__path__ = []
    mod(
        "homeassistant.const",
        ATTR_BATTERY_LEVEL="battery_level",
        ATTR_DATE="date",
        ATTR_TEMPERATURE="temperature",
        ATTR_UNIT_OF_MEASUREMENT="unit_of_measurement",
        PERCENTAGE="%",
        STATE_UNAVAILABLE="unavailable",
        STATE_UNKNOWN="unknown",
        Platform=Platform,
        UnitOfTemperature=UnitOfTemperature,
        UnitOfTime=UnitOfTime,
    )
    mod(
        "homeassistant.core",
        CALLBACK_TYPE=object,
        Event=Event,
        HomeAssistant=object,
        ServiceCall=object,
        callback=lambda fn: fn,
    )
    mod("homeassistant.config_entries", ConfigEntry=ConfigEntry, ConfigFlow=ConfigFlow, OptionsFlow=OptionsFlow)
    mod(
        "homeassistant.exceptions",
        HomeAssistantError=HomeAssistantError,
        ServiceValidationError=ServiceValidationError,
    )

    helpers = mod("homeassistant.helpers")
    helpers.__path__ = []
    mod(
        "homeassistant.helpers.entity_registry",
        async_get=lambda hass: None,
        async_entries_for_device=lambda reg, dev_id: [],
        async_entries_for_config_entry=lambda reg, cfg_id: [],
    )
    mod(
        "homeassistant.helpers.event",
        async_track_state_change_event=lambda hass, entities, cb: (lambda: None),
    )
    mod("homeassistant.helpers.storage", Store=Store)
    mod("homeassistant.helpers.update_coordinator", DataUpdateCoordinator=DataUpdateCoordinator)
    mod(
        "homeassistant.helpers.config_validation",
        date=str,
        config_entry_only_config_schema=lambda domain: _VolSchema({}),
    )
    mod(
        "homeassistant.helpers.selector",
        ConfigEntrySelector=DummySelector,
        ConfigEntrySelectorConfig=DummyConfig,
        EntitySelector=DummySelector,
        EntitySelectorConfig=DummyConfig,
        NumberSelector=DummySelector,
        NumberSelectorConfig=DummyConfig,
        NumberSelectorMode=types.SimpleNamespace(BOX="box", SLIDER="slider"),
        SelectSelector=DummySelector,
        SelectSelectorConfig=DummyConfig,
        SelectSelectorMode=types.SimpleNamespace(DROPDOWN="dropdown"),
        BooleanSelector=DummySelector,
        TimeSelector=DummySelector,
        TextSelector=DummySelector,
    )
    mod(
        "homeassistant.helpers.sun",
        get_astral_event_date=lambda hass, event, d: (
            clock["now"].replace(hour=4, minute=0, second=0, microsecond=0)
            if event == "sunrise"
            else clock["now"].replace(hour=20, minute=0, second=0, microsecond=0)
        ),
    )

    util = mod("homeassistant.util")
    util.__path__ = []
    mod(
        "homeassistant.util.dt",
        now=lambda: clock["now"],
        as_local=lambda dt_obj: dt_obj,
        as_utc=lambda dt_obj: (
            dt_obj.astimezone(timezone.utc)
            if dt_obj.tzinfo is not None
            else dt_obj.replace(tzinfo=timezone.utc)
        ),
        parse_datetime=lambda s: datetime.fromisoformat(s) if _is_iso(s) else None,
    )
    mod("homeassistant.util.unit_conversion", TemperatureConverter=TemperatureConverter)
    return clock


def _is_iso(s: str) -> bool:
    try:
        datetime.fromisoformat(s)
        return True
    except Exception:
        return False


def make_event(old_state_val: str | None, new_state_val: str, entity_id: str = "lawn_mower.test"):
    old_st = FakeState(entity_id, old_state_val) if old_state_val is not None else None
    new_st = FakeState(entity_id, new_state_val)
    return sys.modules["homeassistant.core"].Event({"old_state": old_st, "new_state": new_st})
