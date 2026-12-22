"""The controllers: one metric action per kind of hardware, by the last part of its manifest UUID."""

from __future__ import annotations

from collections.abc import Callable

from ....application.monitor import SamplerRegistry
from ....domain.metrics import ACTIONS as KINDS
from .base import MetricAction

ACTIONS: dict[str, type[MetricAction]] = {
    kind: MetricAction for kind in KINDS
}  # cpu, gpu, memory, disk, network, sensors

ActionFactory = Callable[[str, str, dict, object], "MetricAction | None"]


def action_factory(registry: SamplerRegistry) -> ActionFactory:
    """`create_action(uuid, context, settings, plugin)` for the plugin runtime, with `registry` injected."""

    def create_action(uuid: str, context: str, settings: dict, plugin) -> MetricAction | None:
        kind = uuid.rsplit(".", 1)[-1]
        cls = ACTIONS.get(kind)
        return cls(uuid, context, settings, plugin, registry) if cls else None

    return create_action
