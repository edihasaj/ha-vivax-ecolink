"""Decoder for verified VIVAX KJRH-120L C3 cloud frames."""

from __future__ import annotations

from .models import VivaxTelemetry

DEVICE_TYPE_C3 = 0xC3
IDENTITY_TRAILER = b"\x19\x21W"


class ProtocolError(ValueError):
    """Raised when a response is not a supported VIVAX C3 frame."""


def short_query(subtype: int) -> str:
    """Build the short query accepted by the KJRH-120L cloud bridge."""
    if not 0 <= subtype <= 0xFF:
        raise ValueError("subtype must fit in one byte")
    return f"ffff{subtype:02x}{subtype:02x}{subtype:02x}ff"


def zone1_power_command(enabled: bool) -> str:
    """Encode only Zone-1 power using the 17100003 vendor codec's field 0."""
    if type(enabled) is not bool:
        raise ValueError("Zone-1 power must be a boolean")
    return f"000001{int(enabled):02x}ff"


def validate_power_ack(response_hex: str, enabled: bool) -> None:
    """Require a checksummed C3 control response echoing the requested field."""
    try:
        raw = bytes.fromhex(response_hex.replace(",", " "))
    except ValueError as err:
        raise ProtocolError("Power acknowledgement is not hexadecimal") from err
    if len(raw) != 16:
        raise ProtocolError(
            f"Power acknowledgement has an unexpected length ({len(raw)} bytes)"
        )
    if (
        raw[0] != 0xAA
        or raw[1] != len(raw) - 1
        or raw[2] != DEVICE_TYPE_C3
        or raw[9] != 0x02
    ):
        raise ProtocolError("Power acknowledgement is not a C3 control frame")
    if sum(raw[1:]) & 0xFF:
        raise ProtocolError("Power acknowledgement checksum is invalid")
    if raw[10:-1] != bytes.fromhex(zone1_power_command(enabled)):
        raise ProtocolError("Power acknowledgement does not match Zone-1 power")


def decode_cloud_payload(response_hex: str, expected_subtype: int) -> bytes:
    """Remove the outer C3 frame and VIVAX declared-length envelope."""
    try:
        raw = bytes.fromhex(response_hex.replace(",", " "))
    except ValueError as err:
        raise ProtocolError("Cloud response is not hexadecimal") from err

    if len(raw) < 20:
        raise ProtocolError("Cloud response is truncated")
    if raw[0] != 0xAA or raw[2] != DEVICE_TYPE_C3:
        raise ProtocolError("Cloud response is not a C3 frame")

    body = raw[10:-1]
    if len(body) < 9 or body[0] != expected_subtype or body[1] != 0xFE:
        raise ProtocolError("Cloud response has an unexpected subtype")

    declared_length = int.from_bytes(body[6:8], "big")
    payload = body[8:-1]
    if len(payload) != declared_length:
        raise ProtocolError(
            f"Payload length {len(payload)} does not match {declared_length}"
        )
    return payload


def decode_temperature(value: int) -> float | None:
    """Decode the KJRH-120L vendor codec 'temp' byte.

    Matches T_0000_C3_17100003_2024011601.lua (``value_type == "temp"``):
    add 60 and wrap values >= 0x80 by subtracting 256 (0xC4 -> 0 °C,
    0xC8 -> 4 °C, 0xEB -> 39 °C, 0xC3 -> -1 °C, 0x02 -> 62 °C, 0x7F -> None).
    """
    if value == 0x7F:
        return None
    temp = value + 60
    if temp >= 0x80:
        temp -= 256
    return float(temp)


def _decode_ascii_field(raw: bytes) -> str:
    """Extract printable ASCII characters from an 0xFF/0x00-padded vendor string."""
    cleaned = bytearray()
    for byte in raw:
        if byte in (0x00, 0xFF):
            break
        if 0x20 <= byte <= 0x7E:
            cleaned.append(byte)
    return cleaned.decode("ascii").strip()


def decode_error_code(status: bytes, unit: bytes) -> str:
    """Return the active controller fault/protection code, or 'none' when clean."""
    inactive = {"", "/", "0", "00", "none", "None"}
    if len(status) >= 62:
        code_str = _decode_ascii_field(status[50:62])
        if code_str not in inactive:
            return code_str
    if len(status) >= 67:
        new_code = _decode_ascii_field(status[62:67])
        if new_code not in inactive:
            return new_code
    if len(status) > 42 and status[42] not in (0, 0xFF):
        return f"ERR-{status[42]}"
    if len(unit) > 14 and unit[14] not in (0, 0xFF):
        return f"P6-{unit[14]}"
    return "none"


def _u32(payload: bytes, offset: int) -> int:
    if offset < 0 or len(payload) < offset + 4:
        raise ProtocolError("Energy data is truncated")
    return int.from_bytes(payload[offset : offset + 4], "big")


def _water_flow_l_min(unit: bytes, energy_offset: int) -> float | None:
    """Decode waterFlow (uint16_t_100 m^3/h at energy_offset - 12) as L/min."""
    offset = energy_offset - 12
    if offset < 0 or len(unit) < offset + 2:
        return None
    raw = int.from_bytes(unit[offset : offset + 2], "big")
    if raw == 0xFFFF:
        return None
    return round(raw / 6.0, 1)


def _cop(consumed: int, produced: int) -> float | None:
    return round(produced / consumed, 2) if consumed else None


def decode_telemetry(status: bytes, unit: bytes) -> VivaxTelemetry:
    """Decode fields verified against the official VIVAX EcoLink app."""
    if len(status) < 5 or len(unit) < 18:
        raise ProtocolError("Required telemetry payload is truncated")

    trailer = unit.find(IDENTITY_TRAILER)
    energy_offset = trailer - 24
    if energy_offset < 0:
        raise ProtocolError("Unit identity trailer or energy block is missing")

    total_electricity = _u32(unit, energy_offset)
    total_thermal = _u32(unit, energy_offset + 4)
    heating_electricity = _u32(unit, energy_offset + 8)
    heating_thermal = _u32(unit, energy_offset + 12)

    if total_electricity < heating_electricity or total_thermal < heating_thermal:
        raise ProtocolError("Cumulative energy counters are inconsistent")

    mode_code = unit[1]
    operating_mode = {0: "Off", 2: "Cool", 3: "Heat"}.get(
        mode_code, f"Unknown ({mode_code})"
    )
    current_power = int.from_bytes(unit[energy_offset + 16 : energy_offset + 18], "big")

    return VivaxTelemetry(
        controller_power=bool(status[0] & 0x01),
        operating_mode=operating_mode,
        zone1_target=float(status[4]),
        compressor_frequency=unit[0],
        outdoor_temperature=decode_temperature(unit[6]),
        water_inlet_temperature=decode_temperature(unit[8]),
        water_outlet_temperature=decode_temperature(unit[9]),
        current_power=current_power,
        total_electricity=total_electricity,
        total_thermal_energy=total_thermal,
        heating_electricity=heating_electricity,
        heating_thermal_energy=heating_thermal,
        cooling_electricity=total_electricity - heating_electricity,
        cooling_thermal_energy=total_thermal - heating_thermal,
        lifetime_cop=_cop(total_electricity, total_thermal),
        heating_cop=_cop(heating_electricity, heating_thermal),
        error_code=decode_error_code(status, unit),
        defrost_active=bool(unit[40]) if len(unit) > 40 else False,
        water_pump_running=bool(unit[66]) if len(unit) > 66 else None,
        water_flow=_water_flow_l_min(unit, energy_offset),
    )
