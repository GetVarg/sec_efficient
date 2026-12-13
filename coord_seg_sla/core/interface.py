from abc import ABC, abstractmethod
from typing import List, Tuple
from .types import Observation, Action, StepRecord


class EntityEnv(ABC):
    """Ambiente por entidade. Cada repetição recria a rede física emulada, sem clone."""

    @abstractmethod
    def reset(self, seed: int) -> Observation:
        """Inicia o episódio e mede a observação inicial."""

    @abstractmethod
    def step(self, action: Action) -> Tuple[Observation, float, bool, StepRecord]:
        """Aplica a ação antes da janela de medição."""

    @abstractmethod
    def valid_actions(self) -> List[Action]:
        """Retorna ações aplicáveis ao estado atual."""
