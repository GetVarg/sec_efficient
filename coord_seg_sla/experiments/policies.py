import random
from coord_seg_sla.core.types import Action

IDLE = Action(None, "NOTHING")


class Policy:
    def __init__(self, name, actions, seed, model=None):
        self.name, self.actions = name, actions
        self.rng = random.Random(seed)
        self.model = model

    def choose(self, observation):
        options = self.actions()
        if self.name == "random":
            return self.rng.choice(options)
        if self.name == "nothing":
            return IDLE
        if self.name == "dqn_loaded":
            return self.model.choose(observation, options)
        threshold = {"rules_a": 0.0, "rules_b": -0.0002}[self.name]
        for i, row in enumerate(observation.sla):
            if observation.entity_type[i] != "HOST_GROUP":
                continue
            if observation.attack_detected[i]:
                return Action(i, "port_hopping")
            expand = Action(i, "replica_increase")
            if min(row[1:]) < threshold and expand in options:
                return expand
        return IDLE
