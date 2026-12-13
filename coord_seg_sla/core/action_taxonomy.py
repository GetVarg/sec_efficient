def classify(action, attacker_path=()):
    name = action.action_type
    if name in {"NOTHING", "NO_ACTION"}:
        return "nada"
    if name == "bw_increase":
        return "relaxamento"
    if name == "port_hopping":
        return "contencao"
    if (
        name == "bw_decrease" or name.startswith("redirect:")
    ) and action.entity_index in attacker_path:
        return "contencao"
    return "adaptacao"
