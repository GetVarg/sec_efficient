"""Auditoria do dataset v2: integridade e sanidade física dos runs concluídos.

Roda em qualquer máquina de coleta (só stdlib + `net.attack_cmds`; não precisa de torch), então dá para
auditar cada `runs_v2` por SSH antes de agregar.

  python -m scripts.audit_v2 runs_v2 [outra_raiz ...] [--json auditoria_v2.json]

O que confere, por run (`pronto/`):
  * manifest.json e steps.csv existem; o sha256 do steps.csv bate com o do manifest;
  * a pasta, o `episode` das linhas e o id do cenário concordam; variante da linha = variante do manifest;
  * passos contíguos e JSON legível em observation/resources/ground_truth;
  * 00 e A0 só têm ação ociosa; o 00 não tem pacote de ataque entregue; A0/AD de ataques ICMP/UDP/SYN
    têm pacotes entregues durante o ataque.
Por cenário: variantes presentes (00, A0, AD), cópias duplicadas com calibrações de SLA diferentes,
mesmo nº de passos nas três variantes.
Sanidade física (cenários completos, por estrato): taxa de violação do A0, Δ(durante−antes), piso do 00,
erro da carga prevista e razão ataque entregue/pedido. O ganho do AD sobre o A0 fica a cargo do
`scripts.pilot_v2_report` (precisa do código de recompensa).
"""

import argparse
import csv
import hashlib
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

from coord_seg_sla.net import attack_cmds

csv.field_size_limit(10 ** 9)
VARIANTS = ("00", "A0", "AD")
VOLUMETRIC = ("ICMP", "UDP", "SYN")


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_run(folder):
    """Lê um `pronto/`. Devolve (manifest, linhas, problemas); linhas = [] se ilegível."""
    problems = []
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    steps = folder / "steps.csv"
    if not steps.exists():
        return manifest, [], ["steps.csv ausente"]
    if sha256(steps) != manifest.get("sha256"):
        problems.append("sha256 do steps.csv não bate com o manifest")
    with steps.open(encoding="utf8", newline="") as stream:
        raw = list(csv.DictReader(stream))
    rows = []
    for row in raw:
        try:
            rows.append(dict(row, step=int(row["step"]),
                             observation=json.loads(row["observation"]),
                             resources=json.loads(row["resources"]),
                             ground_truth=json.loads(row["ground_truth"])))
        except (ValueError, KeyError, TypeError) as error:
            problems.append(f"linha ilegível (passo {row.get('step')}): {error!r}")
            break
    rows.sort(key=lambda r: r["step"])
    if not rows:
        problems.append("sem passos")
        return manifest, [], problems
    first = rows[0]["step"]
    if [r["step"] for r in rows] != list(range(first, first + len(rows))):
        problems.append("passos não contíguos")
    scenario = manifest["scenario"]
    if any(r["episode"] != scenario["id"] for r in rows):
        problems.append("`episode` das linhas difere do id do cenário")
    if any(r["variant"] != manifest["variant"] for r in rows):
        problems.append("variante das linhas difere do manifest")
    if folder.parent.name.split("-")[0] != scenario["id"]:
        problems.append("nome da pasta difere do id do cenário")
    if scenario.get("schema") != 2:
        problems.append(f"schema {scenario.get('schema')!r} (esperado 2)")
    delivered = [sum(r["ground_truth"].get("delivered_packets", {}).values()) for r in rows]
    during = [d for d, r in zip(delivered, rows) if r["resources"].get("phase") == "durante"]
    kind = scenario["attack"]["type"]
    if manifest["variant"] in ("00", "A0") and any(r["resources"].get("effective") is not False for r in rows):
        problems.append("ação não ociosa numa variante sem defesa")
    if manifest["variant"] == "00" and sum(delivered) > 0:
        problems.append("00 (sem ataque) tem pacotes de ataque entregues")
    if manifest["variant"] != "00" and kind in VOLUMETRIC and not sum(during):
        problems.append(f"ataque {kind} sem nenhum pacote entregue durante a fase de ataque")
    return manifest, rows, problems


def violations(scenario, rows):
    names = sorted(scenario["classes"])
    return [[min(r["observation"]["sla"][i][1:]) < 0 for i in range(len(names))] for r in rows]


def rate(flags):
    return sum(flags) / len(flags) if flags else float("nan")


def metrics(scenario, clean, a0):
    names = sorted(scenario["classes"])
    phases = [r["resources"]["phase"] for r in a0]
    any_a0 = [any(w) for w in violations(scenario, a0)]
    before = [x for x, p in zip(any_a0, phases) if p == "antes"]
    during = [x for x, p in zip(any_a0, phases) if p == "durante"]
    floor = defaultdict(list)
    for window in violations(scenario, clean):
        for i, name in enumerate(names):
            floor["all"].append(window[i])
            floor[scenario["classes"][name]["sla_class"]].append(window[i])
    rho = scenario["network"]["load"]["rho_target"]
    n_groups = len(names)
    util = [max(r["observation"]["kpi"][n_groups + j][1] for j in range(len(scenario["network"]["links"])))
            for r in clean]
    out = dict(a0_rate=rate(any_a0), a0_delta=rate(during) - rate(before),
               floor={k: rate(v) for k, v in floor.items()}, load_error=abs(st.mean(util) - rho) / rho,
               load_bias=(st.mean(util) - rho) / rho, attack_ratio=None, attack_pps=None)
    kind = scenario["attack"]["type"]
    attacker = scenario["network"]["attacker"]
    delivered = [sum(r["ground_truth"].get("delivered_packets", {}).values())
                 for r, p in zip(a0, phases) if p == "durante"]
    seconds = [float(r["duration_s"]) for r, p in zip(a0, phases) if p == "durante"]
    if delivered:   # pacotes/s do atacante durante a fase de ataque, para QUALQUER tipo (0 = o ataque não saiu)
        out["attack_pps"] = st.mean(d / s for d, s in zip(delivered, seconds))
    if kind in VOLUMETRIC and delivered:
        victims = len({v for r in a0 for v in r["ground_truth"].get("victim", [])}) or 1
        want = attack_cmds.requested(kind, attacker["intensity"],
                                     min(attacker["capacity_mbps"].values()), 1)["pps"]
        out["attack_ratio"] = st.mean(d / s for d, s in zip(delivered, seconds)) / (want * victims)
    return out


def classes_key(manifest):
    return json.dumps(manifest["scenario"].get("classes"), sort_keys=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--json", type=Path, help="grava o detalhe (problemas, completos, incompletos)")
    parser.add_argument("--show", type=int, default=25, help="quantos problemas listar")
    args = parser.parse_args(argv)

    runs = defaultdict(lambda: defaultdict(list))   # id -> variante -> [(pasta, manifest, linhas)]
    problems = []                                   # (pasta, motivo)
    machines, commits, over_budget = Counter(), Counter(), []
    folders = sorted(m.parent for root in args.roots for m in root.glob("**/pronto/manifest.json"))
    for folder in folders:
        try:
            manifest, rows, found = load_run(folder)
        except (OSError, ValueError, KeyError) as error:
            problems.append((str(folder), f"run ilegível: {error!r}"))
            continue
        problems.extend((str(folder), why) for why in found)
        machines[manifest.get("machine")] += 1
        commits[(manifest.get("commit") or "?")[:8]] += 1
        if rows:
            over_budget.append(rate([bool(r["resources"].get("processing_over_budget")) for r in rows]))
            runs[manifest["scenario"]["id"]][manifest["variant"]].append((folder, manifest, rows))

    complete, incomplete, mixed, groups = [], [], 0, defaultdict(list)
    for sid, per in runs.items():
        if not all(per.get(v) for v in VARIANTS):
            incomplete.append(sid)
            continue
        if any(len({classes_key(m) for _, m, _ in per[v]}) > 1 for v in VARIANTS) or \
                len({classes_key(per[v][0][1]) for v in ("A0", "AD")}) > 1:
            mixed += 1
            problems.append((sid, "cópias do mesmo cenário com calibrações de SLA diferentes (A0 x AD)"))
        lengths = {v: len(per[v][0][2]) for v in VARIANTS}
        if len(set(lengths.values())) > 1:
            problems.append((sid, f"nº de passos difere entre variantes: {lengths}"))
        complete.append(sid)
        scenario = per["A0"][0][1]["scenario"]
        try:
            m = metrics(scenario, per["00"][0][2], per["A0"][0][2])
        except (KeyError, IndexError, TypeError, ZeroDivisionError, ValueError) as error:
            problems.append((sid, f"métricas não calculáveis: {error!r}"))
            continue
        strata = scenario.get("strata", {})
        keys = ["all", *(f"{k}={strata[k]}" for k in ("family", "band", "size", "attack_type", "iota")
                         if k in strata)]
        if strata.get("attack_type") in VOLUMETRIC:   # a razão entregue/pedido por tipo × ι (o que importa de fato)
            keys.append(f"{strata['attack_type']}@iota={strata.get('iota')}")
        for key in keys:
            groups[key].append(m)

    print(f"pastas `pronto` lidas: {len(folders)} | cenários: {len(runs)} | completos (00+A0+AD): "
          f"{len(complete)} | incompletos: {len(incomplete)}")
    print("por máquina:", dict(machines))
    print("commits que geraram os dados:", dict(commits))
    print(f"fração de passos acima do orçamento de processamento (média): "
          f"{st.mean(over_budget) if over_budget else float('nan'):.3f}")
    print(f"cenários com calibrações de SLA divergentes: {mixed}")
    reasons = Counter(why for _, why in problems)
    print(f"\nPROBLEMAS: {len(problems)} em {len({p for p, _ in problems})} itens")
    for why, n in reasons.most_common():
        print(f"  {n:5d} × {why[:110]}")
    for path, why in problems[:args.show]:
        print("   -", path[-70:], "|", why[:90])

    print(f"\n{'estrato':20} {'n':>4} {'A0':>6} {'Δdur':>6} {'00':>6} {'00crít':>7} {'carga':>6} {'viés':>6} {'atq':>6} {'pps':>7}")
    for key in sorted(groups, key=lambda k: (k != "all", k)):
        ms = groups[key]
        crit = [x["floor"]["critico"] for x in ms if "critico" in x["floor"]]
        ratios = [x["attack_ratio"] for x in ms if x["attack_ratio"] is not None]
        pps = [x["attack_pps"] for x in ms if x["attack_pps"] is not None]
        print(f"{key:20} {len(ms):>4} {st.mean(x['a0_rate'] for x in ms):>6.2f} "
              f"{st.mean(x['a0_delta'] for x in ms):>6.2f} {st.mean(x['floor']['all'] for x in ms):>6.2f} "
              f"{(st.mean(crit) if crit else float('nan')):>7.2f} "
              f"{st.median(x['load_error'] for x in ms):>6.2f} {st.median(x['load_bias'] for x in ms):>+6.2f} "
              f"{(st.median(ratios) if ratios else float('nan')):>6.2f} "
              f"{(st.median(pps) if pps else float('nan')):>7.0f}")
    print("\ncolunas: A0=taxa de violação do A0; Δdur=durante−antes; 00=piso geral; 00crít=piso crítico;"
          "\ncarga=erro mediano da utilização prevista; viés=erro com sinal (+ = mediu mais que o previsto);"
          "\natq=razão mediana entregue/pedida (ICMP/UDP/SYN; linhas TIPO@iota= abrem por intensidade);"
          "\npps=pacotes/s do atacante durante o ataque, de QUALQUER tipo (nan/0: o ataque não saiu).")
    print("critérios: 0,05<A0<0,95 | Δdur≥0,15 | 00<0,10 (crít<0,20) | carga≤0,20 | atq perto de 1")
    if args.json:
        args.json.write_text(json.dumps(dict(problemas=problems, completos=sorted(complete),
                                             incompletos=sorted(incomplete)), indent=1), encoding="utf8")
        print("detalhe em", args.json)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
