"""Catalogue-driven entity discovery for Solar of Things.

The vendor exposes the full attribute catalogue for a device at
``/apis/device/query/attribute/group``.  Every attribute carries the flags the
portal itself uses to decide what is a reading and what is a setting:

``isStateAttribute``        a live reading (voltage, power, temperature, ...)
``isConfigAttribute``       a setting
``isWritableConfigAttribute`` that setting can be changed
``enumValues``              the allowed values, with the labels the app shows
``unit``                    the measurement unit, when there is one

This module turns that payload into :class:`EntitySpec` objects.  It is
deliberately free of Home Assistant imports and of I/O: parsing and
classification are pure functions, so they can be unit-tested against a
captured payload without a running instance.

Design rules (see the project README):

* The catalogue decides *which* entities exist — never a hardcoded key list.
* A setting becomes a writable entity only when its key also appears in
  ``CATALOGUE_LIMITS``.  Unknown settings are published read-only and
  disabled, so a firmware we have never seen cannot grow a control whose
  range nobody validated.
* Entity names follow the vendor's own label (the one the portal shows),
  except for keys that already have a live entity in the field — those keep
  their historical name so entity ids, and with them the recorder history,
  survive the migration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .const import (
    CATALOGUE_BATTERY_VOLTAGE_LIMITS_24V,
    CATALOGUE_RENDER_DETAILS,
    CATALOGUE_RENDER_SETTINGS,
    CATALOGUE_CRITICAL_STATS,
    CATALOGUE_DISABLED_GROUPS,
    CATALOGUE_DISABLED_PREFIXES,
    CATALOGUE_FORBIDDEN_KEYS,
    CATALOGUE_LIMITS,
    CATALOGUE_SKIP_KEYS,
    CATALOGUE_WINDOW_KEYS,
    SENSOR_DEFINITIONS,
    STATION_SENSOR_PREFIXES,
    UNIT_DEVICE_CLASS,
)

PLATFORM_SENSOR = "sensor"
PLATFORM_NUMBER = "number"
PLATFORM_SELECT = "select"
PLATFORM_SWITCH = "switch"
PLATFORM_TEXT = "text"

#: Keys the integration already publishes under its own name.  Reusing those
#: names keeps the entity ids stable across the migration — an entity id is
#: derived from the name on first creation only, but a *changed* name still
#: renames the entity in the UI and looks like churn to the user.
#: Kept for the legacy-only keys (the six the integration derives itself);
#: catalogue attributes take their name from the portal.
LEGACY_NAMES: dict[str, str] = {
    key: definition["name"]
    for key, definition in SENSOR_DEFINITIONS.items()
    if isinstance(definition, dict) and definition.get("name")
}


@dataclass(frozen=True)
class Attribute:
    """One attribute from the device catalogue."""

    key: str
    name: str
    unit: str
    group: str
    order: int
    value_type: int
    enum_values: tuple[tuple[str, str], ...]
    is_state: bool
    is_config: bool
    is_writable: bool
    is_readable: bool
    render_in: int | None = None


@dataclass(frozen=True)
class EntitySpec:
    """What the platforms should create for one catalogue attribute."""

    key: str
    platform: str
    name: str
    unit: str | None = None
    device_class: str | None = None
    icon: str | None = None
    enabled_default: bool = True
    options: tuple[str, ...] | None = None
    choices: tuple[tuple[str, str], ...] = ()
    limits: tuple[float, float, float] | None = None
    read_only: bool = True
    source: str = "time_series"      # or "settings" for a config mirror


@dataclass(frozen=True)
class Catalogue:
    """A parsed device catalogue plus the protocol it was captured from."""

    protocol: str
    attributes: tuple[Attribute, ...] = ()

    def by_key(self) -> dict[str, Attribute]:
        return {attribute.key: attribute for attribute in self.attributes}

    def state_keys(self) -> tuple[str, ...]:
        """Keys worth requesting from the time-series endpoint.

        Unit-less readings are included: flags, modes and counters ("Battery
        Not Connected", "Working Mode") are data the portal displays, so they
        have to be requested like any other reading.
        """
        return tuple(
            attribute.key
            for attribute in self.attributes
            if attribute.is_state and attribute.key not in CATALOGUE_SKIP_KEYS
        )


def _coerce_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _enum_pairs(raw: Any) -> tuple[tuple[str, str], ...]:
    """Return ((value, label), ...) from the nested ``enumValues`` payload."""
    pairs: list[tuple[str, str]] = []
    if not isinstance(raw, list):
        return ()
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        value = entry.get("value")
        label = entry.get("localeText") or entry.get("text") or ""
        if value is None:
            continue
        pairs.append((str(value), str(label)))
    return tuple(pairs)


def parse_catalogue(payload: Any) -> Catalogue:
    """Build a :class:`Catalogue` from the raw ``attribute/group`` response.

    Accepts either the whole API envelope or its ``data`` block; anything
    unexpected yields an empty catalogue rather than raising, so a broken
    response degrades to "no entities" instead of a failed setup.
    """
    if not isinstance(payload, dict):
        return Catalogue(protocol="")

    data = payload.get("data")
    if not isinstance(data, dict):
        data = payload
    protocol = _coerce_str(data.get("gatherProtocolVersionId"))
    groups = data.get("attributesGroups")
    if not isinstance(groups, list):
        return Catalogue(protocol=protocol)

    attributes: list[Attribute] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        group_name = _coerce_str(group.get("name"))
        for raw in group.get("attributes") or []:
            if not isinstance(raw, dict):
                continue
            key = _coerce_str(raw.get("key"))
            if not key:
                continue
            attributes.append(
                Attribute(
                    key=key,
                    name=_coerce_str(raw.get("nameDisplay")) or _coerce_str(raw.get("name")) or key,
                    unit=_coerce_str(raw.get("unit")),
                    group=group_name,
                    order=int(raw.get("orderNumber") or 0),
                    value_type=int(raw.get("valueType") or 0),
                    enum_values=_enum_pairs(raw.get("enumValues")),
                    is_state=bool(raw.get("isStateAttribute")),
                    is_config=bool(raw.get("isConfigAttribute")),
                    is_writable=bool(raw.get("isWritableConfigAttribute")),
                    is_readable=bool(raw.get("isReadableConfigAttribute")),
                    render_in=int(raw["renderIn"]) if raw.get("renderIn") is not None else None,
                )
            )
    return Catalogue(protocol=protocol, attributes=tuple(attributes))


def _is_disabled_by_default(attribute: Attribute) -> bool:
    if attribute.group in CATALOGUE_DISABLED_GROUPS:
        return True
    return any(attribute.key.startswith(prefix) for prefix in CATALOGUE_DISABLED_PREFIXES)


def detect_voltage_family(settings: Any) -> int | None:
    """Return 24 or 48 from the pack's own constant-charging voltage.

    Guessing the family from a model name would be another table to maintain;
    the device already tells us, and when it does not the answer is ``None`` —
    which means "no voltage controls", never a default.
    """
    if not isinstance(settings, dict):
        return None
    entry = settings.get("batteryConstantChargingVoltageSetting")
    raw = entry.get("value") if isinstance(entry, dict) else entry
    try:
        voltage = float(raw)
    except (TypeError, ValueError):
        return None
    if 20.0 <= voltage <= 32.0:
        return 24
    if 40.0 <= voltage <= 62.0:
        return 48
    return None


def limits_for(key: str, voltage_family: int | None) -> tuple[float, float, float] | None:
    """Ranges a writable setting may be offered with, or None to stay read-only."""
    limits = CATALOGUE_LIMITS.get(key)
    if limits is not None:
        return limits
    base = CATALOGUE_BATTERY_VOLTAGE_LIMITS_24V.get(key)
    if base is None or voltage_family is None:
        return None
    scale = voltage_family / 24.0
    low, high, step = base
    return (round(low * scale, 2), round(high * scale, 2), step)


def _display_name(attribute: Attribute) -> str:
    """Vendor label, so Home Assistant reads like the portal.

    The integration used to keep its own names for keys it already published
    ("Grid Voltage" for acInputVoltage), which made the entity list impossible
    to compare with the app.  Entity ids therefore follow the vendor label.
    """
    return attribute.name or attribute.key


def _unit_info(attribute: Attribute) -> tuple[str | None, str | None]:
    """Map the vendor unit tag onto (unit, device_class)."""
    tag = attribute.unit.strip()
    if not tag:
        return None, None
    mapped = UNIT_DEVICE_CLASS.get(tag.lower())
    if mapped is None:
        # Unknown unit: keep it verbatim, publish without a device class.
        return tag, None
    unit, device_class = mapped
    return unit, device_class


def classify(attribute: Attribute, voltage_family: int | None = None) -> EntitySpec | None:
    """Decide what — if anything — this attribute should become."""
    if attribute.key in CATALOGUE_SKIP_KEYS:
        return None

    enabled = not _is_disabled_by_default(attribute)
    name = _display_name(attribute)
    unit, device_class = _unit_info(attribute)

    # ---- settings -------------------------------------------------------
    if attribute.is_config:
        # A setting the portal does not show in "Device Settings" is not a
        # setting of this model: the vendor's own UI hides it (parallel-mode
        # and dual-output switches on a unit that supports neither).
        if attribute.render_in is not None and not (
            attribute.render_in & CATALOGUE_RENDER_SETTINGS
        ):
            return None
        if not attribute.is_writable:
            # Readable but not writable: a diagnostic reading, nothing more.
            return EntitySpec(
                key=attribute.key,
                platform=PLATFORM_SENSOR,
                name=name,
                unit=unit,
                device_class=device_class,
                enabled_default=False,
                read_only=True,
                source="settings",
            )
        if attribute.key in CATALOGUE_FORBIDDEN_KEYS:
            # Rated voltage/frequency, battery type, remote switch: readable,
            # disabled, and never a control.  A wrong value here is not a
            # setting a user can undo from Home Assistant.
            return EntitySpec(
                key=attribute.key,
                platform=PLATFORM_SENSOR,
                name=name,
                unit=unit,
                device_class=device_class,
                enabled_default=False,
                read_only=True,
                source="settings",
            )
        if attribute.key in CATALOGUE_WINDOW_KEYS or "~" in (attribute.unit or ""):
            return EntitySpec(
                key=attribute.key,
                platform=PLATFORM_TEXT,
                name=name,
                enabled_default=enabled,
                read_only=False,
                source="settings",
            )
        if attribute.enum_values:
            platform = PLATFORM_SWITCH if len(attribute.enum_values) == 2 else PLATFORM_SELECT
            return EntitySpec(
                key=attribute.key,
                platform=platform,
                name=name,
                options=tuple(label for _value, label in attribute.enum_values),
                choices=attribute.enum_values,
                enabled_default=enabled,
                read_only=False,
                source="settings",
            )
        limits = limits_for(attribute.key, voltage_family)
        if limits is not None:
            return EntitySpec(
                key=attribute.key,
                platform=PLATFORM_NUMBER,
                name=name,
                unit=unit,
                device_class=device_class,
                limits=limits,
                enabled_default=enabled,
                read_only=False,
                source="settings",
            )
        # Writable, numeric, but nobody validated its range: never expose a
        # control for it.  A disabled read-only sensor still records history.
        return EntitySpec(
            key=attribute.key,
            platform=PLATFORM_SENSOR,
            name=name,
            unit=unit,
            device_class=device_class,
            enabled_default=False,
            read_only=True,
            source="settings",
        )

    # ---- readings -------------------------------------------------------
    if attribute.is_state:
        if unit is None:
            # The portal shows plenty of readings without a unit: flags
            # ("Battery Not Connected"), modes ("Working Mode"), versions and
            # counters ("Battery Number In Series").  They are published too —
            # as an enum sensor when the catalogue lists the labels, otherwise
            # as a plain value.
            if attribute.enum_values:
                return EntitySpec(
                    key=attribute.key,
                    platform=PLATFORM_SENSOR,
                    name=name,
                    device_class="enum",
                    options=tuple(label for _value, label in attribute.enum_values),
                    choices=attribute.enum_values,
                    enabled_default=enabled,
                    read_only=True,
                    source="time_series",
                )
            return EntitySpec(
                key=attribute.key,
                platform=PLATFORM_SENSOR,
                name=name,
                enabled_default=enabled,
                read_only=True,
                source="time_series",
            )
        return EntitySpec(
            key=attribute.key,
            platform=PLATFORM_SENSOR,
            name=name,
            unit=unit,
            device_class=device_class,
            enabled_default=enabled,
            read_only=True,
            source="time_series",
        )

    return None


def build_specs(
    catalogue: Catalogue,
    voltage_family: int | None = None,
    supported_keys: set[str] | None = None,
) -> dict[str, EntitySpec]:
    """Classify every attribute, keeping the first spec per key.

    ``supported_keys`` is the capability probe: the catalogue is the whole
    protocol, ``state/latest`` is what this model actually reports.  A state
    attribute missing from the probe is dropped — that is how a single-MPPT
    unit stops growing pv2 sensors.  Settings are unaffected: they are proven
    by the settings cache, not by the state stream.
    """
    specs: dict[str, EntitySpec] = {}
    for attribute in catalogue.attributes:
        if (
            supported_keys is not None
            and attribute.is_state
            and attribute.key not in supported_keys
        ):
            continue
        spec = classify(attribute, voltage_family)
        if spec is not None and spec.key not in specs:
            specs[spec.key] = spec
    # Settings that deserve a statistics-grade sensor of their own.  They are
    # fed from the settings cache, not from the time series, and stay disabled
    # by default so they do not clutter the device page.
    for key, (name, unit) in CATALOGUE_CRITICAL_STATS.items():
        if key in specs:
            continue
        specs[key] = EntitySpec(
            key=key,
            platform=PLATFORM_SENSOR,
            name=name,
            unit=unit,
            device_class=UNIT_DEVICE_CLASS.get(unit.lower(), (None, None))[1],
            enabled_default=False,
            read_only=True,
            source="settings",
        )
    return specs


def derived_specs() -> dict[str, EntitySpec]:
    """Readings the integration computes itself.

    ``pvInputPower``, ``batterySOC`` and friends never appear in the vendor's
    live payload — the portal calculates them, and so do we.  They live in
    ``SENSOR_DEFINITIONS`` only because there is nowhere else to describe them;
    the catalogue still wins wherever both name the same reading.
    """
    specs: dict[str, EntitySpec] = {}
    for key, definition in SENSOR_DEFINITIONS.items():
        if key.startswith(STATION_SENSOR_PREFIXES):
            continue
        unit = definition.get("unit")
        device_class = definition.get("device_class")
        if device_class is None and unit:
            device_class = UNIT_DEVICE_CLASS.get(unit.lower(), (None, None))[1]
        if device_class is None and unit == "%" and "battery" in key.lower():
            device_class = "battery"
        specs[key] = EntitySpec(
            key=key,
            platform=PLATFORM_SENSOR,
            name=definition.get("name") or key,
            unit=unit,
            device_class=device_class,
            icon=definition.get("icon"),
            enabled_default=True,
            read_only=True,
            source="derived",
        )
    return specs


def station_specs() -> dict[str, EntitySpec]:
    """Station-level summary readings (daily, monthly, yearly, lifetime)."""
    specs: dict[str, EntitySpec] = {}
    for key, definition in SENSOR_DEFINITIONS.items():
        if not key.startswith(STATION_SENSOR_PREFIXES):
            continue
        specs[key] = EntitySpec(
            key=key,
            platform=PLATFORM_SENSOR,
            name=definition.get("name") or key,
            unit=definition.get("unit"),
            device_class=definition.get("device_class"),
            icon=definition.get("icon"),
            enabled_default=True,
            read_only=True,
            source="station",
        )
    return specs


def merge_sticky(previous: dict[str, Any], fresh: dict[str, Any]) -> dict[str, Any]:
    """Keep the last known value for keys the current poll did not carry.

    The poll asks only for samples newer than the last one, so a slowly
    updated attribute (PV power, battery capacity) simply has no row in most
    responses.  Publishing None for it would flip the entity to "unknown"
    between samples even though nothing about it changed.
    """
    merged = dict(previous or {})
    for key, value in (fresh or {}).items():
        if value is not None:
            merged[key] = value
    return merged
