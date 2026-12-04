"""Normalize reported OSM charger hardware consistently across map and analysis."""

import math
import re


CONNECTOR_FAMILIES = ("type2", "ccs", "chademo", "type1", "tesla", "other", "unknown")
POWER = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kW|MW|W)", re.IGNORECASE)
FAMILY_FOR_SOCKET = {
    # In the European extracts, OSM documents tesla_destination as a legacy Type 2 tag.
    "type2": "type2", "type2_cable": "type2", "tesla_destination": "type2",
    "type1": "type1", "type1_cable": "type1",
    "type1_combo": "ccs", "type2_combo": "ccs", "ccs": "ccs",
    "ccs1": "ccs", "ccs2": "ccs", "tesla_supercharger_ccs": "ccs",
    "chademo": "chademo", "tesla_standard": "tesla", "tesla_supercharger": "tesla",
    "nacs": "tesla",
}


def _integer(value):
    value = str(value).strip()
    if re.fullmatch(r"[0-9]{1,7}", value):
        return int(value)
    return None


def _power_kw(value):
    """Only compare unambiguous power values with an explicit unit."""
    outputs = []
    for part in str(value).split(";"):
        match = POWER.fullmatch(part.strip())
        if match:
            number, unit = match.groups()
            kw = float(number.replace(",", ".")) * {"w": 0.001, "kw": 1, "mw": 1000}[unit.lower()]
            if kw > 0 and math.isfinite(kw):
                outputs.append(kw)
    return max(outputs, default=None)


def charger_profile(tags):
    connectors = {}
    powers = []
    for key, value in tags.items():
        prefix, sep, rest = key.partition(":")
        if prefix != "socket" or not sep:
            continue
        kind, sep, prop = rest.partition(":")
        if not kind:
            continue
        declared = str(tags.get(f"socket:{kind}", "")).strip().lower()
        count = _integer(declared)
        if count == 0 or declared == "no":
            continue
        if not sep and (count is not None or declared == "yes"):
            connectors[kind] = count
        if prop == "output":
            power = _power_kw(value)
            if power is not None:
                connectors[kind] = count
                powers.append(power)
    for key in ("charging_station:output", "output"):
        power = _power_kw(tags.get(key))
        if power is not None:
            powers.append(power)
    return {"capacity": _integer(tags.get("capacity")), "max_power_kw": max(powers, default=None),
            "connectors": connectors}


def families_for_sockets(sockets):
    """A site can report multiple families. Unknown applies only to unclassified sites."""
    families = frozenset(FAMILY_FOR_SOCKET.get(kind.lower(), "other")
                         for kind in sockets if kind.lower() != "unknown")
    return families or frozenset({"unknown"})


def connector_families(tags):
    """Positive count, yes or documented positive output establishes socket presence."""
    return families_for_sockets(charger_profile(tags)["connectors"])
