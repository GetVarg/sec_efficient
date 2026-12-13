from dataclasses import dataclass
from coord_seg_sla import ROOT


@dataclass(frozen=True)
class Instance:
    worker_id: int

    def __post_init__(self):
        if not 0 <= self.worker_id <= 999:
            raise ValueError("worker_id deve estar entre 0 e 999")

    def name(self, logical):
        name = f"w{self.worker_id}_{logical}"
        if len(name) > 10:
            raise ValueError("Nome longo para uma interface Linux")
        return name

    @property
    def port(self):
        return 5000 + self.worker_id

    @property
    def tmp(self):
        return ROOT / "tmp" / f"w{self.worker_id}"
