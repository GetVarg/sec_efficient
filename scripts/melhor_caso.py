"""Experimento do MELHOR CASO: cada ação, aplicada na hora e no alvo certos, defende? (diagnóstico)

Pergunta: as ações são fracas, ou é a política que as usa mal? Aqui a política é um oráculo
(coord_seg_sla/experiments/oraculo.py): espera ver o ataque e aplica UMA ação do tipo pedido no grupo
atacado de verdade. Se nem assim a ação supera o ruído, a ação é fraca.

Por cenário (rep 0, a mesma semente de tráfego em todos os runs): 00, A0 (e, com --gemeo, um gêmeo do A0
para medir o ruído) e um AD com o oráculo por tipo de ação pedido em --runs, nomeado `<config>_<tipo>`:
configs `atual` (step_timing_v3.yaml, as ações de sempre) e `v4` (step_timing_v4.yaml: tempo novo e defesas da
v4). A análise também lê os runs `forte_*` dos melhores casos de 1/1 (config já apagada).

  escolher  (na BOOK, com os dados da coleta v3) sorteia os cenários: só de TREINO, com o ataque visível
            (custo do ataque ΣSLA(00) − ΣSLA(A0) ≥ 0,61 = 2× o ruído dos gêmeos — critério que só usa
            00 e A0, nunca o resultado de uma ação), repartidos por tipo de ataque e entre as máquinas
  rodar     (em cada máquina) roda os cenários da sua lista; retoma do que já terminou
  analisar  (na BOOK) ΔSLA de cada ação contra o A0 do mesmo cenário, em múltiplos do ruído, por tipo
            de ataque; o oráculo combinado; o ruído e o ritmo medidos nos gêmeos

Uso (melhor caso v4, PLANO §13):
    PYTHONPATH="$PWD" .venv/bin/python scripts/melhor_caso.py escolher runs_v3 ~/espelho_v3/*/runs_v3 \
        --total 35 --saida configs/melhor_caso_v4_ids.json
    sudo tmux new -d -s mcv4 "bash scripts/melhor_caso.sh"        # em cada máquina
    PYTHONPATH="$PWD" .venv/bin/python scripts/melhor_caso.py analisar runs_mc_v4 runs_mc_v4_gemeos ...
"""
import argparse
import collections
import hashlib
import json
import math
import re
import statistics
from pathlib import Path

CONFIGS = {"atual": "configs/step_timing_v3.yaml", "v4": "configs/step_timing_v4.yaml"}
# nomes de config que a análise reconhece nos runs (a `forte` de 1/1 — port hopping que remapeia + banda 25% +
# réplicas p/ UDP/ICMP — rodou nos melhores casos 1 e 2; a config foi apagada, os runs continuam legíveis)
NOMES = ("atual", "forte", "v4")
CURTO = {"port_hopping": "ph", "replica_increase": "ri", "replica_expand": "re", "redirect": "rd",
         "bw_decrease": "bw", "filtrar_origem": "fo", "limitar_origem": "lo", "port_remap": "pr"}
# oráculo combinado (PLANO §13, fixado antes): a ação certa por tipo de ataque
# (o "port hopping que remapeia" do critério fixado é a ação port_remap, separada do port_hopping desde §15)
COMBINADO = {"TCP": "pr", "HTTP": "pr", "POST": "pr", "STRESS": "pr", "SYN": "pr", "UDP": "fo", "ICMP": "fo"}
IDS = Path("configs/melhor_caso_ids.json")
LIMIAR = 0.61          # 2× o ruído mediano dos gêmeos (0,306)
RUIDO = 0.48           # dp do ruído do episódio (aprendibilidade, gêmeos)
POR_ATAQUE = 3
COTAS = {"book": 0.43, "pc4": 0.33, "mint35": 0.24}


def _ordem(sid):
    return hashlib.sha256(f"{sid}|melhor_caso".encode()).hexdigest()


def _n_durante(cenario, janela=2.5):
    from coord_seg_sla.experiments.scenarios import windows
    return [n for n, _ in windows(cenario["phases"], janela)].count("durante")


def cmd_escolher(args):
    from coord_seg_sla.experiments.scenarios import bank
    from scripts.custo_ataque import custos
    from scripts.piloto_gemeos import dividir
    treino = set(json.loads(Path(args.split).read_text())["train"])
    cenarios = {c["id"]: c for c in bank(Path(args.scenarios))}
    linhas = custos(args.roots, treino)
    por = collections.defaultdict(list)
    for x in linhas:
        if x["custo"] >= LIMIAR and _n_durante(cenarios[x["sid"]]) >= args.min_durante:
            por[str(x["strata"].get("attack_type"))].append(x["sid"])
    # até `por_ataque` por tipo; com --total, reparte o total o mais igual possível entre os tipos
    escolhidos, faltam = [], args.total
    for k, (ataque, sids) in enumerate(sorted(por.items(), key=lambda kv: len(kv[1]))):
        cota = (min(len(sids), -(-faltam // (len(por) - k))) if args.total else POR_ATAQUE)
        pegos = sorted(sids, key=_ordem)[:cota]
        escolhidos += pegos
        if args.total:
            faltam -= len(pegos)
    n = len(escolhidos)
    cotas = {m: round(f * n) for m, f in COTAS.items()}
    cotas["book"] += n - sum(cotas.values())
    reparto = dividir(list(cenarios.values()), escolhidos, cotas)
    por_ataque = collections.Counter(str((cenarios[s].get("strata") or {}).get("attack_type")) for s in escolhidos)
    saida = Path(args.saida)
    saida.write_text(json.dumps(dict(
        descricao="Experimento do melhor caso: cenários de TREINO com o ataque visível (custo ≥ 0,61, só 00/A0) e "
                  f"≥ {args.min_durante} janela(s) de ataque; "
                  + (f"{args.total} no total, repartidos entre os tipos" if args.total else f"até {POR_ATAQUE} por tipo")
                  + "; sorteio fixo pelo id",
        por_ataque=dict(sorted(por_ataque.items())), **reparto), indent=1))
    print(f"{n} cenários em {saida}: " + ", ".join(f"{m} {len(v)}" for m, v in reparto.items()))
    print("por tipo de ataque:", dict(sorted(por_ataque.items())),
          "| disponíveis:", {a: len(s) for a, s in sorted(por.items())})


def cmd_rodar(args):
    import yaml
    from coord_seg_sla.experiments.collector import clean_reference, collect
    from coord_seg_sla.experiments.oraculo import OraculoReativo
    from coord_seg_sla.experiments.scenarios import bank
    from coord_seg_sla.net.instance import Instance
    from scripts.schedule import _matar_orfaos
    import random
    ids = set(json.loads(Path(args.ids).read_text())[args.maquina])
    timings = {c: yaml.safe_load(Path(f).read_text()) for c, f in CONFIGS.items()}
    tipo_de = {v: k for k, v in CURTO.items()}
    runs = [r.strip() for r in args.runs.split(",")] if args.runs else [f"{c}_{k}" for c in CONFIGS for k in CURTO.values()]
    for r in runs:
        c, _, k = r.partition("_")
        if c not in CONFIGS or k not in tipo_de:
            raise SystemExit(f"run desconhecido: {r} (use <atual|forte>_<{'|'.join(CURTO.values())}>)")
    instance, out = Instance(0), Path(args.output)
    print(f"{len(ids)} cenários a rodar ({args.maquina}); runs: {runs}; ordem sorteada: {args.sortear_ordem}", flush=True)
    for scenario in bank(Path(args.scenarios)):
        if scenario["id"] not in ids:
            continue
        _matar_orfaos()
        base = timings[args.base]       # 00 e A0 com a mesma config de tempo dos runs (v4: fases novas)
        clean, calibrated = clean_reference(out, instance, scenario, base, args.cfg, 0)
        print(clean, flush=True)
        fila = ["A0"] + (["A0g"] if args.gemeo else []) + runs
        if args.sortear_ordem:    # ordem fixa por cenário (retomável), diferente entre cenários
            random.Random(_ordem(scenario["id"])).shuffle(fila)
        for r in fila:
            if r in ("A0", "A0g"):   # o gêmeo é o A0 de novo, em <saída>_gemeos (mede o ruído)
                destino = out if r == "A0" else out.with_name(out.name + "_gemeos")
                print(collect(destino, instance, calibrated, base, args.cfg, "nothing", 0, attack=True), flush=True)
                continue
            c, _, k = r.partition("_")
            print(collect(out, instance, calibrated, timings[c], args.cfg, r, 0,
                          attack=True, agent=OraculoReativo(tipo_de[k])), flush=True)


RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r0$")


def carregar(roots):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    cfg = RewardConfig(lam_op=0.15, rollback_bonus=0.05)
    out = collections.defaultdict(dict)
    for raiz in map(Path, roots):
        for pronto in raiz.glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if not m or not (pronto / "steps.csv").exists():
                continue
            meta, rows = load_run(pronto)
            agiu = any(r["action"]["action_type"] != "NOTHING" for r in rows[1:])
            nome = m["variant"] if m["variant"] != "AD" else m["name"]
            fases = [(r.get("resources") or {}).get("phase") for r in rows[1:]]
            if nome == "A0" and raiz.name.endswith("_gemeos"):
                nome = "A0g"
            termos = episode_rewards(meta["scenario"], rows, cfg)["sla"]
            out[m["sid"]][nome] = dict(sla=sum(termos), termos=termos, agiu=agiu,
                                       ataque=str((meta["scenario"].get("strata") or {}).get("attack_type")),
                                       n_durante=fases.count("durante"),
                                       atrasos=[(r.get("resources") or {}).get("cadence_late_s") for r in rows
                                                if (r.get("resources") or {}).get("cadence_late_s") is not None])
    return out


def _ic_baixo(v):
    return (statistics.mean(v) - 1.96 * statistics.stdev(v) / math.sqrt(len(v))) if len(v) > 1 else float("nan")


def _resumo(v):
    if not v:
        return "—"
    m = statistics.mean(v)
    e = 1.96 * statistics.stdev(v) / math.sqrt(len(v)) if len(v) > 1 else float("nan")
    return f"{m:+.3f} [{m - e:+.3f}, {m + e:+.3f}] ({m / RUIDO:+.2f}× ruído, vence {sum(x > 0 for x in v)}/{len(v)})"


def analisar(dados):
    L = [f"{len(dados)} cenários | ΔSLA = ΣSLA(ação) − ΣSLA(A0), mesmo cenário e semente; ruído do episódio ≈ {RUIDO}"]
    janelas = collections.Counter(c["A0"]["n_durante"] for c in dados.values() if "A0" in c)
    L.append("janelas da fase 'durante' por cenário (A0): " + ", ".join(f"{k}: {v}" for k, v in sorted(janelas.items()))
             + "  — com 1 só, a defesa reativa vê o ataque quando ele já acabou")
    gemeos = [c for c in dados.values() if "A0" in c and "A0g" in c]
    if gemeos:
        por_janela = [x - y for c in gemeos for x, y in zip(c["A0g"]["termos"], c["A0"]["termos"])]
        ep = [c["A0g"]["sla"] - c["A0"]["sla"] for c in gemeos]
        atrasos = [a for c in dados.values() for r in c.values() for a in r.get("atrasos", [])]
        ritmo = sum(a > 0.05 for a in atrasos) / len(atrasos) if atrasos else float("nan")
        L.append(f"GÊMEOS ({len(gemeos)}): ruído por janela dp {statistics.pstdev(por_janela):.3f} (v3: 0.157) | "
                 f"ruído do episódio dp {statistics.pstdev(ep):.3f} (v3: {RUIDO}) | "
                 f"ritmo: {ritmo:.1%} das janelas atrasadas (máx. 5%)")
    # runs em que o oráculo NÃO agiu são o A0 de novo, com a mesma semente: medem o ruído de graça
    parados = [c[n]["sla"] - c["A0"]["sla"] for c in dados.values() if "A0" in c
               for n in c if n not in ("00", "A0", "A0g") and not c[n]["agiu"]]
    if len(parados) > 1:
        L.append(f"ruído medido nos runs em que o oráculo não agiu (= A0 de novo): dp {statistics.pstdev(parados):.3f} "
                 f"em {len(parados)} runs (gêmeos: {RUIDO})")
    for titulo, so_agiu in (("TODOS OS CENÁRIOS", False), ("SÓ ONDE O ORÁCULO AGIU", True)):
        for config in NOMES:
            L.append(f"\n=== {titulo} — config {config}")
            for tipo, curto in CURTO.items():
                nome = f"{config}_{curto}"
                sel = [c for c in dados.values() if nome in c and "A0" in c and (c[nome]["agiu"] or not so_agiu)]
                d = [c[nome]["sla"] - c["A0"]["sla"] for c in sel]
                agiu = sum(c[nome]["agiu"] for c in sel)
                L.append(f"  {tipo:<17} {_resumo(d)}  agiu em {agiu}/{len(d)}")
    L.append("\n=== forte − atual (mesma ação, mesmo cenário; todos | só onde os dois agiram | onde nenhum agiu)")
    for tipo, curto in CURTO.items():
        pares = [(c[f"forte_{curto}"], c[f"atual_{curto}"]) for c in dados.values()
                 if f"forte_{curto}" in c and f"atual_{curto}" in c]
        todos = [f["sla"] - a["sla"] for f, a in pares]
        ambos = [f["sla"] - a["sla"] for f, a in pares if f["agiu"] and a["agiu"]]
        nenhum = [f["sla"] - a["sla"] for f, a in pares if not f["agiu"] and not a["agiu"]]
        L.append(f"  {tipo:<17} {_resumo(todos)}")
        L.append(f"  {'':<17} agiram: {_resumo(ambos)}")
        L.append(f"  {'':<17} nenhum agiu (só a config muda): {_resumo(nenhum)}")
    for config in NOMES:
        nomes = {f"{config}_{k}" for k in set(COMBINADO.values())}
        sel = [(c, f"{config}_{COMBINADO.get(c['A0']['ataque'])}") for c in dados.values() if "A0" in c]
        d = [c[n]["sla"] - c["A0"]["sla"] for c, n in sel if n in c]
        if d and all(any(n in c for c in dados.values()) for n in nomes):
            ok = bool(d) and statistics.mean(d) >= 0.5 * RUIDO and _ic_baixo(d) > 0
            L.append(f"\n=== ORÁCULO COMBINADO — config {config} (port_remap nos ataques por conexão e SYN, "
                     f"filtro nos volumétricos)")
            L.append(f"  {_resumo(d)}")
            L.append(f"  critério (≥ {0.5 * RUIDO:.2f} com IC 95% > 0): {'PASSA' if ok else 'NÃO PASSA'}")
    L.append("\n=== por tipo de ataque, SÓ ONDE O ORÁCULO AGIU: ΔSLA médio contra o A0 (n)")
    ataques = sorted({c["A0"]["ataque"] for c in dados.values() if "A0" in c})
    cols = [f"{c}_{k}" for c in NOMES for k in CURTO.values()
            if any(f"{c}_{k}" in x for x in dados.values())]
    L.append("  " + "ataque".ljust(8) + "".join(f"{c:>10}" for c in cols))
    for a in ataques:
        linha = "  " + a.ljust(8)
        for nome in cols:
            d = [c[nome]["sla"] - c["A0"]["sla"] for c in dados.values()
                 if "A0" in c and c["A0"]["ataque"] == a and nome in c and c[nome]["agiu"]]
            linha += f"{statistics.mean(d):>+8.2f}({len(d)})" if d else f"{'—':>10}"
        L.append(linha)
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("escolher")
    e.add_argument("roots", nargs="+")
    e.add_argument("--split", default="configs/split_v3.json")
    e.add_argument("--scenarios", default="configs/scenarios_v2.yaml")
    e.add_argument("--min-durante", type=int, default=1, help="só cenários com pelo menos N janelas de ataque")
    e.add_argument("--total", type=int, default=None, help="nº total de cenários (repartido entre os tipos)")
    e.add_argument("--saida", default=str(IDS))
    r = sub.add_parser("rodar")
    r.add_argument("--ids", default=str(IDS))
    r.add_argument("--runs", default=None, help="ex.: atual_ph,forte_ph,atual_rd (padrão: todos)")
    r.add_argument("--sortear-ordem", action="store_true", help="sorteia a ordem do A0 e dos runs em cada cenário")
    r.add_argument("--base", default="atual", choices=list(CONFIGS), help="config de tempo do 00 e do A0")
    r.add_argument("--gemeo", action="store_true", help="também roda um gêmeo do A0 (em <saída>_gemeos)")
    r.add_argument("--maquina", required=True)
    r.add_argument("--cfg", default="/usr/local/etc/snort/snort.lua")
    r.add_argument("--scenarios", default="configs/scenarios_v2.yaml")
    r.add_argument("--output", default="runs_mc")
    a = sub.add_parser("analisar")
    a.add_argument("roots", nargs="+")
    args = ap.parse_args(argv)
    if args.cmd == "escolher":
        cmd_escolher(args)
    elif args.cmd == "rodar":
        cmd_rodar(args)
    else:
        print(analisar(carregar(args.roots)))


if __name__ == "__main__":
    main()
