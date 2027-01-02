"""Catálogo offline de intervenções viáveis antes de cada decisão."""

KINDS = ("NOTHING", "rollback", "bw_increase", "bw_decrease", "redirect",
         "replica_increase", "replica_decrease", "replica_expand", "replica_shrink", "port_hopping",
         # v4 (PLANO §13/§15): só aparecem com `defesas.filtro_origem` / `defesas.port_remap`; no fim para não mudar os
         # índices antigos (modelos da v3 carregam com as linhas novas zeradas — decision_engine.load_model)
         "filtrar_origem", "limitar_origem", "port_remap")


def action_indices(action, names):
    """Decodifica a ação. Fiel ao dado gravado (schema 3): src e dst são índices
    inteiros já no espaço do frame (grupos, depois enlaces); no redirect, um destino
    numérico é o índice da rota candidata do grupo, usado como gravado. O caminho por
    nome de classe (len(names)+índice) é mantido para o v1/feasible_actions."""
    kind, _, destination = action["action_type"].partition(":")
    source = action["entity_index"]
    if source is not None and source < 0:
        raise ValueError("Entidade de ação fora do episódio")
    if kind == "redirect":
        target = (int(destination) if destination.lstrip("-").isdigit()
                  else len(names) + names.index(destination))
    else:
        target = None
    return KINDS.index(kind), source, target


def undo_depths(actions):
    """Profundidade antes de cada ação, inclusive da ação inicial."""
    depths = []
    depth = 0
    for kind, _, _ in actions:
        depths.append(depth)
        if KINDS[kind] == "rollback":
            if depth == 0:
                raise ValueError("Rollback com histórico vazio")
            depth -= 1
        elif KINDS[kind] != "NOTHING":
            depth += 1
    return depths


def feasible_actions(resources, reserve, undo_depth, names):
    """Reconstrói as opções usando os recursos observados antes da decisão."""
    options = [(KINDS.index("NOTHING"), None, None)]
    if undo_depth > 0:
        options.append((KINDS.index("rollback"), None, None))
    for i, name in enumerate(names):
        active = resources["replicas"][name]
        kinds = ["port_hopping"]
        if active < 1 + reserve:
            kinds.extend(("replica_increase", "replica_expand"))
        if active > 1:
            kinds.extend(("replica_decrease", "replica_shrink"))
        options.extend((KINDS.index(kind), i, None) for kind in kinds)
        for j, target in enumerate(names):
            if target != resources["paths"][name]:
                options.append((KINDS.index("redirect"), i, len(names) + j))
        bandwidth = resources["bandwidth_mbps"][name]
        if bandwidth < 10:
            options.append((KINDS.index("bw_increase"), len(names) + i, None))
        if bandwidth > 1:
            options.append((KINDS.index("bw_decrease"), len(names) + i, None))
    return options
