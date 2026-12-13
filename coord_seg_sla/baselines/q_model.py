import json
from pathlib import Path
from coord_seg_sla.core.types import Action


def inputs(observation):
    import numpy as np

    rows = [
        k + s + [a, int(t == "LINK"), m]
        for k, s, a, t, m in zip(
            observation.kpi,
            observation.sla,
            observation.attack_detected,
            observation.entity_type,
            observation.mask,
        )
    ]
    return np.asarray(
        [[x for row in rows for x in row] + observation.global_features],
        dtype="float32",
    )


def build_network(width, actions, hidden=(128, 64)):
    """Constrói a rede Q densa para uma topologia fixa."""
    import tensorflow as tf

    return tf.keras.Sequential(
        [tf.keras.layers.Input(shape=(width,))]
        + [tf.keras.layers.Dense(n, activation="relu") for n in hidden]
        + [tf.keras.layers.Dense(actions)]
    )


class SavedPolicy:
    """Diretório com model.keras e actions.json na ordem das saídas."""

    def __init__(self, folder):
        import tensorflow as tf

        self.model = tf.keras.models.load_model(
            Path(folder) / "model.keras", compile=False
        )
        self.actions = [
            Action(**a) for a in json.loads((Path(folder) / "actions.json").read_text())
        ]

    def choose(self, observation, options):
        scores = self.model(inputs(observation), training=False).numpy()[0]
        if len(scores) != len(self.actions):
            raise ValueError("Modelo e catálogo incompatíveis")
        allowed = set(options)
        indices = [i for i, a in enumerate(self.actions) if a in allowed]
        return self.actions[max(indices, key=lambda i: scores[i])]
