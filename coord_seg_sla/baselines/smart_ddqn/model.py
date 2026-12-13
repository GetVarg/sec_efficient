from coord_seg_sla.core.types import Action


# Origem: SMART/reinforcement/DdqnAgent.py::build_model @ 756d92fe0cb01a6fb96872722106b28ac82341dc — modificado: sim; ver docs/ORIGENS.md
def prepare(observation, groups):
    """Prepara as redes online e alvo e o catálogo ordenado para o formato por entidade."""
    from tensorflow import keras

    count = len(groups)
    if count < 2 or len(observation.kpi) != 2 * count or observation.global_features:
        raise ValueError("A topologia deve ter pelo menos dois grupos e seus enlaces")
    width = len(observation.kpi[0]) + len(observation.sla[0]) + 3
    layers = keras.layers
    flat = keras.Input((2 * count * width,))
    matrix = layers.Reshape((2 * count, width))(flat)
    rows = [
        layers.Flatten()(layers.Cropping1D((i, 2 * count - i - 1))(matrix))
        for i in range(count)
    ]
    links = layers.Flatten()(layers.Cropping1D((count, 0))(matrix))
    group_types = [
        "port_hopping",
        "replica_increase",
        "replica_expand",
        "replica_decrease",
        "replica_shrink",
    ]
    group_types.extend("redirect:" + name for name in groups)
    encoded_width = 2 * (width + len(group_types))
    encode = keras.Sequential(
        [
            layers.Dense(width + encoded_width, activation="relu"),
            layers.Dense(
                encoded_width, activation="relu", kernel_initializer="he_uniform"
            ),
        ]
    )
    encoded = [encode(row) for row in rows]
    pooled = layers.Concatenate()([layers.Maximum()(encoded), links])
    idle = layers.Dense(1)(layers.Dense(encoded_width + 1, activation="relu")(pooled))
    bands = layers.Dense(2 * count)(
        layers.Dense(encoded_width + 2 * count, activation="relu")(pooled)
    )
    group_head = keras.Sequential(
        [
            layers.Dense(width + encoded_width + len(group_types), activation="relu"),
            layers.Dense(len(group_types)),
        ]
    )
    scores = [idle]
    catalog = [Action(None, "NOTHING")]
    for i, row in enumerate(rows):
        others = encoded[:i] + encoded[i + 1 :]
        other_max = layers.Maximum()(others) if len(others) > 1 else others[0]
        scores.append(group_head(layers.Concatenate()([row, other_max, links])))
        catalog.extend(Action(i, kind) for kind in group_types)
    scores.append(bands)
    catalog.extend(
        Action(i + count, kind)
        for i in range(count)
        for kind in ("bw_decrease", "bw_increase")
    )
    online = keras.Model(flat, layers.Concatenate()(scores))
    online.compile(optimizer=keras.optimizers.Adam(learning_rate=0.025), loss="mse")
    target = keras.models.clone_model(online)
    target.set_weights(online.get_weights())
    return online, target, catalog
