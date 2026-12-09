"""Sensor platform for Solar of Things integration."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .attributes import build_specs, sensor_definitions
from .device import inverter_device_info
from .const import (
    DOMAIN,
    LEGACY_CORE_KEYS,
    ENERGY_FLOW_EXTRA_SENSORS,
    SENSOR_DEFINITIONS,
    STATION_SENSOR_PREFIXES,
)

_LOGGER = logging.getLogger(__name__)


def _device_definitions(
    catalogue: Any,
    voltage_family: int | None = None,
    supported_keys: set[str] | None = None,
) -> dict[str, dict]:
    """Sensor definitions for one device.

    The catalogue is the source of truth: it lists exactly the attributes this
    firmware reports.  The static table is only a fallback for the window
    between setup and the first successful discovery.
    """
    legacy = {
        key: definition
        for key, definition in SENSOR_DEFINITIONS.items()
        if not key.startswith(STATION_SENSOR_PREFIXES)
        and (
            supported_keys is None
            # Canonical keys the integration derives itself (batterySOC,
            # loadPower) never appear in state/latest but are real readings.
            or key in LEGACY_CORE_KEYS
            or key in supported_keys
        )
    }
    if catalogue is None:
        return legacy

    # Union, not replacement.  The catalogue and the time-series endpoint use
    # different vocabularies — the catalogue calls a reading "batteryCapacity"
    # while the series (and every existing entity) calls it "batterySOC" — so
    # a catalogue-only set would silently drop entities that already work.
    definitions = sensor_definitions(
        build_specs(catalogue, voltage_family, supported_keys).values()
    )
    for key, definition in legacy.items():
        definitions.setdefault(key, definition)
    return definitions or legacy

# Map sensor key → translation_key (snake_case)
_TRANSLATION_KEYS: dict[str, str] = {
    "pvInputPower": "pv_input_power",
    "acOutputActivePower": "ac_output_active_power",
    "batteryDischargeCurrent": "battery_discharge_current",
    "batteryChargingCurrent": "battery_charging_current",
    "batteryVoltage": "battery_voltage",
    "batteryPower": "battery_power",
    "batterySOC": "battery_soc",
    "feedInPower": "feed_in_power",
    "gridPower": "grid_power",
    "loadPower": "load_power",
    "pv1InputPower": "pv1_input_power",
    "pv2InputPower": "pv2_input_power",
    "pvInputVoltage": "pv1_input_voltage",
    "pv2InputVoltage": "pv2_input_voltage",
    "acInputVoltage": "ac_input_voltage",
    "monthly_pv_generated": "monthly_pv_generated",
    "monthly_grid_import": "monthly_grid_import",
    "monthly_total_consumption": "monthly_total_consumption",
    "monthly_solar_percentage": "monthly_solar_percentage",
    "daily_pv_generated": "daily_pv_generated",
    "yearly_pv_generated": "yearly_pv_generated",
    "lifetime_pv_generated": "lifetime_pv_generated",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Solar of Things sensors."""

    data = hass.data[DOMAIN][entry.entry_id]
    station_id: str = data["station_id"]
    device_coordinators = data["device_coordinators"]
    station_coordinator = data["station_coordinator"]

    entities: list[SensorEntity] = []
    catalogues: dict[str, Any] = data.get("catalogues") or {}
    voltage_family = data.get("voltage_family")
    supported_keys = data.get("supported_keys")

    # Per-device sensors
    for device_id, coordinator in device_coordinators.items():
        device_name = (coordinator.device_meta or {}).get("name") or device_id

        definitions = _device_definitions(
            catalogues.get(device_id), voltage_family, supported_keys
        )
        for key, definition in definitions.items():
            entities.append(
                SolarOfThingsDeviceSensor(
                    coordinator=coordinator,
                    station_id=station_id,
                    device_id=device_id,
                    device_name=device_name,
                    sensor_key=key,
                    sensor_definition=definition,
                )
            )

        # Legacy path, kept for entries that have no catalogue yet (first run
        # before discovery completes, or an API that refused the request).
        if not catalogues.get(device_id):
            extras = ((coordinator.data or {}).get("time_series") or {}).get("extras") or {}
            for key in ENERGY_FLOW_EXTRA_SENSORS:
                if key in extras:
                    entities.append(
                        SolarOfThingsExtraSensor(
                            coordinator=coordinator,
                            station_id=station_id,
                            device_id=device_id,
                            device_name=device_name,
                            sensor_key=key,
                        )
                    )

    # Station-level summary sensors
    if station_coordinator:
        for key, definition in SENSOR_DEFINITIONS.items():
            if not key.startswith(STATION_SENSOR_PREFIXES):
                continue

            entities.append(
                SolarOfThingsStationMonthlySensor(
                    coordinator=station_coordinator,
                    station_id=station_id,
                    sensor_key=key,
                    sensor_definition=definition,
                )
            )

    async_add_entities(entities)


class SolarOfThingsDeviceSensor(CoordinatorEntity, SensorEntity):
    """Per-device telemetry sensor."""

    def __init__(
        self,
        coordinator,
        station_id: str,
        device_id: str,
        device_name: str,
        sensor_key: str,
        sensor_definition: dict,
    ) -> None:
        super().__init__(coordinator)

        self._station_id = station_id
        self._device_id = device_id
        self._device_name = device_name
        self._sensor_key = sensor_key
        self._sensor_definition = sensor_definition

        self._attr_has_entity_name = True
        # Catalogue entities carry the vendor's own label; the translation
        # table only exists for the integration's legacy keys, and applying it
        # to catalogue keys renamed "AC input voltage" back to "Grid Voltage".
        self._attr_translation_key = (
            None
            if "source" in sensor_definition
            else _TRANSLATION_KEYS.get(sensor_key)
        )
        # Fallback name if no translation key
        if not self._attr_translation_key:
            # has_entity_name is True: Home Assistant composes the device name
            # with this one for both the friendly name and the entity id, so
            # repeating the device name here produced
            # sensor.<device>_<device>_<attribute>.
            self._attr_name = sensor_definition["name"]
        self._attr_unique_id = f"{DOMAIN}_{station_id}_{device_id}_{sensor_key}"
        self._attr_icon = sensor_definition.get("icon")

        unit = sensor_definition.get("unit")
        declared_class = sensor_definition.get("device_class")
        self._attr_entity_registry_enabled_default = sensor_definition.get("enabled_default", True)
        if declared_class == "enum":
            # Unit-less reading with labels in the catalogue (Working Mode,
            # Battery Status, flags).  An enum sensor must not carry a
            # state_class, hence the separate branch.
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = list(sensor_definition.get("options") or [])
        elif declared_class:
            # Catalogue-driven entity: the device class comes from the vendor's
            # unit tag (attributes.UNIT_DEVICE_CLASS), so units Home Assistant
            # knows natively but this class never handled — kW, kVA, mV, min —
            # are published with their real unit instead of being dropped.
            try:
                self._attr_device_class = SensorDeviceClass(declared_class)
            except ValueError:
                self._attr_device_class = None
            if unit:
                self._attr_native_unit_of_measurement = unit
            self._attr_state_class = (
                SensorStateClass.TOTAL_INCREASING
                if declared_class == "energy"
                else SensorStateClass.MEASUREMENT
            )
        elif unit == "W":
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif unit == "kWh":
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        elif unit == "A":
            self._attr_device_class = SensorDeviceClass.CURRENT
            self._attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif unit == "V":
            self._attr_device_class = SensorDeviceClass.VOLTAGE
            self._attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif unit == "°C":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif unit == "Hz":
            self._attr_device_class = SensorDeviceClass.FREQUENCY
            self._attr_native_unit_of_measurement = UnitOfFrequency.HERTZ
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif unit == "%":
            if "battery" in sensor_key.lower():
                self._attr_device_class = SensorDeviceClass.BATTERY
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def device_info(self):
        return inverter_device_info(
            self.hass,
            self.platform.config_entry.entry_id if self.platform and self.platform.config_entry else None,
            self._station_id,
            self._device_id,
            self._device_name,
            (self.coordinator.data.get("device_meta") or {}).get("model") if self.coordinator.data else None,
        )

    @property
    def native_value(self):
        definition = self._sensor_definition or {}
        if definition.get("source") == "settings":
            # Config mirror (CATALOGUE_CRITICAL_STATS): the value lives in the
            # settings cache, never in the time series.
            settings = (self.coordinator.data or {}).get("settings") or {}
            entry = settings.get(self._sensor_key)
            raw = entry.get("value") if isinstance(entry, dict) else entry
            if raw is None:
                return None
            try:
                return round(float(raw), 2)
            except (TypeError, ValueError):
                return None

        ts = (self.coordinator.data or {}).get("time_series") or {}
        val = ts.get(self._sensor_key)
        if val is None:
            return None

        choices = definition.get("choices") or {}
        if choices:
            # Catalogue labels are keyed by the raw value ("0"/"1"), which the
            # API may send as a number or a string.
            raw = str(val).strip()
            return choices.get(raw) or choices.get(raw.removesuffix(".0")) or str(val)

        try:
            return round(float(val), 2)
        except (TypeError, ValueError):
            # Versions, identifiers and other string readings.
            return str(val)


class SolarOfThingsStationMonthlySensor(CoordinatorEntity, SensorEntity):
    """Station-level monthly summary sensor."""

    def __init__(
        self,
        coordinator,
        station_id: str,
        sensor_key: str,
        sensor_definition: dict,
    ) -> None:
        super().__init__(coordinator)

        self._station_id = station_id
        self._sensor_key = sensor_key
        self._sensor_definition = sensor_definition

        self._attr_has_entity_name = True
        self._attr_translation_key = _TRANSLATION_KEYS.get(sensor_key)
        if not self._attr_translation_key:
            self._attr_name = f"Station {station_id} {sensor_definition['name']}"
        self._attr_unique_id = f"{DOMAIN}_{station_id}_{sensor_key}"
        self._attr_icon = sensor_definition.get("icon")

        unit = sensor_definition.get("unit")
        if unit == "kWh":
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            # Monthly keeps its historic TOTAL (changing it would alter
            # existing statistics); the new daily/yearly/lifetime counters
            # only grow or reset to 0, which TOTAL_INCREASING handles.
            self._attr_state_class = (
                SensorStateClass.TOTAL
                if sensor_key.startswith("monthly_")
                else SensorStateClass.TOTAL_INCREASING
            )
        elif unit == "%":
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._station_id)},
            "name": f"Solar Station {self._station_id}",
            "manufacturer": "Siseli",
            "model": "Station",
        }

    @property
    def native_value(self):
        monthly = (self.coordinator.data or {}).get("monthly") or {}
        val = monthly.get(self._sensor_key)
        if val is None:
            return None
        try:
            return round(float(val), 2)
        except Exception:
            return None


class SolarOfThingsExtraSensor(SolarOfThingsDeviceSensor):
    """Unit-tagged energy-flow field published under its own key (#41)."""

    def __init__(
        self,
        coordinator,
        station_id: str,
        device_id: str,
        device_name: str,
        sensor_key: str,
    ) -> None:
        name, unit, _factors, icon = ENERGY_FLOW_EXTRA_SENSORS[sensor_key]
        super().__init__(
            coordinator=coordinator,
            station_id=station_id,
            device_id=device_id,
            device_name=device_name,
            sensor_key=sensor_key,
            sensor_definition={"name": name, "unit": unit, "icon": icon},
        )
        # No translation key: name comes straight from the table.
        self._attr_translation_key = None
        self._attr_name = name

    @property
    def native_value(self):
        extras = ((self.coordinator.data or {}).get("time_series") or {}).get("extras") or {}
        val = extras.get(self._sensor_key)
        if val is None:
            return None
        try:
            return round(float(val), 2)
        except Exception:
            return None
