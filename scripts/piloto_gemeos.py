"""Piloto de gêmeos: a sonda contínua deixa a medição estável?

Para cada cenário do piloto, roda o MESMO experimento duas vezes (gêmeos A e B, mesma semente),
com a sonda atual e com a sonda contínua:

    runs_piloto/atual/A, atual/B, continua/A, continua/B   — cada uma com 00 (r0) e A0 (r0)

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
CONFIGS = {"atual": "configs/step_timing.yaml", "continua": "configs/step_timing_persistente.yaml"}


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


def cmd_escolher(args):
    from coord_seg_sla.experiments.scenarios import bank
    dados = json.loads(Path(args.ids).read_text())
    ids = dados.get("test_ids") or dados.get("train") or []
    escolhidos = escolher(bank(Path(args.scenarios)), ids, args.n)
    Path(args.saida).write_text(json.dumps({"test_ids": escolhidos}, indent=1))
    print(f"{len(escolhidos)} cenários → {args.saida}")


# ---------------------------------------------------------------- rodar
def cmd_rodar(args):
    import yaml
    from coord_seg_sla.experiments.collector import clean_reference, collect
    from coord_seg_sla.experiments.scenarios import bank
    from coord_seg_sla.net.instance import Instance

    ids = set(json.loads(Path(args.ids).read_text())["test_ids"])
    timings = {nome: yaml.safe_load((ROOT / caminho).read_text()) for nome, caminho in CONFIGS.items()}
    if timings["continua"].get("probe_mode") != "persistent":
        raise SystemExit("configs/step_timing_persistente.yaml sem probe_mode: persistent")
    instance = Instance(args.instance)
    for scenario in bank(Path(args.scenarios)):
        if scenario["id"] not in ids:
            continue
        for nome, timing in timings.items():           # as duas sondas intercaladas por cenário
            for gemeo in ("A", "B"):
                raiz = Path(args.output) / nome / gemeo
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
            if config not in CONFIGS or gemeo not in ("A", "B"):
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
    # compara as duas sondas só nos MESMOS cenários (cenários diferentes têm ataques de tamanhos diferentes)
    comuns_ids = set.intersection(*({r["sid"] for r in m} for m in medidas.values()))
    if comuns_ids and any(len(m) > len(comuns_ids) for m in medidas.values()):
        medidas = {c: [r for r in m if r["sid"] in comuns_ids] for c, m in medidas.items()}
        print(f"(usando só os {len(comuns_ids)} cenários completos nas duas sondas)\n")
    print(f"{'sonda':9s} {'cenários':>8s} {'ruído A0 dp':>12s} {'ruído 00 dp':>12s} "
          f"{'|Δ| janela média':>17s} {'mediana':>8s} {'sinal ataque':>13s} {'SNR':>6s}")
    for c, m in medidas.items():
        if not m:
            print(f"{c:9s} {0:8d}  (sem gêmeos completos)")
            continue
        jan = [x for r in m for x in r["janelas"]]
        ruido = _dp([r["ruido_a0"] for r in m])
        sinal = statistics.median(r["sinal"] for r in m)
        print(f"{c:9s} {len(m):8d} {ruido:12.3f} {_dp([r['ruido_00'] for r in m]):12.3f} "
              f"{statistics.mean(jan):17.3f} {statistics.median(jan):8.3f} {sinal:13.3f} {(sinal / ruido if ruido else float("inf")):6.2f}")
    comuns = {r["sid"]: r for r in medidas["atual"]}.keys() & {r["sid"]: r for r in medidas["continua"]}.keys()
    if comuns:
        a = {r["sid"]: abs(r["ruido_a0"]) + abs(r["ruido_00"]) for r in medidas["atual"]}
        c = {r["sid"]: abs(r["ruido_a0"]) + abs(r["ruido_00"]) for r in medidas["continua"]}
        melhor = sum(c[s] < a[s] for s in comuns)
        print(f"\nmesmos cenários: a sonda contínua teve gêmeos mais parecidos em {melhor}/{len(comuns)}")
    # por cenário: onde sobra o ruído com ataque
    por = {c: {r["sid"]: r for r in m} for c, m in medidas.items()}
    sids = sorted(set(por["atual"]) | set(por["continua"]))
    if sids:
        print(f"\npor cenário — |ruído| entre gêmeos (atual → contínua)")
        print(f"  {'cenário':10s} {'ataque':7s} {'perfil':6s} {'rede':6s} {'sem ataque (00)':>17s} {'com ataque (A0)':>17s}")
        for sid in sids:
            a, c = por["atual"].get(sid), por["continua"].get(sid)
            ref = a or c
            fmt = lambda r, k: f"{abs(r[k]):.2f}" if r else "  - "
            print(f"  {sid[:8]:10s} {str(ref['tipo']):7s} {str(ref['perfil']):6s} {str(ref['tamanho']):6s} "
                  f"{fmt(a, 'ruido_00'):>7s} → {fmt(c, 'ruido_00'):5s} {fmt(a, 'ruido_a0'):>9s} → {fmt(c, 'ruido_a0'):5s}")
        for c in CONFIGS:
            jan = collections.defaultdict(list)
            for r in medidas[c]:
                for fase, d in r["fases_a0"]:
                    jan[fase].append(d)
            if jan:
                print(f"  A0 [{c}] |Δ| médio por janela: " + "  ".join(
                    f"{f}={statistics.mean(v):.3f} (n={len(v)})" for f, v in sorted(jan.items())))
    # depois do ataque: a diferença é passageira? acompanha o intervalo variável antes da janela?
    for c in CONFIGS:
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
            print(f"  A0 [{c}] depois do ataque, |Δ| por janela: " + "  ".join(
                f"{k}ª={statistics.mean(v):.3f}" for k, v in sorted(pos.items()) if len(v) >= 2)
                + f"   | correlação com a diferença de intervalo antes da janela: {_spearman(xs, ys):+.2f} (n={len(xs)})")
    print("\nMeta: ruído dos gêmeos bem menor na 'continua', |Δ| média perto da mediana (sem saltos) e SNR maior.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("escolher")
    e.add_argument("--ids", required=True)
    e.add_argument("--n", type=int, default=10)
    e.add_argument("--saida", default="piloto_ids.json")
    e.add_argument("--scenarios", default=str(ROOT / "configs/scenarios_v2.yaml"))
    r = sub.add_parser("rodar")
    r.add_argument("--ids", required=True)
    r.add_argument("--cfg", required=True)
    r.add_argument("--scenarios", default=str(ROOT / "configs/scenarios_v2.yaml"))
    r.add_argument("--output", default="runs_piloto")
    r.add_argument("--instance", type=int, default=0)
    a = sub.add_parser("analisar")
    a.add_argument("roots", nargs="+")
    args = ap.parse_args(argv)
    {"escolher": cmd_escolher, "rodar": cmd_rodar, "analisar": cmd_analisar}[args.cmd](args)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
