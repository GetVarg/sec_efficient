from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class EntityType(str, Enum):
    HOST_GROUP = "HOST_GROUP"
    LINK = "LINK"


@dataclass(frozen=True)
class Observation:
    kpi: list
    sla: list
    attack_detected: list
    entity_type: list
    mask: list
    global_features: list
    sla_percentiles: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Action:
    entity_index: Optional[int]
    action_type: str

    def catalog_entry(self):
        """Destino de redirect como no ambiente: nome (base) ou índice de caminho (grafo)."""
        kind, _, target = self.action_type.partition(":")
        dest = int(target) if target.isdecimal() else target or None
        return kind, self.entity_index, dest


@dataclass
class StepRecord:
    episode: str
    step: int
    seed: int
    variant: str
    observation: Observation
    action: Action
    action_class: str
    reward: Optional[float]
    ground_truth: dict
    duration_s: float
    machine: str
    instance: int
    processing_s: float
    resources: dict
    valid_actions: Optional[list] = None
