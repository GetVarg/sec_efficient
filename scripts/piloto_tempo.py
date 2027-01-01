"""Piloto de tempo v4 (PLANO §12, etapa 2): o tempo novo mede bem e dá tempo à defesa?

Braços (configs de tempo):
  c2  fases em janelas inteiras (≥ 1 janela antes do ataque, ataque de 3 a 6, ≥ 2 depois), medição de 2,5 s
  c3  como a c2, mas a janela mede 5 s e a folga é 2,5 s (passo de 7,5 s igual; medição ~2 s depois da ação)
Os dois com o port hopping que remapeia. Por cenário e braço (rep 0, mesma semente): 00, A0, um GÊMEO do A0
(o A0 de novo, em outra pasta) e o oráculo `forte_ph`; ordem dos runs e dos braços sorteada por cenário.

Critérios (fixados antes de rodar, PLANO §12):
  (a) ruído POR JANELA dos gêmeos ≤ o da v3 (0,157 = média das 6 janelas, efeito_por_janela)
  (b) o oráculo age em ≥ 90% dos cenários
  (c) custo mediano do ataque, Σ00 − ΣA0, ≥ 2 × a mediana de |ruído do episódio| dos gêmeos
  (d) efeito do forte_ph (÷ dp do ruído do episódio) ≥ o da etapa 1 (passe com --ref-efeito)
  (e) ritmo: ≤ 5% das janelas com atraso > 50 ms (a folga de 2,5 s da c3 precisa dar conta)
Entre os braços que passarem, fica o de menor ruído por janela.

Uso:
    PYTHONPATH="$PWD" .venv/bin/python scripts/melhor_caso.py escolher runs_v3 ~/espelho_v3/*/runs_v3 \\
        --total 21 --saida configs/piloto_tempo_ids.json
    sudo tmux new -d -s pt "bash scripts/piloto_tempo.sh"          # em cada máquina
    PYTHONPATH="$PWD" .venv/bin/python scripts/piloto_tempo.py analisar runs_pt ~/espelho_v3/*/runs_pt
"""
import argparse
import collections
import hashlib
import json
import math
import random
import re
import statistics
from pathlib import Path

BRACOS = {"c2": "configs/step_timing_v4_c2.yaml", "c3": "configs/step_timing_v4_c3.yaml"}
IDS = Path("configs/piloto_tempo_ids.json")
RUIDO_JANELA_V3 = 0.157
MIN_ALCANCE, MIN_SINAL, MAX_RITMO = 0.90, 2.0, 0.05


def _ordem(sid, sal):
    return int(hashlib.sha256(f"{sid}|{sal}".encode()).hexdigest(), 16)


def cmd_rodar(args):
    import yaml
    from coord_seg_sla.experiments.collector import clean_reference, collect
    from coord_seg_sla.experiments.oraculo import OraculoReativo
    from coord_seg_sla.experiments.scenarios import bank
    from coord_seg_sla.net.instance import Instance
    from scripts.schedule import _matar_orfaos
    ids = set(json.loads(Path(args.ids).read_text())[args.maquina])
    timings = {b: yaml.safe_load(Path(f).read_text()) for b, f in BRACOS.items()}
    instance, out = Instance(0), Path(args.output)
    print(f"{len(ids)} cenários a rodar ({args.maquina}); braços {list(BRACOS)}", flush=True)
    for scenario in bank(Path(args.scenarios)):
        if scenario["id"] not in ids:
            continue
        bracos = list(BRACOS)
        random.Random(_ordem(scenario["id"], "bracos")).shuffle(bracos)
        for braco in bracos:
            _matar_orfaos()
            raiz, gemeos, timing = out / braco, out / f"{braco}_gemeos", timings[braco]
            clean, calibrated = clean_reference(raiz, instance, scenario, timing, args.cfg, 0)
            print(clean, flush=True)
            fila = ["A0", "A0g", "forte_ph"]
            random.Random(_ordem(scenario["id"], braco)).shuffle(fila)
            for r in fila:
                if r == "A0":
                    print(collect(raiz, instance, calibrated, timing, args.cfg, "nothing", 0, attack=True), flush=True)
                elif r == "A0g":
                    print(collect(gemeos, instance, calibrated, timing, args.cfg, "nothing", 0, attack=True), flush=True)
                else:
                    print(collect(raiz, instance, calibrated, timing, args.cfg, "forte_ph", 0, attack=True,
                                  agent=OraculoReativo("port_hopping")), flush=True)


RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r0$")


def _ler(pronto):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    meta, rows = load_run(pronto)
    t = episode_rewards(meta["scenario"], rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))
    res = [r.get("resources") or {} for r in rows]
    return dict(termos=t["sla"], soma=sum(t["sla"]), agiu=any(r["action"]["action_type"] != "NOTHING" for r in rows[1:]),
                fases=[x.get("phase") for x in res[1:]],
                atrasos=[x.get("cadence_late_s") for x in res if x.get("cadence_late_s") is not None])


def carregar(roots):
    """{braço: {sid: {'00'|'A0'|'A0g'|'forte_ph': run}}} — a pasta <braço>_gemeos guarda o A0g."""
    out = collections.defaultdict(lambda: collections.defaultdict(dict))
    for raiz in map(Path, roots):
        for pasta in raiz.iterdir() if raiz.is_dir() else []:
            braco, gemeo = pasta.name.removesuffix("_gemeos"), pasta.name.endswith("_gemeos")
            if braco not in BRACOS:
                continue
            for pronto in pasta.glob("w*/*/pronto"):
                m = RUN.match(pronto.parent.name)
                if not m or not (pronto / "steps.csv").exists():
                    continue
                nome = "A0g" if gemeo else (m["variant"] if m["variant"] != "AD" else m["name"])
                out[braco][m["sid"]][nome] = _ler(pronto)
    return out


def _ic(v):
    if len(v) < 2:
        return float("nan"), float("nan")
    m, e = statistics.mean(v), 1.96 * statistics.stdev(v) / math.sqrt(len(v))
    return m - e, m + e


def analisar(dados, ref_efeito=None):
    L, escolha = [], []
    for braco in BRACOS:
        cen = dados.get(braco, {})
        L.append(f"\n===== braço {braco} ({BRACOS[braco]}): {len(cen)} cenários")
        pares = [c for c in cen.values() if "A0" in c and "A0g" in c]
        por_janela = [x - y for c in pares for x, y in zip(c["A0g"]["termos"], c["A0"]["termos"])]
        ep = [c["A0g"]["soma"] - c["A0"]["soma"] for c in pares]
        custo = [c["00"]["soma"] - c["A0"]["soma"] for c in cen.values() if "00" in c and "A0" in c]
        ph = [c for c in cen.values() if "forte_ph" in c and "A0" in c]
        efeito = [c["forte_ph"]["soma"] - c["A0"]["soma"] for c in ph]
        alcance = sum(c["forte_ph"]["agiu"] for c in ph) / len(ph) if ph else float("nan")
        atrasos = [a for c in cen.values() for r in c.values() for a in r["atrasos"]]
        ritmo = sum(a > 0.05 for a in atrasos) / len(atrasos) if atrasos else float("nan")
        n_durante = collections.Counter(c["A0"]["fases"].count("durante") for c in cen.values() if "A0" in c)
        r_j = statistics.pstdev(por_janela) if len(por_janela) > 1 else float("nan")
        r_ep = statistics.pstdev(ep) if len(ep) > 1 else float("nan")
        med_ep = statistics.median(abs(x) for x in ep) if ep else float("nan")
        med_custo = statistics.median(custo) if custo else float("nan")
        m_ef, (lo, hi) = (statistics.mean(efeito), _ic(efeito)) if efeito else (float("nan"), (float("nan"),) * 2)
        ef_ruido = m_ef / r_ep if r_ep else float("nan")
        L.append(f"   janelas de ataque por cenário: {dict(sorted(n_durante.items()))}")
        L.append(f"   ruído por janela (gêmeos, {len(por_janela)} janelas de {len(pares)} pares): dp {r_j:.3f} "
                 f"(v3: {RUIDO_JANELA_V3})")
        L.append(f"   ruído do episódio: dp {r_ep:.3f}, mediana |.| {med_ep:.3f}")
        razao = med_custo / med_ep if med_ep else float("inf")
        L.append(f"   custo do ataque: mediana {med_custo:.3f} = {razao:.1f}× a mediana |ruído|")
        L.append(f"   forte_ph − A0: {m_ef:+.3f} [{lo:+.3f}, {hi:+.3f}] = {ef_ruido:+.2f}× o ruído; "
                 f"vence {sum(x > 0 for x in efeito)}/{len(efeito)}; agiu em {alcance:.0%}")
        L.append(f"   ritmo: {ritmo:.1%} das janelas atrasadas")
        crit = [("(a) ruído por janela ≤ v3", r_j <= RUIDO_JANELA_V3),
                ("(b) oráculo age em ≥ 90%", alcance >= MIN_ALCANCE),
                ("(c) custo ≥ 2× mediana |ruído|", med_custo >= MIN_SINAL * med_ep),
                ("(e) ritmo ≤ 5%", ritmo <= MAX_RITMO)]
        if ref_efeito is not None:
            crit.append((f"(d) efeito ÷ ruído ≥ etapa 1 ({ref_efeito:+.2f})", ef_ruido >= ref_efeito))
        for nome, ok in crit:
            L.append(f"   {'OK    ' if ok else 'FALHOU'} {nome}")
        if ref_efeito is None:
            L.append("   (d) compare o efeito ÷ ruído acima com o da etapa 1 (ou rode com --ref-efeito)")
        if all(ok for _, ok in crit):
            escolha.append((r_j, braco))
    L.append("")
    L.append(f"VEREDITO: {'fica o braço ' + min(escolha)[1] + ' (menor ruído por janela entre os que passaram)' if escolha else 'nenhum braço passou — não recoletar com o tempo novo'}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rodar")
    r.add_argument("--maquina", required=True)
    r.add_argument("--cfg", default="/usr/local/etc/snort/snort.lua")
    r.add_argument("--scenarios", default="configs/scenarios_v2.yaml")
    r.add_argument("--ids", default=str(IDS))
    r.add_argument("--output", default="runs_pt")
    a = sub.add_parser("analisar")
    a.add_argument("roots", nargs="+")
    a.add_argument("--ref-efeito", type=float, default=None, help="efeito do forte_ph ÷ ruído na etapa 1")
    args = ap.parse_args(argv)
    if args.cmd == "rodar":
        cmd_rodar(args)
    else:
        print(analisar(carregar(args.roots), args.ref_efeito))


if __name__ == "__main__":
    main()
