"""Category metadata and narrow exact synonyms for procurement discovery.

Metadata is a field inventory, not evidence that a field can be parsed or
verified. Free-text classification and ambiguous unit conversion are not used.
"""
from typing import Literal

from pydantic import BaseModel, Field

EquipmentCategory = Literal[
    "transformer",
    "generator",
    "switchgear",
    "ups",
    "chiller",
    "pdu",
    "busway",
    "breaker",
    "ats",
]


class CategorySpec(BaseModel):
    """Metadata, applicable fields, and canonical units for an equipment category."""

    category: EquipmentCategory
    display_name: str
    aliases: list[str]
    applicable_fields: list[str]
    required_fields: list[str]
    capability_fields: list[str] = Field(default_factory=list)
    field_units: dict[str, str] = Field(default_factory=dict)


EQUIPMENT_CATEGORIES: dict[str, CategorySpec] = {
    "transformer": CategorySpec(
        category="transformer",
        display_name="Power / Distribution Transformer",
        aliases=["power transformer", "distribution transformer", "dry-type transformer", "pad-mounted transformer"],
        applicable_fields=[
            "manufacturer", "model", "rated_kva", "primary_voltage_v", "secondary_voltage_v",
            "impedance_pct", "winding_config", "dimensions_mm", "heaviest_transport_weight_kg",
            "shipping_total_weight_kg", "total_weight_kg", "heat_loss_kw", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_kva", "primary_voltage_v", "secondary_voltage_v", "impedance_pct", "winding_config"],
        capability_fields=["bil_kv"],
        field_units={
            "rated_kva": "kVA", "primary_voltage_v": "V", "secondary_voltage_v": "V",
            "impedance_pct": "%", "heaviest_transport_weight_kg": "kg", "shipping_total_weight_kg": "kg",
            "total_weight_kg": "kg", "heat_loss_kw": "kW", "lead_time_weeks": "weeks",
        },
    ),
    "generator": CategorySpec(
        category="generator",
        display_name="Engine Generator / Genset",
        aliases=["generator", "genset", "generating set", "diesel generator", "standby generator"],
        applicable_fields=[
            "manufacturer", "model", "rated_kva", "rated_kw", "primary_voltage_v", "secondary_voltage_v",
            "xd_subtransient_pct", "winding_config", "frequency_hz", "dimensions_mm",
            "heaviest_transport_weight_kg", "shipping_total_weight_kg", "total_weight_kg",
            "heat_loss_kw", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_kva", "primary_voltage_v", "xd_subtransient_pct", "frequency_hz"],
        capability_fields=["short_circuit_ka"],
        field_units={
            "rated_kva": "kVA", "rated_kw": "kW", "primary_voltage_v": "V", "secondary_voltage_v": "V",
            "xd_subtransient_pct": "%", "frequency_hz": "Hz", "total_weight_kg": "kg",
            "heat_loss_kw": "kW", "lead_time_weeks": "weeks",
        },
    ),
    "switchgear": CategorySpec(
        category="switchgear",
        display_name="Medium / Low Voltage Switchgear",
        aliases=["switchgear", "switchboard", "metal-clad", "metal-enclosed", "mv switchgear", "lv switchgear"],
        applicable_fields=[
            "manufacturer", "model", "rated_voltage_kv", "continuous_current_a", "main_bus_a",
            "short_circuit_ka", "bil_kv", "nema_type", "frequency_hz", "dimensions_mm",
            "heaviest_transport_weight_kg", "shipping_total_weight_kg", "total_weight_kg",
            "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_voltage_kv", "continuous_current_a", "main_bus_a", "short_circuit_ka", "bil_kv"],
        capability_fields=["continuous_current_a", "main_bus_a", "short_circuit_ka", "bil_kv"],
        field_units={
            "rated_voltage_kv": "kV", "continuous_current_a": "A", "main_bus_a": "A",
            "short_circuit_ka": "kA", "bil_kv": "kV", "frequency_hz": "Hz",
            "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
    "ups": CategorySpec(
        category="ups",
        display_name="Uninterruptible Power Supply (UPS)",
        aliases=["ups", "uninterruptible power supply", "double-conversion ups", "static ups", "modular ups"],
        applicable_fields=[
            "manufacturer", "model", "rated_kva", "rated_kw", "input_voltage_v", "output_voltage_v",
            "efficiency_pct", "topology", "battery_type", "runtime_min", "bypass_type",
            "frequency_hz", "heat_loss_kw", "dimensions_mm", "total_weight_kg", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_kva", "rated_kw", "input_voltage_v", "output_voltage_v", "efficiency_pct", "runtime_min"],
        capability_fields=["efficiency_pct", "runtime_min", "rated_kw"],
        field_units={
            "rated_kva": "kVA", "rated_kw": "kW", "input_voltage_v": "V", "output_voltage_v": "V",
            "efficiency_pct": "%", "runtime_min": "min", "frequency_hz": "Hz",
            "heat_loss_kw": "kW", "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
    "chiller": CategorySpec(
        category="chiller",
        display_name="HVAC / Process Chiller",
        aliases=["chiller", "centrifugal chiller", "screw chiller", "air-cooled chiller", "water-cooled chiller"],
        applicable_fields=[
            "manufacturer", "model", "cooling_capacity_tons", "cooling_capacity_kw",
            "efficiency_kw_per_ton", "iplv", "cop", "refrigerant", "condenser_type",
            "chw_supply_temp_c", "chw_return_temp_c", "flow_rate_gpm", "electrical_power_kw",
            "dimensions_mm", "operating_weight_kg", "total_weight_kg", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["cooling_capacity_tons", "efficiency_kw_per_ton", "refrigerant", "condenser_type"],
        capability_fields=["cooling_capacity_tons", "cooling_capacity_kw", "cop"],
        field_units={
            "cooling_capacity_tons": "TR", "cooling_capacity_kw": "kW", "efficiency_kw_per_ton": "kW/ton",
            "chw_supply_temp_c": "C", "chw_return_temp_c": "C", "flow_rate_gpm": "gpm",
            "electrical_power_kw": "kW", "operating_weight_kg": "kg", "total_weight_kg": "kg",
            "lead_time_weeks": "weeks",
        },
    ),
    "pdu": CategorySpec(
        category="pdu",
        display_name="Power Distribution Unit (PDU / RPP)",
        aliases=["pdu", "power distribution unit", "remote power panel", "rpp", "floor-mounted pdu"],
        applicable_fields=[
            "manufacturer", "model", "rated_kva", "input_voltage_v", "output_voltage_v",
            "transformer_type", "k_factor", "subfeed_count", "branch_circuits",
            "nema_type", "dimensions_mm", "total_weight_kg", "heat_loss_kw", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_kva", "input_voltage_v", "output_voltage_v", "branch_circuits"],
        capability_fields=["k_factor", "subfeed_count", "branch_circuits"],
        field_units={
            "rated_kva": "kVA", "input_voltage_v": "V", "output_voltage_v": "V",
            "heat_loss_kw": "kW", "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
    "busway": CategorySpec(
        category="busway",
        display_name="Busway / Busduct Distribution",
        aliases=["busway", "busduct", "bus duct", "sandwich busway", "feeder busway", "plug-in busway"],
        applicable_fields=[
            "manufacturer", "model", "rated_current_a", "rated_voltage_v", "conductor_material",
            "phase_config", "short_circuit_ka", "ip_rating", "nema_type", "tap_off_count",
            "weight_kg_per_m", "dimensions_mm", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_current_a", "rated_voltage_v", "conductor_material", "short_circuit_ka"],
        capability_fields=["rated_current_a", "short_circuit_ka"],
        field_units={
            "rated_current_a": "A", "rated_voltage_v": "V", "short_circuit_ka": "kA",
            "weight_kg_per_m": "kg/m", "lead_time_weeks": "weeks",
        },
    ),
    "breaker": CategorySpec(
        category="breaker",
        display_name="Circuit Breaker (MCCB / ACB / VCB)",
        aliases=["circuit breaker", "breaker", "mccb", "acb", "vcb", "vacuum circuit breaker", "air circuit breaker"],
        applicable_fields=[
            "manufacturer", "model", "frame_size_a", "trip_rating_a", "rated_voltage_v",
            "interrupting_rating_ka", "poles", "trip_unit_type", "mounting_type",
            "standard", "dimensions_mm", "total_weight_kg", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["frame_size_a", "trip_rating_a", "rated_voltage_v", "interrupting_rating_ka", "poles"],
        capability_fields=["frame_size_a", "interrupting_rating_ka"],
        field_units={
            "frame_size_a": "A", "trip_rating_a": "A", "rated_voltage_v": "V",
            "interrupting_rating_ka": "kA", "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
    "ats": CategorySpec(
        category="ats",
        display_name="Automatic / Static Transfer Switch",
        aliases=["ats", "automatic transfer switch"],
        applicable_fields=[
            "manufacturer", "model", "rated_current_a", "rated_voltage_v", "poles",
            "transition_type", "bypass_isolation", "withstand_short_circuit_ka",
            "transfer_time_ms", "nema_type", "dimensions_mm", "total_weight_kg",
            "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_current_a", "rated_voltage_v", "poles", "transition_type", "withstand_short_circuit_ka"],
        capability_fields=["rated_current_a", "withstand_short_circuit_ka"],
        field_units={
            "rated_current_a": "A", "rated_voltage_v": "V", "withstand_short_circuit_ka": "kA",
            "transfer_time_ms": "ms", "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
}

_CATEGORY_EQUIVALENTS = {
    alias: key
    for key, aliases in {
        "ups": ("ups", "uninterruptible power supply", "uninterruptible power supplies"),
        "chiller": ("chiller", "chillers"),
        "pdu": ("pdu", "pdus", "power distribution unit", "power distribution units"),
        "busway": ("busway", "busways", "busduct", "busducts", "bus duct", "bus ducts", "busbar trunking"),
        "breaker": ("breaker", "breakers", "circuit breaker", "circuit breakers"),
        "ats": ("ats", "automatic transfer switch", "automatic transfer switches"),
    }.items()
    for alias in aliases
}


def category_synonym(value: str) -> str | None:
    """Recognize exact generic synonyms without dropping technical qualifiers."""
    return _CATEGORY_EQUIVALENTS.get(" ".join(value.casefold().split()))
