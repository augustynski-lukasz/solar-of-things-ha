"""Payload parsing: the API's shapes turned into plain numbers.

Pure functions only — no session, no Home Assistant — so every mapping rule can
be tested against a captured payload.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .const import ENERGY_FLOW_RULES

_POWER_UNIT_SCALE: dict[str, float] = {"w": 1.0, "kw": 1000.0}

_AC_OUTPUT_UNIT_KEYS: tuple[str, ...] = (
    "acOutputActivePower",
    "outputActivePower",
    "loadActivePower",
)


def _coerce_number(value: Any) -> float | None:
    """Best-effort conversion of an API field value to a float.

    The energy-flow payload has only been observed second-hand (issue #7), so
    accept every shape this portal is known to use elsewhere: a bare number, a
    numeric string, a latest-wins list (as the time-series endpoint returns), or
    a {"value": ...} wrapper.  Anything unrecognised yields None so the caller
    leaves the sensor untouched instead of publishing a garbage reading.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    if isinstance(value, list):
        for item in reversed(value):
            number = _coerce_number(item)
            if number is not None:
                return number
        return None
    if isinstance(value, dict):
        for key in ("value", "val", "latest"):
            if key in value:
                return _coerce_number(value[key])
    return None


def _parse_sample_time(value: str) -> datetime | None:
    """Parse an API sample timestamp ("...Z" or ISO with offset)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_expiry(value: str | None) -> datetime | None:
    """Return an aware UTC datetime from an ISO-8601 string, or None."""
    if not value:
        return None
    try:
        # Python 3.7+ fromisoformat doesn't handle trailing 'Z'
        cleaned = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _scaled_number(raw: Any, scale: float | None) -> float | None:
    """Coerce one energy-flow field and convert it into the sensor's unit.

    A W/kW ``unit`` tag on the field itself always wins over the rule's
    table scale — several models ship the same key in different units (#24),
    and the payload's own tag is the only thing that is never wrong about it.
    ``scale=None`` marks a rule that is ONLY safe with such a tag: an untagged
    value is skipped rather than guessed.
    """
    number = _coerce_number(raw)
    if number is None:
        return None
    unit = raw.get("unit") if isinstance(raw, dict) else None
    if isinstance(unit, str) and unit.strip().lower() in _POWER_UNIT_SCALE:
        return number * _POWER_UNIT_SCALE[unit.strip().lower()]
    if scale is None:
        return None
    return number * scale


def _flatten_flow_cards(payload: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    """Merge the per-flow summary cards into the flat ``fields`` mapping.

    Some firmware (EASUN RWB1-04, #35) only reports PV power on the
    ``pvPanelFlow`` card — {"key": "generationPower", "value": {"unit": "kW",
    "value": 0.356}} — and never in ``deviceAttributeState.fields``.  Cards
    only fill keys the flat mapping lacks.
    """
    merged = dict(fields)
    for card_name, card in payload.items():
        if not card_name.endswith("Flow") or not isinstance(card, dict):
            continue
        value = card.get("value")
        if not isinstance(value, dict):
            continue
        key = card.get("key") or value.get("key")
        if isinstance(key, str) and key and merged.get(key) is None:
            merged[key] = value
    return merged


def _describe_summary_properties(data: Any, month_key: str) -> list[str]:
    """One "key [unit] value (real|padded)" entry per property, for debug logs."""
    payload = data.get("data") if isinstance(data, dict) else None
    props = payload.get("properties") if isinstance(payload, dict) else None
    out: list[str] = []
    for item in props if isinstance(props, list) else []:
        prop = item.get("property") if isinstance(item, dict) else None
        if not isinstance(prop, dict):
            continue
        point = next(
            (
                p for p in item.get("timePoints") or []
                if isinstance(p, dict) and p.get("time") == month_key
            ),
            {},
        )
        real = "real" if point.get("isRealValue") is not False else "padded"
        out.append(
            f"{prop.get('key')} [{prop.get('unit')}] {point.get('value')} ({real})"
        )
    return out


def parse_monthly_summary(data: Any, month_key: str) -> dict[str, float]:
    """Return {propertyKey: value} for *month_key* from a yearly summary.

    Real shape (owner's Sumry stations, 2026-10-15)::

        data.properties[] = {
            "property": {"key": "pvGeneratedEnergy", "unit": "kWh", ...},
            "timePoints": [{"time": "2026-10", "value": 49.839,
                            "isRealValue": true}, ...],
        }

    Points flagged ``isRealValue: false`` are skipped: the portal pads empty
    months, and metrics a station never records, with value 0, and
    publishing those as 0 kWh is what left every Monthly sensor at 0.
    Pure function, no I/O.
    """
    payload = data.get("data") if isinstance(data, dict) else None
    props = payload.get("properties") if isinstance(payload, dict) else None
    result: dict[str, float] = {}
    for item in props if isinstance(props, list) else []:
        if not isinstance(item, dict):
            continue
        prop = item.get("property")
        key = prop.get("key") if isinstance(prop, dict) else None
        points = item.get("timePoints")
        if not isinstance(key, str) or not isinstance(points, list):
            continue
        for point in points:
            if not isinstance(point, dict) or point.get("time") != month_key:
                continue
            if point.get("isRealValue") is not False:
                number = _coerce_number(point.get("value"))
                if number is not None:
                    result[key] = number
            break
    return result


def map_energy_flow_fields(fields: Any) -> dict[str, float]:
    """Translate an energy-flow ``fields`` mapping into canonical sensor keys.

    Pure function: no network access and no instance state, so it can be tested
    directly.  Applies ENERGY_FLOW_RULES in declaration order and returns only
    the keys it could actually resolve — the caller merges the result without
    clobbering better data from the time-series endpoint.
    """
    if not isinstance(fields, dict) or not fields:
        return {}

    mapped: dict[str, float] = {}

    for canonical, rules in ENERGY_FLOW_RULES.items():
        for mode, sources, scale in rules:
            if mode in ("sum", "clamp_pos", "clamp_neg"):
                values = [
                    number
                    for source in sources
                    if (number := _scaled_number(fields.get(source), scale)) is not None
                ]
                if values:
                    total = sum(values)
                    if mode == "clamp_pos":
                        # Positive/export half of a signed field (e.g. mains
                        # power going positive = feeding back to the grid).
                        total = max(0.0, total)
                    elif mode == "clamp_neg":
                        # Negative/import half of the same signed field,
                        # flipped positive for display (e.g. mains power
                        # going negative = drawing from the grid).
                        total = max(0.0, -total)
                    mapped[canonical] = total
            else:  # "first" — first present source field wins
                for source in sources:
                    number = _scaled_number(fields.get(source), scale)
                    if number is not None:
                        mapped[canonical] = number
                        break
            if canonical in mapped:
                break

    return mapped


def split_pv_strings(fields: Any) -> dict[str, float]:
    """Per-string PV readings for dual-MPPT firmware that names MPPT1 ``pv*``.

    Datouboss HPVINV04 (#22, #51) reports MPPT1 as ``pvVoltage`` / ``pvPower``
    (no "1") and MPPT2 as ``pv2Voltage`` / ``pv2Power``.  Its time-series
    ``pvPower`` therefore feeds PV Input Power with MPPT1 only (the HPVINV02
    alias from #13, where ``pvPower`` is the device total).

    Returns:
      * ``pvInputVoltage`` / ``pv2InputVoltage`` when ``pv2Voltage`` is present
        and both are tagged V.  Requiring pv2Voltage keeps single-string models
        (Manyi #49, Gospower #41: ``pvVoltage`` only) unchanged.
      * ``pv1InputPower`` / ``pv2InputPower`` / ``pvInputPower`` only when the
        device's own aggregate confirms the split: tagged ``generationPower``
        equals ``pvPower + pv2Power`` (within 2 % or 10 W).  That check is what
        tells "pvPower = MPPT1" apart from "pvPower = total", so a device where
        pvPower is already the total is never double-counted.

    Pure function, no I/O.  Empty dict when nothing is confirmed.
    """
    if not isinstance(fields, dict):
        return {}
    out: dict[str, float] = {}

    def _volts(key: str) -> float | None:
        raw = fields.get(key)
        tag = raw.get("unit") if isinstance(raw, dict) else None
        if not (isinstance(tag, str) and tag.strip().lower() == "v"):
            return None
        return _coerce_number(raw)

    v1, v2 = _volts("pvVoltage"), _volts("pv2Voltage")
    if v1 is not None and v2 is not None:
        out["pvInputVoltage"] = v1
        out["pv2InputVoltage"] = v2

    p1 = _scaled_number(fields.get("pvPower"), None)
    p2 = _scaled_number(fields.get("pv2Power"), None)
    total = _scaled_number(fields.get("generationPower"), None)
    if p1 is not None and p2 is not None and total is not None:
        if abs(total - (p1 + p2)) <= max(10.0, 0.02 * abs(total)):
            out["pv1InputPower"] = p1
            out["pv2InputPower"] = p2
            out["pvInputPower"] = p1 + p2
    return out


def sum_real_points(data: Any, prop_key: str) -> float | None:
    """Sum every real (``isRealValue`` not false) point of one summary property.

    Used for lifetime totals from the per-year "total" summary.  None when the
    property is absent or has no real point, so a padded series reads unknown.
    """
    payload = data.get("data") if isinstance(data, dict) else None
    props = payload.get("properties") if isinstance(payload, dict) else None
    for item in props if isinstance(props, list) else []:
        prop = item.get("property") if isinstance(item, dict) else None
        if not isinstance(prop, dict) or prop.get("key") != prop_key:
            continue
        values = [
            n for p in item.get("timePoints") or []
            if isinstance(p, dict) and p.get("isRealValue") is not False
            and (n := _coerce_number(p.get("value"))) is not None
        ]
        return sum(values) if values else None
    return None


#: Readings the device itself reports, as opposed to the ones derived from
#: them (batteryPower, gridPower, loadPower).  The fallback probe asks "did the
#: time series carry any real measurement?", so a computed key must never
#: answer yes — loadPower in particular only exists after we have computed it.
REPORTED_READING_KEYS: tuple[str, ...] = (
    "pvInputPower",
    "acOutputActivePower",
    "batterySOC",
)


def has_realtime_values(values: Any) -> bool:
    """Return True if any device-reported realtime key carries a number."""
    if not isinstance(values, dict):
        return False
    return any(
        _coerce_number(values.get(key)) is not None for key in REPORTED_READING_KEYS
    )


def missing_realtime_keys(values: Any) -> list[str]:
    """Return the device-reported realtime keys that carry no usable number."""
    if not isinstance(values, dict):
        return list(REPORTED_READING_KEYS)
    return [
        key for key in REPORTED_READING_KEYS if _coerce_number(values.get(key)) is None
    ]
