"""Validação dos dados coletados da v3: completude, duplicatas, qualidade de cada run e split.

Confere, sobre as pastas runs_v3 de todas as máquinas:
  1. COMPLETUDE por conjunto do split: cenários com 00 + A0 + AD r0..r(N−1); os incompletos.
  2. DUPLICATAS: o mesmo cenário em mais de uma máquina (não deveria acontecer).
  3. QUALIDADE por janela: quantas janelas por run; janelas sem resposta da sonda; janelas com o ritmo
     estourado; janelas com a CPU disputada (carga > núcleos); janelas sem nenhum pacote capturado;
     quanto tempo a ação teve antes da janela (AD).
  4. Runs que fogem do esperado, para olhar um a um.

Uso (na BOOK, depois de copiar as pastas das outras máquinas):
    PYTHONPATH="$PWD" .venv/bin/python scripts/validar_coleta.py runs_v3 ~/espelho_v3/mint35/runs_v3 \\
        ~/espelho_v3/pc4/runs_v3 --split configs/split_v3.json --reps 3
"""
import argparse
import collections
import json
import re
import statistics
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")


def _n_sonda(stats):
    """Nº de amostras da sonda numa estatística de grupo (procura 'n' em qualquer nível)."""
    if isinstance(stats, dict):
        if isinstance(stats.get("n"), (int, float)):
            return stats["n"]
        return sum(_n_sonda(v) for v in stats.values() if isinstance(v, dict))
    return 0


def ler_run(pronto):
    from coord_seg_sla.learning.reward import load_run
    _, rows = load_run(pronto)
    jan = []
    for r in rows:
        res = r.get("resources") or {}
        proc = res.get("processamento") or {}
        perc = (r.get("observation") or {}).get("sla_percentiles") or {}
        jan.append(dict(
            sem_sonda=bool(perc) and all(_n_sonda(v) == 0 for v in perc.values()),
            atraso=res.get("cadence_late_s"),
            carga=(res["load1"] / res["cpus"]) if res.get("load1") is not None and res.get("cpus") else None,
            pacotes=proc.get("pacotes"),
            antecedencia=res.get("action_lead_s"),
        ))
    return jan


def validar(roots, split=None, reps=3):
    runs = collections.defaultdict(dict)          # sid -> {(variante, rep): [(raiz, pronto)]}
    for raiz in map(Path, roots):
        for pronto in raiz.glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if m:
                runs[m["sid"]].setdefault((m["variant"], int(m["rep"])), []).append((str(raiz), pronto))
    conj = {}
    if split:
        dados = json.loads(Path(split).read_text())
        for nome in ("train", "val", "test"):
            for s in dados.get(nome, []):
                conj[s] = nome
    esperado = [("00", 0), ("A0", 0)] + [("AD", r) for r in range(reps)]
    L = []
    # 1. completude
    por_conj = collections.defaultdict(lambda: [0, 0])
    incompletos = []
    for sid, rs in runs.items():
        c = conj.get(sid, "fora do split")
        completo = all(k in rs for k in esperado)
        por_conj[c][0 if completo else 1] += 1
        if not completo:
            incompletos.append((sid, c, sorted(f"{v}r{r}" for v, r in rs)))
    L.append("1. COMPLETUDE (cenários: completos / incompletos)")
    for c in ("train", "val", "test", "fora do split"):
        if c in por_conj:
            alvo = f" de {sum(1 for x in conj.values() if x == c)}" if c in ("train", "val", "test") else ""
            L.append(f"   {c:<14} {por_conj[c][0]:>4} completos{alvo} | {por_conj[c][1]:>3} incompletos")
    for sid, c, tem in incompletos[:10]:
        L.append(f"     incompleto: {sid} ({c}) tem {', '.join(tem)}")
    # 2. duplicatas
    dup = [(sid, k, [r for r, _ in v]) for sid, rs in runs.items() for k, v in rs.items() if len(v) > 1]
    L.append(f"2. DUPLICATAS: {len(dup)} runs em mais de uma máquina")
    for sid, k, rs in dup[:5]:
        L.append(f"     {sid} {k[0]}r{k[1]} em {rs}")
    # 3. qualidade
    jan_por_run, q = collections.Counter(), collections.Counter()
    antecedencias, estranhos = [], []
    total_jan = 0
    for sid, rs in runs.items():
        for (v, r), lst in rs.items():
            for raiz, pronto in lst:
                try:
                    jan = ler_run(pronto)
                except (OSError, ValueError, KeyError) as e:
                    estranhos.append(f"{pronto}: ilegível ({e})")
                    continue
                jan_por_run[len(jan)] += 1
                total_jan += len(jan)
                q["sem_sonda"] += sum(j["sem_sonda"] for j in jan)
                q["ritmo"] += sum((j["atraso"] or 0) > 0.05 for j in jan)
                q["cpu"] += sum((j["carga"] or 0) > 1 for j in jan)
                q["sem_pacote"] += sum(j["pacotes"] == 0 for j in jan)
                if v == "AD":
                    antecedencias += [j["antecedencia"] for j in jan if j["antecedencia"] is not None]
                ruins = sum(j["sem_sonda"] for j in jan)
                if ruins >= 2:
                    estranhos.append(f"{pronto.parent.name} ({Path(raiz).parent.name}): {ruins} janelas sem resposta da sonda")
    L.append(f"3. QUALIDADE ({sum(jan_por_run.values())} runs, {total_jan} janelas)")
    L.append(f"   janelas por run: {dict(sorted(jan_por_run.items()))}")
    pct = lambda k: f"{q[k]} ({q[k] / max(total_jan, 1):.1%})"
    L.append(f"   sem resposta da sonda: {pct('sem_sonda')} | ritmo estourado: {pct('ritmo')} | "
             f"CPU disputada: {pct('cpu')} | sem pacote capturado: {pct('sem_pacote')}")
    if antecedencias:
        L.append(f"   tempo da ação antes da janela (AD): mediana {statistics.median(antecedencias):.1f} s, "
                 f"mínimo {min(antecedencias):.1f} s")
    L.append(f"4. RUNS PARA OLHAR: {len(estranhos)}")
    for e in estranhos[:10]:
        L.append(f"     {e}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--split", default=None)
    ap.add_argument("--reps", type=int, default=3)
    args = ap.parse_args(argv)
    print(validar(args.roots, args.split, args.reps))


if __name__ == "__main__":
    main()
