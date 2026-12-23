"""Redes do dataset v2: grafo de switches, caminhos candidatos, carga legítima e atacante.

Tudo aqui é Python puro (sem Mininet), determinístico a partir de uma `Random`
e testável sem privilégios. A descrição produzida (`network`) é o contrato
entre o gerador de cenários (`scenarios_v2`), o ambiente (`fabric_graph`) e,
depois, o módulo de aprendizado.

Modelo:
  * switches com papel: ``edge`` (borda que hospeda serviços/réplicas, tipo
    MEC), ``core`` (agregação/núcleo) e ``access`` (um por grupo de clientes);
  * enlaces switch–switch com capacidade (Mbit/s) e atraso (ms);
  * cada grupo tem um serviço hospedado em UM edge e até ``K_PATHS`` caminhos
    candidatos (simples, sem passar por outros acessos nem por outros edges);
  * carga legítima por grupo (um fluxo UDP agregado), dimensionada para que o
    enlace mais carregado, com os caminhos padrão, atinja a utilização-alvo ρ_L;
  * um atacante, ligado a um ponto de entrada sorteado, com intensidade ι
    relativa à capacidade do gargalo do seu caminho até cada edge.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations

FAMILIES = ("star", "tree", "leaf_core", "ring")
ENTRY_KINDS = ("access", "core", "edge")
K_PATHS = 3
MAX_HOPS = 7
LEGIT_SIZE = 512          # bytes de payload do fluxo D-ITG por grupo
WIRE_OVERHEAD = 42        # Ethernet(14) + IP(20) + UDP(8)
LINK_SCALE = 20.0         # normalização da capacidade na observação (maior capacidade)


def link_name(u, v):
    """Nome canônico (ordenado) de um enlace não direcionado."""
    a, b = sorted((u, v))
    return f"{a}-{b}"


# ----------------------------------------------------------------- famílias --
def _star(groups, rng):
    """Um edge; um trânsito por grupo; cada acesso liga a dois trânsitos (como o v1)."""
    count = len(groups)
    edges, core = ["e0"], [f"c{i}" for i in range(count)]
    access = [f"a{i}" for i in range(count)]
    links = [(c, "e0") for c in core]
    for i, a in enumerate(access):
        links += [(a, core[i]), (a, core[(i + 1) % count])]
    return edges, core, access, links


def _tree(groups, rng):
    """Edges ← núcleo c0 ← agregadores; cada acesso é ligado a dois agregadores."""
    count = len(groups)
    n_edges = rng.randint(1, 2)
    n_agg = rng.randint(2, 3)
    edges = [f"e{j}" for j in range(n_edges)]
    core = ["c0"] + [f"c{k}" for k in range(1, n_agg + 1)]
    access = [f"a{i}" for i in range(count)]
    links = [("c0", e) for e in edges] + [("c0", core[k]) for k in range(1, n_agg + 1)]
    for i, a in enumerate(access):
        primary = 1 + i % n_agg
        links += [(a, core[primary]), (a, core[1 + (primary % n_agg)])]
    return edges, core, access, links


def _leaf_core(groups, rng):
    """Duas camadas: folhas (acessos) ligadas a ≥2 espinhas; espinhas ligadas aos edges."""
    count = len(groups)
    n_edges = rng.randint(1, 4)
    n_spine = rng.randint(2, 4)
    edges = [f"e{j}" for j in range(n_edges)]
    core = [f"c{k}" for k in range(n_spine)]
    access = [f"a{i}" for i in range(count)]
    links = [(c, e) for c in core for e in edges]
    for a in access:
        chosen = rng.sample(core, rng.randint(2, n_spine))
        links += [(a, c) for c in sorted(chosen)]
    return edges, core, access, links


def _ring(groups, rng):
    """Anel de agregadores (com corda se houver ≥5); edges e acessos ligados a dois vizinhos do anel."""
    count = len(groups)
    n_edges = rng.randint(1, 3)
    n_ring = rng.randint(3, 5)
    edges = [f"e{j}" for j in range(n_edges)]
    core = [f"c{k}" for k in range(n_ring)]
    access = [f"a{i}" for i in range(count)]
    ring = list(core)
    rng.shuffle(ring)
    links = [(ring[i], ring[(i + 1) % n_ring]) for i in range(n_ring)]
    if n_ring >= 5:   # uma corda faz a malha parcial
        i = rng.randrange(n_ring)
        j = (i + 2 + rng.randrange(n_ring - 3)) % n_ring
        links.append((ring[i], ring[j]))
    for node in edges + access:
        i = rng.randrange(n_ring)
        links += [(node, ring[i]), (node, ring[(i + 1) % n_ring])]
    return edges, core, access, links


BUILDERS = {"star": _star, "tree": _tree, "leaf_core": _leaf_core, "ring": _ring}


# ------------------------------------------------------------------ caminhos --
def adjacency(links):
    adj = defaultdict(set)
    for u, v in links:
        adj[u].add(v)
        adj[v].add(u)
    return adj


def candidate_paths(adj, delay, roles, source, target, k=K_PATHS, max_hops=MAX_HOPS):
    """Até `k` caminhos simples source→target, do mais curto ao mais longo.

    Nós intermediários não podem ser acessos nem outros edges: o tráfego de um
    grupo não atravessa a borda de outro serviço nem o acesso de outro grupo.
    Desempate por atraso total e pelos nomes, para ser determinístico.
    """
    found = []

    def walk(node, trail):
        if len(trail) > max_hops:
            return
        for nxt in sorted(adj[node]):
            if nxt in trail:
                continue
            if nxt == target:
                found.append(trail + [nxt])
            elif roles[nxt] == "core":
                walk(nxt, trail + [nxt])

    walk(source, [source])
    found.sort(key=lambda p: (len(p), sum(delay[link_name(a, b)] for a, b in zip(p, p[1:])), p))
    return found[:k]


def shortest_tree(adj, delay, roles, root):
    """Árvore de caminhos mínimos (por saltos, depois atraso) a partir de `root`.

    Só atravessa switches `core` (e o próprio `root`); acessos e edges são folhas.
    O pai é único por nó, então as rotas de volta ao atacante nunca se contradizem.
    """
    best = {root: (0, 0, [root])}
    frontier = [root]
    while frontier:
        nxt_frontier = []
        for node in sorted(frontier):
            hops, wait, trail = best[node]
            if node != root and roles[node] != "core":
                continue
            for nxt in sorted(adj[node]):
                cand = (hops + 1, wait + delay[link_name(node, nxt)], trail + [nxt])
                if nxt not in best or cand[:2] < best[nxt][:2]:
                    best[nxt] = cand
                    nxt_frontier.append(nxt)
        frontier = nxt_frontier
    return {node: trail for node, (_, _, trail) in best.items()}


def path_links(path):
    return [link_name(a, b) for a, b in zip(path, path[1:])]


def bottleneck(path, bandwidth):
    return min(bandwidth[name] for name in path_links(path))


# --------------------------------------------------------------------- carga --
def legit_load(groups, hosts_per_group, paths, bandwidth, rho, rng):
    """Divide a carga legítima entre os grupos para que max_l(util_l) = `rho`.

    `paths[g]` é o caminho padrão do grupo. Pesos ∝ nº de hosts × U(0.5, 1.5).
    Retorna ({grupo: pps}, {enlace: utilização prevista}).
    """
    weight = {g: hosts_per_group[g] * rng.uniform(0.5, 1.5) for g in groups}
    unit = defaultdict(float)
    for g in groups:
        for name in path_links(paths[g]):
            unit[name] += weight[g]
    peak = max(unit[name] / bandwidth[name] for name in unit)
    scale = rho / peak                      # Mbit/s de "fio" por unidade de peso
    pps, predicted = {}, defaultdict(float)
    bits = 8 * (LEGIT_SIZE + WIRE_OVERHEAD)
    for g in groups:
        pps[g] = max(1, round(weight[g] * scale * 1e6 / bits))
        for name in path_links(paths[g]):
            predicted[name] += pps[g] * bits / 1e6 / bandwidth[name]
    return pps, {name: round(value, 4) for name, value in sorted(predicted.items())}


# ------------------------------------------------------------------- atacante --
def sample_entry(kind, access, core, edges, adj, rng):
    """Escolhe o switch de entrada do atacante; devolve (switch, tipo efetivo)."""
    if kind == "core" and core:
        return rng.choice(sorted(core)), "core"
    if kind == "edge":
        near = sorted({n for e in edges for n in adj[e] if n in core})
        if near:
            return rng.choice(near), "edge"
        return rng.choice(sorted(edges)), "edge"
    return rng.choice(sorted(access)), "access"


# --------------------------------------------------------------------- rede --
def build_network(family, group_names, hosts_per_group, rho, entry_kind, capacities, delays, rng,
                  attempts=50):
    """Sorteia uma rede completa da `family`. Reamostra se algum grupo não tiver ≥2 caminhos."""
    count = len(group_names)
    for _ in range(attempts):
        edges, core, access, links = BUILDERS[family](group_names, rng)
        links = sorted({tuple(sorted(link)) for link in links})
        roles = {**{n: "edge" for n in edges}, **{n: "core" for n in core},
                 **{n: "access" for n in access}}
        used = {n for link in links for n in link}
        core = [n for n in core if n in used]
        roles = {n: r for n, r in roles.items() if n in used}
        bandwidth = {link_name(u, v): float(rng.choice(capacities)) for u, v in links}
        latency = {link_name(u, v): int(rng.choice(delays)) for u, v in links}
        adj = adjacency(links)
        service_edge = {g: rng.choice(sorted(edges)) for g in group_names}
        candidates = {}
        for i, g in enumerate(group_names):
            candidates[g] = candidate_paths(adj, latency, roles, access[i], service_edge[g])
        if any(len(p) < 2 for p in candidates.values()):
            continue
        default = {g: candidates[g][0] for g in group_names}
        pps, predicted = legit_load(group_names, hosts_per_group, default, bandwidth, rho, rng)
        n_attackers = rng.randint(1, 3)
        nodes = []
        for a in range(n_attackers):
            a_entry, a_kind = sample_entry(entry_kind, access, core, edges, adj, rng)
            a_tree = shortest_tree(adj, latency, roles, a_entry)
            a_paths = {g: a_tree[service_edge[g]] for g in group_names if service_edge[g] in a_tree}
            if len(a_paths) != count:
                break
            nodes.append(dict(
                entry=a_entry, entry_kind=a_kind,
                ip=f"10.253.0.{a + 1}", mac=f"02:ac:00:00:00:{a + 1:02x}",
                paths=a_paths,
                capacity_mbps={g: bottleneck(p, bandwidth) for g, p in a_paths.items()},
            ))
        if len(nodes) != n_attackers:
            continue
        return dict(
            family=family,
            switches={n: roles[n] for n in sorted(roles)},
            links=[dict(a=u, b=v, name=link_name(u, v), bw=bandwidth[link_name(u, v)],
                        delay_ms=latency[link_name(u, v)]) for u, v in links],
            groups={
                g: dict(access=access[i], edge=service_edge[g], paths=candidates[g],
                        load_pps=pps[g], load_size=LEGIT_SIZE)
                for i, g in enumerate(group_names)
            },
            load=dict(rho_target=rho, predicted_util=predicted),
            attacker=dict(
                # campos no topo = atacante 0 (representante), para os consumidores antigos;
                # `count`/`nodes` trazem os N atacantes (1..5) do modelo de ameaça multi-ingresso.
                entry=nodes[0]["entry"], entry_kind=nodes[0]["entry_kind"],
                requested_kind=entry_kind, paths=nodes[0]["paths"],
                capacity_mbps=nodes[0]["capacity_mbps"],
                count=n_attackers, nodes=nodes,
            ),
        )
    raise RuntimeError(f"Não foi possível montar a família {family}")


def describe(network):
    """Resumo numérico usado nos quotas, na auditoria e nos testes."""
    switches = network["switches"]
    return dict(
        family=network["family"],
        n_switches=len(switches),
        n_edges=sum(r == "edge" for r in switches.values()),
        n_core=sum(r == "core" for r in switches.values()),
        n_links=len(network["links"]),
        min_paths=min(len(g["paths"]) for g in network["groups"].values()),
        entry_kind=network["attacker"]["entry_kind"],
    )


def pairwise_disjoint_pairs(paths):
    """Quantos pares de caminhos candidatos não compartilham nenhum enlace."""
    sets = [set(path_links(p)) for p in paths]
    return sum(not (a & b) for a, b in combinations(sets, 2))
