import random
from coord_seg_sla.core.types import Action

IDLE = Action(None, "NOTHING")


MIX = {"random": 0.30, "rules": 0.25, "capacity": 0.25, "rollback_aware": 0.20}


class Policy:
    def __init__(self, name, actions, seed):
        self.name, self.actions = name, actions
        self.rng = random.Random(seed)
        self.last_action = IDLE
        self.previous_margins = {}
        self.last_mode = None    # modo sorteado na última decisão (a mixture sorteia um por decisão)

    def choose(self, observation):
        options = self.actions()
        if self.name == "nothing":
            self.last_mode = "nothing"
            return IDLE
        mode = self.name
        if mode == "mixture":
            mode = self.rng.choices(list(MIX), weights=list(MIX.values()))[0]
        self.last_mode = mode
        margins = {i: tuple(row[1:]) for i, row in enumerate(observation.sla)
                   if observation.entity_type[i] == "HOST_GROUP" and observation.mask[i]}
        if mode == "random":
            action = self.rng.choice(options)
        elif mode == "rollback_aware":
            rollback = Action(None, "rollback")
            # Compara cada margem apenas com a mesma métrica e grupo.
            worse = any(a < b for i, row in margins.items()
                        for a, b in zip(row, self.previous_margins.get(i, ()))
                        if a is not None and b is not None)
            reversible = self.last_action not in (IDLE, rollback)
            action = rollback if reversible and worse and rollback in options else IDLE
        else:
            action = self._rule(mode, margins, observation.attack_detected, options, self.rng)
        self.previous_margins = margins
        self.last_action = action
        return action

    # respostas ao alerta no modo "rules": na v3 só existe o port_hopping; na v4 (PLANO §15) também as defesas
    # novas, sorteadas entre as disponíveis para o grupo alertado (para os dados terem exemplos de todas)
    RESPOSTAS = ("port_hopping", "port_remap", "filtrar_origem", "limitar_origem")

    @staticmethod
    def _rule(mode, margins, alerts, options, rng=None):
        threshold = {"rules": -0.0002, "capacity": -0.0002,
                     "rules_a": 0.0, "rules_b": -0.0002}[mode]
        for i in margins:
            if not alerts[i]:
                continue
            if mode == "capacity":
                expand = Action(i, "replica_increase")
                if expand in options:
                    return expand
                for option in options:
                    if option.entity_index == i and option.action_type.startswith("redirect:"):
                        return option
            else:
                respostas = [Action(i, k) for k in Policy.RESPOSTAS if Action(i, k) in options]
                if len(respostas) == 1 or (respostas and rng is None):
                    return respostas[0]        # v3: só o port_hopping — sem gastar sorteio (mesmo comportamento)
                if respostas:
                    return rng.choice(respostas)
        for i, row in margins.items():
            expand = Action(i, "replica_increase")
            if expand in options and any(v is not None and v < threshold for v in row):
                return expand
        return IDLE
