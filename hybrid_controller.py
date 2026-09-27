from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Iterable


@dataclass(frozen=True)
class IrrigationSlot:
    slot_time: time
    enabled: bool = True


@dataclass(frozen=True)
class CropStageConfig:
    name: str
    start_day: int
    end_day: int
    kc: float
    root_depth_m: float
    min_depth_mm: float
    max_depth_mm: float
    max_daily_depth_mm: float
    soil_moisture_min_pct: float
    soil_moisture_max_pct: float
    field_capacity: float
    heat_stress_temp_c: float | None = 35.0
    frost_risk_temp_c: float | None = 2.0
    heat_stress_extra_mm: float = 5.0
    frost_protection_mm: float = 5.0
    slots: tuple[IrrigationSlot, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ControlUnitConfig:
    uc_id: str
    plot_id: str
    planting_date: date
    harvest_date: date
    stages: tuple[CropStageConfig, ...]


@dataclass(frozen=True)
class WeatherSnapshot:
    uc_id: str
    decision_time: datetime
    eto_mm: float
    forecast_rain_mm: float
    observed_rain_mm: float
    previous_day_rain_mm: float
    air_temperature_c: float
    soil_moisture_pct: float | None


@dataclass(frozen=True)
class IrrigationDecision:
    uc_id: str
    plot_id: str
    decision_date: date
    slot_time: time
    depth_mm: float
    base_depth_mm: float
    stage: str
    action: str
    reasons: tuple[str, ...]

    def as_payload(self) -> dict:
        return {
            "uc_id": self.uc_id,
            "plot_id": self.plot_id,
            "date": self.decision_date.isoformat(),
            "slot_time": self.slot_time.strftime("%H:%M"),
            "depth_mm": round(self.depth_mm, 3),
            "base_depth_mm": round(self.base_depth_mm, 3),
            "stage": self.stage,
            "action": self.action,
            "reasons": list(self.reasons),
        }


def stage_for_day(config: ControlUnitConfig, when: date) -> CropStageConfig:
    dap = (when - config.planting_date).days + 1
    for stage in config.stages:
        if stage.start_day <= dap <= stage.end_day:
            return stage
    if dap < config.stages[0].start_day:
        return config.stages[0]
    return config.stages[-1]


def slot_weight(slot_time: time) -> float:
    hour = slot_time.hour + slot_time.minute / 60.0
    if 5.0 <= hour <= 10.0:
        return 0.40
    if 11.0 <= hour <= 15.0:
        return 0.35
    if 16.0 <= hour <= 19.0:
        return 0.20
    return 0.05


def normalize_slot_weights(slots: Iterable[IrrigationSlot]) -> dict[time, float]:
    enabled = [slot for slot in slots if slot.enabled]
    raw = {slot.slot_time: slot_weight(slot.slot_time) for slot in enabled}
    total = sum(raw.values())
    if total <= 0:
        return {}
    return {slot_time: weight / total for slot_time, weight in raw.items()}


def validate_rl_decision(message: dict, current_date: date) -> float | None:
    decision_date = message.get("date")
    if isinstance(decision_date, str):
        decision_date = date.fromisoformat(decision_date)
    if decision_date != current_date:
        return None
    confidence = float(message.get("confidence", 1.0))
    if confidence < 0.30:
        return None
    total_depth = max(0.0, float(message.get("total_depth_mm", 0.0)))
    if total_depth < 0.10:
        return 0.0
    return total_depth


def daily_water_requirement(stage: CropStageConfig, weather: WeatherSnapshot) -> tuple[float, tuple[str, ...]]:
    reasons: list[str] = []
    etc = weather.eto_mm * stage.kc
    effective_rain = max(0.0, weather.observed_rain_mm)
    if weather.observed_rain_mm > 20.0:
        effective_rain *= 0.80
    elif weather.observed_rain_mm > 5.0:
        effective_rain *= 0.90
    antecedent_contribution = max(0.0, weather.previous_day_rain_mm) * 0.80
    soil_contribution = 0.0
    if weather.soil_moisture_pct is not None:
        if weather.soil_moisture_pct >= stage.soil_moisture_max_pct:
            soil_contribution = etc
            reasons.append("soil moisture above desired range")
        elif weather.soil_moisture_pct > stage.soil_moisture_min_pct:
            span = max(stage.soil_moisture_max_pct - stage.soil_moisture_min_pct, 1e-6)
            soil_contribution = etc * ((weather.soil_moisture_pct - stage.soil_moisture_min_pct) / span)
    requirement = max(0.0, etc - effective_rain - antecedent_contribution - soil_contribution)
    reasons.append(f"ETc={etc:.2f} mm")
    reasons.append(f"effective rain={effective_rain:.2f} mm")
    return requirement, tuple(reasons)


def soil_moisture_correction(stage: CropStageConfig, soil_moisture_pct: float | None) -> float:
    if soil_moisture_pct is None or soil_moisture_pct >= stage.soil_moisture_min_pct:
        return 0.0
    theta_sensor = soil_moisture_pct / 100.0
    root_depth_cm = stage.root_depth_m * 100.0
    return max(0.0, 10.0 * (stage.field_capacity - theta_sensor) * root_depth_cm)


def refine_slot_depth(
    base_depth_mm: float,
    stage: CropStageConfig,
    weather: WeatherSnapshot,
    already_scheduled_mm: float,
) -> tuple[float, str, tuple[str, ...]]:
    reasons: list[str] = []
    depth = max(0.0, float(base_depth_mm))
    requirement, req_reasons = daily_water_requirement(stage, weather)
    reasons.extend(req_reasons)

    if weather.observed_rain_mm >= weather.forecast_rain_mm and weather.observed_rain_mm >= requirement:
        depth = 0.0
        reasons.append("observed rainfall meets or exceeds current requirement")
    elif weather.forecast_rain_mm > weather.observed_rain_mm + 5.0:
        depth = max(depth, min(requirement, stage.max_depth_mm))
        reasons.append("forecast rainfall not confirmed by observations")
    else:
        depth = min(max(depth, requirement), stage.max_depth_mm)

    correction = soil_moisture_correction(stage, weather.soil_moisture_pct)
    if correction > 0:
        depth = max(depth, min(correction, stage.max_depth_mm))
        reasons.append("soil moisture below configured minimum")

    if stage.heat_stress_temp_c is not None and weather.air_temperature_c >= stage.heat_stress_temp_c:
        depth = max(depth, min(stage.heat_stress_extra_mm, stage.max_depth_mm))
        reasons.append("heat stress threshold reached")

    if stage.frost_risk_temp_c is not None and weather.air_temperature_c <= stage.frost_risk_temp_c:
        depth = max(depth, min(stage.frost_protection_mm, stage.max_depth_mm))
        reasons.append("frost protection threshold reached")

    remaining_daily = max(0.0, stage.max_daily_depth_mm - already_scheduled_mm)
    depth = min(depth, remaining_daily, stage.max_depth_mm)

    if depth < stage.min_depth_mm:
        if depth > 0:
            reasons.append("depth below operational minimum")
        depth = 0.0

    if depth == 0.0:
        return 0.0, "cancel", tuple(reasons)
    if depth < base_depth_mm:
        return depth, "reduce", tuple(reasons)
    if depth > base_depth_mm:
        return depth, "increase", tuple(reasons)
    return depth, "maintain", tuple(reasons)


def build_hybrid_schedule(
    config: ControlUnitConfig,
    weather: WeatherSnapshot,
    rl_message: dict,
    published_slots: set[time] | None = None,
    already_scheduled_mm: float = 0.0,
) -> list[IrrigationDecision]:
    if weather.uc_id != config.uc_id:
        return []
    daily_depth = validate_rl_decision(rl_message, weather.decision_time.date())
    if daily_depth is None:
        return []
    stage = stage_for_day(config, weather.decision_time.date())
    weights = normalize_slot_weights(stage.slots)
    published_slots = published_slots or set()
    decisions: list[IrrigationDecision] = []
    allocated_today = float(already_scheduled_mm)

    for slot_time, weight in weights.items():
        if slot_time in published_slots:
            continue
        if slot_time < weather.decision_time.time():
            base_depth = 0.0
        else:
            base_depth = daily_depth * weight
        depth, action, reasons = refine_slot_depth(base_depth, stage, weather, allocated_today)
        allocated_today += depth
        decisions.append(
            IrrigationDecision(
                uc_id=config.uc_id,
                plot_id=config.plot_id,
                decision_date=weather.decision_time.date(),
                slot_time=slot_time,
                depth_mm=depth,
                base_depth_mm=base_depth,
                stage=stage.name,
                action=action,
                reasons=reasons,
            )
        )
    return decisions


def lettuce_default_config(uc_id: str, plot_id: str, planting_date: date) -> ControlUnitConfig:
    slots = (
        IrrigationSlot(time(10, 10)),
        IrrigationSlot(time(15, 40)),
    )
    stages = (
        CropStageConfig("initial", 1, 8, 0.70, 0.10, 0.50, 10.0, 25.0, 40.0, 70.0, 0.434, slots=slots),
        CropStageConfig("development", 9, 19, 1.00, 0.20, 0.50, 10.0, 25.0, 40.0, 70.0, 0.439, slots=slots),
        CropStageConfig("mid-season", 20, 27, 0.95, 0.25, 0.50, 10.0, 25.0, 40.0, 70.0, 0.480, slots=slots),
        CropStageConfig("late-season", 28, 30, 0.95, 0.30, 0.50, 10.0, 25.0, 40.0, 70.0, 0.500, slots=slots),
    )
    harvest_date = date.fromordinal(planting_date.toordinal() + 29)
    return ControlUnitConfig(uc_id, plot_id, planting_date, harvest_date, stages)
