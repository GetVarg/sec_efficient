"""Motor de decisão: usa um Decision Transformer treinado como política online.

A política mantém o histórico de janelas (frames) e das ações escolhidas, e a cada
decisão pontua o catálogo viável do ambiente (as mesmas tuplas (tipo, origem, destino)
de `Action.catalog_entry()`), condicionada a um retorno-alvo (RTG). Escolhe por argmax
(ou, com `epsilon` > 0, explora: com probabilidade epsilon pega uma ação viável aleatória).

Integração: no rollout, o laço do ambiente deve chamar `choose(observation, resources,
options)` a cada passo — `observation` e `resources` são o estado atual do SmartEnv e
`options` é `env.valid_actions()`. O cenário (do manifesto) é fixo por episódio.

Isto é a camada de inferência (sem Mininet). O rollout real roda numa máquina com
Mininet, plugando esta política no mesmo laço que `run_simulation` usa para a heurística.
"""
import random

import torch

from coord_seg_sla.learning.actions import action_indices
from coord_seg_sla.learning.features import frame_from_record
from coord_seg_sla.learning.model import ManagementTransformer

_IDLE = (0, None, None)  # (KINDS.index("NOTHING"), None, None); NOTHING é o índice 0


def load_model(path, device="cpu"):
    """Carrega um ManagementTransformer de um state_dict salvo por train_offline."""
    model = ManagementTransformer()
    state = torch.load(path, map_location=device, weights_only=True)
    atual = model.state_dict()["action.weight"]
    antigo = state.get("action.weight")
    if antigo is not None and antigo.shape[0] < atual.shape[0]:
        # modelo da v3 (vocabulário sem as ações da v4): as linhas novas ficam zeradas; essas ações
        # só entram no catálogo com `defesas.filtro_origem`, que a v3 não usa
        novo = torch.zeros_like(atual)
        novo[: antigo.shape[0]] = antigo
        state = dict(state, **{"action.weight": novo})
    model.load_state_dict(state)
    model.to(device).eval()
    return model


class DTPolicy:
    """Decision engine: escolhe a ação pontuando o catálogo com o DT condicionado ao RTG.

    target_return: retorno-alvo da execução (ver relatório 7.4 — um percentil dos
    retornos de treino; varrer alguns na validação). conditioned=False reproduz o BC.
    """

    def __init__(self, model, scenario, target_return=0.0, conditioned=True, device="cpu",
                 epsilon=0.0, seed=None):
        self.model = model
        self.scenario = scenario
        self.target = float(target_return)
        self.conditioned = conditioned
        self.device = device
        self.epsilon = float(epsilon)      # prob. de ação aleatória (ε-greedy na geração)
        self._rng = random.Random(seed)
        self.names = sorted(scenario["classes"])
        self.frames = []
        self.previous = [_IDLE]  # ação anterior do primeiro frame = NOTHING

    def _entry(self, action):
        """Tupla (índice do tipo, origem, destino) idêntica à do treino (action_indices)."""
        return action_indices({"entity_index": action.entity_index,
                               "action_type": action.action_type}, self.names)

    @staticmethod
    def _as_dict(observation):
        """Aceita tanto o dict do treino quanto o objeto Observation do ambiente vivo."""
        if isinstance(observation, dict):
            return observation
        return {"entity_type": observation.entity_type, "kpi": observation.kpi,
                "sla": observation.sla, "mask": observation.mask,
                "attack_detected": observation.attack_detected,
                "sla_percentiles": getattr(observation, "sla_percentiles", {})}

    @torch.no_grad()
    def choose(self, observation, resources, options):
        """observation: dict com kpi/sla/entity_type/mask/attack_detected/sla_percentiles.
        resources: dict do estado (paths, bandwidth_mbps, replicas, ...).
        options: lista de Action viáveis (env.valid_actions()). Retorna uma Action.

        Com epsilon > 0, com probabilidade epsilon devolve uma ação viável ALEATÓRIA
        (exploração ε-greedy na geração); caso contrário, o argmax do DT."""
        frame = frame_from_record(self.scenario,
                                  {"observation": self._as_dict(observation), "resources": resources})
        self.frames.append(frame)
        candidates = [self._entry(opt) for opt in options]
        if not candidates:
            raise ValueError("Catálogo viável vazio")
        if self.epsilon and self._rng.random() < self.epsilon:
            pick = self._rng.randrange(len(options))      # exploração: ação viável aleatória
        else:
            previous = self.previous[:len(self.frames)]
            returns = None
            if self.conditioned:
                returns = torch.full((len(self.frames),), self.target, device=self.device)
            embeddings = self.model([f for f in self.frames], previous, returns)
            logits = self.model.score_actions(embeddings[-1], candidates)
            pick = int(logits.argmax().item())
        chosen = options[pick]
        self.previous.append(candidates[pick])  # vira a ação anterior do próximo frame
        return chosen
