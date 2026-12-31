"""State conditioning and pressure signals; no hardware sampling or actuation.

All thresholds and tuning constants are configurable research assumptions, not
validated measurements. A separate experiment must calibrate them.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path


DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "hyperparams.json"


def finite_number(name: str, value: float) -> float:
    """Reject invalid numeric inputs rather than silently fabricating telemetry."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be numeric, not boolean")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number")
    return result


@dataclass(frozen=True)
class ControllerConfig:
    cpu_threshold: float = 85.0
    queue_threshold: float = 5000.0
    cpu_release: float = 75.0
    queue_release: float = 4000.0
    alpha_cpu: float = 0.30
    alpha_queue: float = 0.25
    max_cpu_derating: float = 0.25
    queue_priority_gain: float = 1.0

    def __post_init__(self) -> None:
        for name in self.__dataclass_fields__:
            object.__setattr__(self, name, finite_number(name, getattr(self, name)))
        if not 0 <= self.cpu_release < self.cpu_threshold < 100:
            raise ValueError("Require 0 <= cpu_release < cpu_threshold < 100")
        if not 0 <= self.queue_release < self.queue_threshold:
            raise ValueError("Require 0 <= queue_release < queue_threshold")
        if not (0 < self.alpha_cpu <= 1 and 0 < self.alpha_queue <= 1):
            raise ValueError("EMA coefficients must be in (0, 1]")
        if not 0 <= self.max_cpu_derating <= 1:
            raise ValueError("max_cpu_derating must be in [0, 1]")
        if self.queue_priority_gain < 0:
            raise ValueError("queue_priority_gain must be nonnegative")

    @classmethod
    def from_json(cls, path: str | Path = DEFAULT_CONFIG) -> ControllerConfig:
        # Missing/malformed configuration is an error; never silently change the
        # experiment's parameters. Explicit ControllerConfig() uses documented defaults.
        with Path(path).open(encoding="utf-8") as stream:
            raw = json.load(stream)
        thresholds = raw["hardware_thresholds"]
        ema = raw["ema_parameters"]
        controller = raw["controller"]
        return cls(
            cpu_threshold=thresholds["max_cpu_utilization_percent"],
            queue_threshold=thresholds["max_pending_tasks_threshold"],
            cpu_release=thresholds["cpu_release_percent"],
            queue_release=thresholds["queue_release_threshold"],
            alpha_cpu=ema["alpha_cpu"],
            alpha_queue=ema["alpha_task"],
            max_cpu_derating=controller["max_cpu_budget_derating"],
            queue_priority_gain=controller["queue_priority_gain"],
        )


@dataclass(frozen=True)
class PressureState:
    smoothed_cpu: float
    smoothed_queue: float
    cpu_pressure: float
    queue_pressure: float
    mitigation: bool

    @property
    def severity(self) -> float:
        return max(self.cpu_pressure, self.queue_pressure)


class GovernorAgent:
    """Owns only EMA and hysteresis state, reset between independent runs."""

    def __init__(self, config: ControllerConfig | None = None):
        self.config = config if config is not None else ControllerConfig.from_json()
        self.reset_filter()

    def reset_filter(self) -> None:
        self.smoothed_cpu: float | None = None
        self.smoothed_queue: float | None = None
        self.mitigation = False

    def observe(self, cpu_percent: float, pending_work: float) -> PressureState:
        cpu = finite_number("cpu_percent", cpu_percent)
        queue = finite_number("pending_work", pending_work)
        if not 0 <= cpu <= 100 or queue < 0:
            raise ValueError("CPU must be in [0, 100] percent and backlog >= 0")
        cfg = self.config
        self.smoothed_cpu = (
            cpu if self.smoothed_cpu is None
            else cfg.alpha_cpu * cpu + (1 - cfg.alpha_cpu) * self.smoothed_cpu
        )
        self.smoothed_queue = (
            queue if self.smoothed_queue is None
            else cfg.alpha_queue * queue + (1 - cfg.alpha_queue) * self.smoothed_queue
        )
        if self.mitigation:
            if self.smoothed_cpu <= cfg.cpu_release and self.smoothed_queue <= cfg.queue_release:
                self.mitigation = False
        elif self.smoothed_cpu > cfg.cpu_threshold or self.smoothed_queue > cfg.queue_threshold:
            self.mitigation = True

        cpu_pressure = min(1.0, max(0.0, (self.smoothed_cpu - cfg.cpu_threshold)
                                    / (100 - cfg.cpu_threshold)))
        queue_pressure = min(1.0, max(0.0, (self.smoothed_queue - cfg.queue_threshold)
                                      / cfg.queue_threshold))
        return PressureState(self.smoothed_cpu, self.smoothed_queue,
                             cpu_pressure, queue_pressure, self.mitigation)
