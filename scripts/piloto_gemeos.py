"""Piloto de gêmeos: a sonda contínua deixa a medição estável?

Para cada cenário do piloto, roda o MESMO experimento duas vezes (gêmeos A e B, mesma semente),
em cada configuração de execução:

    atual     — como sempre foi (configs/step_timing.yaml)
    continua  — sonda de SLA aberta uma vez por episódio (step_timing_persistente.yaml)
    estavel   — sonda contínua + tráfego legítimo contínuo + ritmo fixo entre janelas (step_timing_estavel.yaml)
    trafego   — sonda contínua + tráfego legítimo contínuo, SEM ritmo fixo (step_timing_trafego.yaml)
    rapido    — trafego + processamento rápido (resultado idêntico) + ritmo fixo de 5 s (step_timing_rapido.yaml)
    captura   — rapido + captura contínua recortada pelo horário da janela (step_timing_captura.yaml)
    captura75 — captura com passo de 7,5 s em vez de 5 s (step_timing_captura75.yaml)

    runs_piloto/<config>/A e /B — cada uma com 00 (r0) e A0 (r0)

Se a medição for estável, os gêmeos dão o mesmo SLA. O `analisar` compara as duas sondas:
ruído entre gêmeos (com e sem ataque), saltos por janela e quanto o ataque aparece acima do ruído.

Subcomandos:
    escolher  — sorteia N cenários de treino estratificados (perfil do ataque × tamanho da rede)
    rodar     — roda os gêmeos dos cenários de uma lista (retoma o que já terminou)
    analisar  — junta as pastas das máquinas e compara "atual" × "continua"

Uso:
    python3 scripts/piloto_gemeos.py escolher --ids train_ids_cycle.json --n 10 --saida piloto_ids.json
    sudo .venv/bin/python -m scripts.piloto_gemeos rodar --ids piloto_ids/ids_book.json --cfg /usr/local/etc/snort/snort.lua
    PYTHONPATH="$PWD" .venv/bin/python scripts/piloto_gemeos.py analisar runs_piloto ~/piloto_junto/mint35 ~/piloto_junto/pc4
"""
import argparse
import collections
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = {"atual": "configs/step_timing.yaml", "continua": "configs/step_timing_persistente.yaml",
           "estavel": "configs/step_timing_estavel.yaml", "trafego": "configs/step_timing_trafego.yaml",
           "rapido": "configs/step_timing_rapido.yaml", "captura": "configs/step_timing_captura.yaml",
           "captura75": "configs/step_timing_captura75.yaml"}
# pastas guardadas de rodadas anteriores (não são rodadas de novo; entram só na análise)
ARQUIVADAS = ("continua_manha",)


# ---------------------------------------------------------------- escolher
def escolher(cenarios, ids, n):
    """Round-robin por (perfil, tamanho), na ordem do banco: amostra estratificada e determinística."""
    ids = set(ids)
    grupos = collections.defaultdict(list)
    for s in cenarios:
        if s["id"] in ids:
            st = s.get("strata", {})
            grupos[(st.get("profile") or s.get("attack", {}).get("profile"), st.get("size"))].append(s["id"])
    chaves, escolhidos = sorted(grupos, key=str), []
    while len(escolhidos) < n and any(grupos[k] for k in chaves):
        for k in chaves:
            if grupos[k] and len(escolhidos) < n:
                escolhidos.append(grupos[k].pop(0))
    return escolhidos


def dividir(cenarios, escolhidos, cotas):
    """Reparte os escolhidos entre as máquinas: a última máquina da lista (a mais fraca) fica com os
    MENORES; o resto é distribuído em rodízio, do maior para o menor, entre as outras."""
    tam = {c["id"]: len(c["topology"]) for c in cenarios if c["id"] in set(escolhidos)}
    ordem = sorted(escolhidos, key=lambda i: tam.get(i, 0))
    nomes = list(cotas)
    fraca, fortes = nomes[-1], nomes[:-1]
    out = {n: [] for n in nomes}
    out[fraca] = ordem[: cotas[fraca]]
    resto = list(reversed(ordem[cotas[fraca]:]))
    i = 0
    while resto:
        n = fortes[i % len(fortes)]
        if len(out[n]) < cotas[n]:
            out[n].append(resto.pop(0))
        i += 1
        if i > 10 * len(escolhidos) + 10:
            break
    return out


def cmd_escolher(args):
    from coord_seg_sla.experiments.scenarios import bank
    dados = json.loads(Path(args.ids).read_text())
    ids = dados.get("test_ids") or dados.get("train") or []
    fora = set()
    for f in args.excluir or []:
        fora |= set(json.loads(Path(f).read_text()).get("test_ids", []))
    cenarios = list(bank(Path(args.scenarios)))
    escolhidos = escolher(cenarios, [i for i in ids if i not in fora], args.n)
    if args.dividir:
        cotas = {k: int(v) for k, v in (x.split(":") for x in args.dividir.split(","))}
        for nome, lista in dividir(cenarios, escolhidos, cotas).items():
            destino = Path(args.saida.replace("{m}", nome))
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(json.dumps({"test_ids": lista}, indent=1))
            print(f"{nome}: {len(lista)} cenários → {destino}")
        return
    Path(args.saida).write_text(json.dumps({"test_ids": escolhidos}, indent=1))
    print(f"{len(escolhidos)} cenários → {args.saida}")


# ---------------------------------------------------------------- rodar
def limpar_interfaces(worker_id):
    """Remove interfaces residuais w{id}_ de uma simulação interrompida (o `mn -c` não as reconhece).

    Mesma limpeza que o scripts/schedule.py faz antes de cada job; só toca nas interfaces desta instância.
    """
    import subprocess
    subprocess.run(
        f'for i in $(ip -o link show | grep -oE "w{worker_id}_[^ @]+" | sort -u); do ip link del "$i" 2>/dev/null; done',
        shell=True, stderr=subprocess.DEVNULL,
    )


def cmd_rodar(args):
    import yaml
    from coord_seg_sla.experiments.collector import clean_reference, collect
    from coord_seg_sla.experiments.scenarios import bank
    from coord_seg_sla.net.instance import Instance

    ids = set(json.loads(Path(args.ids).read_text())["test_ids"])
    nomes = args.configs or list(CONFIGS)
    desconhecidas = set(nomes) - set(CONFIGS)
    if desconhecidas:
        raise SystemExit(f"configurações desconhecidas: {sorted(desconhecidas)}")
    timings = {nome: yaml.safe_load((ROOT / CONFIGS[nome]).read_text()) for nome in nomes}
    if "continua" in timings and timings["continua"].get("probe_mode") != "persistent":
        raise SystemExit("configs/step_timing_persistente.yaml sem probe_mode: persistent")
    if "estavel" in timings and not (timings["estavel"].get("traffic_mode") == "continuous"
                                     and timings["estavel"].get("fixed_cadence")):
        raise SystemExit("configs/step_timing_estavel.yaml sem traffic_mode: continuous / fixed_cadence")
    if "trafego" in timings and not (timings["trafego"].get("traffic_mode") == "continuous"
                                     and timings["trafego"].get("probe_mode") == "persistent"
                                     and not timings["trafego"].get("fixed_cadence")):
        raise SystemExit("configs/step_timing_trafego.yaml: esperado sonda contínua + tráfego contínuo, sem ritmo fixo")
    if "captura" in timings and timings["captura"].get("capture_mode") != "continuous":
        raise SystemExit("configs/step_timing_captura.yaml: esperado capture_mode: continuous")
    if "captura75" in timings and not (timings["captura75"].get("capture_mode") == "continuous"
                                       and timings["captura75"].get("processing_budget_s") == 5.0):
        raise SystemExit("configs/step_timing_captura75.yaml: esperado captura contínua com folga de 5 s")
    if "rapido" in timings and not (timings["rapido"].get("processing") == "rapido"
                                    and timings["rapido"].get("fixed_cadence")):
        raise SystemExit("configs/step_timing_rapido.yaml: esperado processing: rapido + fixed_cadence")
    instance = Instance(args.instance)
    for scenario in bank(Path(args.scenarios)):
        if scenario["id"] not in ids:
            continue
        for nome, timing in timings.items():           # as duas sondas intercaladas por cenário
            for gemeo in ("A", "B"):
                raiz = Path(args.output) / nome / gemeo
                limpar_interfaces(instance.worker_id)
                clean, calibrated = clean_reference(raiz, instance, scenario, timing, args.cfg, 0)
                print(clean, flush=True)
                print(collect(raiz, instance, calibrated, timing, args.cfg, "nothing", 0, attack=True), flush=True)


# ---------------------------------------------------------------- analisar
def _sla(scenario, pasta):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    _, rows = load_run(pasta)
    return episode_rewards(scenario, rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))["sla"]


def _fases(pasta):
    from coord_seg_sla.learning.reward import load_run
    _, rows = load_run(pasta)
    return [(r.get("resources") or {}).get("phase") or "?" for r in rows[1:]]


def _processamento(pasta):
    """processing_s de cada linha (tempo gasto depois de medir a janela, antes da próxima)."""
    import csv
    with (Path(pasta) / "steps.csv").open(encoding="utf8", newline="") as f:
        out = []
        for r in csv.DictReader(f):
            try:
                out.append(float(r.get("processing_s")))
            except (TypeError, ValueError):
                out.append(None)
    return out


def _spearman(x, y):
    if len(x) < 3:
        return float("nan")
    rk = lambda v: {i: k for k, i in enumerate(sorted(range(len(v)), key=lambda i: v[i]))}
    rx, ry = rk(x), rk(y)
    mx, my = (len(x) - 1) / 2, (len(y) - 1) / 2
    num = sum((rx[i] - mx) * (ry[i] - my) for i in range(len(x)))
    den = (sum((rx[i] - mx) ** 2 for i in range(len(x))) * sum((ry[i] - my) ** 2 for i in range(len(y)))) ** 0.5
    return num / den if den else float("nan")


def coletar(roots):
    """{config: {sid: {(gemeo, variante): pasta}}}"""
    out = collections.defaultdict(lambda: collections.defaultdict(dict))
    for root in map(Path, roots):
        for pronto in root.glob("*/*/*/*-nothing-r0/pronto"):
            config, gemeo = pronto.parents[3].name, pronto.parents[2].name
            if (config not in CONFIGS and config not in ARQUIVADAS) or gemeo not in ("A", "B"):
                continue
            sid, variante = pronto.parent.name.split("-")[:2]
            out[config][sid][(gemeo, variante)] = pronto
    return out


def medir(por_sid):
    """Ruído dos gêmeos e sinal do ataque, com os limites do gêmeo A para os quatro runs."""
    res = []
    for sid, p in sorted(por_sid.items()):
        if not all(k in p for k in (("A", "00"), ("A", "A0"), ("B", "00"), ("B", "A0"))):
            continue
        cen = json.loads((p[("A", "A0")] / "manifest.json").read_text())["scenario"]
        a0a, a0b = _sla(cen, p[("A", "A0")]), _sla(cen, p[("B", "A0")])
        c0a, c0b = _sla(cen, p[("A", "00")]), _sla(cen, p[("B", "00")])
        if len(a0a) != len(a0b) or len(c0a) != len(c0b):
            continue
        st = cen.get("strata") or {}
        pa, pb = _processamento(p[("A", "A0")]), _processamento(p[("B", "A0")])
        # janela i (decisão i, linha i): o intervalo antes dela é o processamento da linha i-1
        gap = [abs(pa[i] - pb[i]) if None not in (pa[i], pb[i]) else None for i in range(len(pa))]
        res.append(dict(sid=sid, tipo=st.get("attack_type"), tamanho=st.get("size"), perfil=st.get("profile"),
                        fases_a0=list(zip(_fases(p[("A", "A0")]), [abs(x - y) for x, y in zip(a0a, a0b)])),
                        gaps=gap[:len(a0a)],
                        ruido_a0=sum(a0b) - sum(a0a), ruido_00=sum(c0b) - sum(c0a),
                        janelas=[abs(x - y) for x, y in zip(a0a, a0b)] + [abs(x - y) for x, y in zip(c0a, c0b)],
                        sinal=sum(c0a) - sum(a0a)))
    return res


def _dp(v):
    return statistics.pstdev(v) if len(v) > 1 else float("nan")


def cmd_analisar(args):
    dados = coletar(args.roots)
    medidas = {c: medir(dados.get(c, {})) for c in CONFIGS}
    presentes = [c for c in CONFIGS if medidas[c]]
    if not presentes:
        raise SystemExit("nenhum cenário com gêmeos completos")
    # compara as configurações só nos MESMOS cenários (cenários diferentes têm ataques de tamanhos diferentes)
    comuns_ids = set.intersection(*({r["sid"] for r in medidas[c]} for c in presentes))
    if comuns_ids and any(len(medidas[c]) > len(comuns_ids) for c in presentes):
        medidas = {c: [r for r in m if r["sid"] in comuns_ids] for c, m in medidas.items()}
        print(f"(usando só os {len(comuns_ids)} cenários completos em todas as configurações: {', '.join(presentes)})\n")
    print(f"{'config':9s} {'cenários':>8s} {'ruído A0 dp':>12s} {'ruído 00 dp':>12s} "
          f"{'|Δ| janela média':>17s} {'mediana':>8s} {'sinal ataque':>13s} {'SNR':>6s}")
    for c in presentes:
        m = medidas[c]
        jan = [x for r in m for x in r["janelas"]]
        ruido = _dp([r["ruido_a0"] for r in m])
        sinal = statistics.median(r["sinal"] for r in m)
        snr = sinal / ruido if ruido else float("inf")
        print(f"{c:9s} {len(m):8d} {ruido:12.3f} {_dp([r['ruido_00'] for r in m]):12.3f} "
              f"{statistics.mean(jan):17.3f} {statistics.median(jan):8.3f} {sinal:13.3f} {snr:6.2f}")

    por = {c: {r["sid"]: r for r in medidas[c]} for c in presentes}
    tot = lambda r: abs(r["ruido_a0"]) + abs(r["ruido_00"])
    print()
    for i, a in enumerate(presentes):
        for b in presentes[i + 1:]:
            comuns = por[a].keys() & por[b].keys()
            if comuns:
                print(f"gêmeos mais parecidos com '{b}' do que com '{a}': "
                      f"{sum(tot(por[b][s]) < tot(por[a][s]) for s in comuns)}/{len(comuns)} cenários")

    sids = sorted(set().union(*(por[c].keys() for c in presentes)))
    print(f"\npor cenário — |ruído| entre gêmeos ({' → '.join(presentes)})")
    print(f"  {'cenário':10s} {'ataque':7s} {'perfil':6s} {'rede':6s}  {'sem ataque (00)':24s} {'com ataque (A0)':24s}")
    for sid in sids:
        ref = next(por[c][sid] for c in presentes if sid in por[c])
        col = lambda k: " → ".join(f"{abs(por[c][sid][k]):.2f}" if sid in por[c] else "  - " for c in presentes)
        print(f"  {sid[:8]:10s} {str(ref['tipo']):7s} {str(ref['perfil']):6s} {str(ref['tamanho']):6s}  "
              f"{col('ruido_00'):24s} {col('ruido_a0'):24s}")

    print("\nA0 — |Δ| médio por janela, por fase:")
    for c in presentes:
        jan = collections.defaultdict(list)
        for r in medidas[c]:
            for fase, d in r["fases_a0"]:
                jan[fase].append(d)
        print(f"  [{c:8s}] " + "  ".join(f"{f}={statistics.mean(v):.3f} (n={len(v)})" for f, v in sorted(jan.items())))

    print("\nA0 — depois do ataque: |Δ| na 1ª, 2ª... janela e correlação com a diferença de intervalo antes dela:")
    for c in presentes:
        pos = collections.defaultdict(list)
        xs, ys = [], []
        for r in medidas[c]:
            k = 0
            for (fase, d), g in zip(r["fases_a0"], r["gaps"]):
                if fase == "depois":
                    k += 1
                    pos[k].append(d)
                    if g is not None:
                        xs.append(g)
                        ys.append(d)
        if pos:
            print(f"  [{c:8s}] " + "  ".join(f"{k}ª={statistics.mean(v):.3f}" for k, v in sorted(pos.items()) if len(v) >= 2)
                  + f"   | correlação: {_spearman(xs, ys):+.2f} (n={len(xs)})")
    print("\nRegra combinada: adotar 'estavel' se o ruído 00 cair pelo menos à metade do da 'continua' "
          "e as janelas 'depois' caírem de forma clara.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("escolher")
    e.add_argument("--ids", required=True)
    e.add_argument("--n", type=int, default=10)
    e.add_argument("--saida", default="piloto_ids.json",
                   help="com --dividir, use {m} no nome (p.ex. piloto_ids/ids2_{m}.json)")
    e.add_argument("--excluir", nargs="*", default=None, help="listas de ids já usados (não repete)")
    e.add_argument("--dividir", default=None, help="cotas por máquina, a mais fraca por último: book:5,pc4:4,mint35:3")
    e.add_argument("--scenarios", default=str(ROOT / "configs/scenarios_v2.yaml"))
    r = sub.add_parser("rodar")
    r.add_argument("--ids", required=True)
    r.add_argument("--cfg", required=True)
    r.add_argument("--scenarios", default=str(ROOT / "configs/scenarios_v2.yaml"))
    r.add_argument("--output", default="runs_piloto")
    r.add_argument("--instance", type=int, default=0)
    r.add_argument("--configs", nargs="*", default=None,
                   help=f"quais configurações rodar (padrão: todas — {', '.join(CONFIGS)}); o que já terminou é pulado")
    a = sub.add_parser("analisar")
    a.add_argument("roots", nargs="+")
    args = ap.parse_args(argv)
    {"escolher": cmd_escolher, "rodar": cmd_rodar, "analisar": cmd_analisar}[args.cmd](args)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
