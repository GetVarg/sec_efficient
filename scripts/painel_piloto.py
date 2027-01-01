"""Painel único do piloto 'captura' × 'rapido': andamento, ruído por fase, sinal cenário a cenário e ritmo.

Tudo numa tela, a partir da pasta runs_piloto local e das cópias das outras máquinas:

  1. ANDAMENTO: cenários com os 4 runs (00 e A0 nos gêmeos A e B) em cada config, por máquina.
  2. CENÁRIO A CENÁRIO: sinal do ataque e |ruído do A0| (diferença entre os gêmeos) nas duas configs.
  3. RESUMO: mediana de |ruído A0| e de |ruído 00|, em quantos pares a 'captura' ficou mais ruidosa
     (teste do sinal: a chance de dar isso por acaso), ruído por FASE (antes / durante / depois) e
     o sinal do ataque.
  4. RITMO da 'captura': % de janelas no prazo de 5 s.

Uso (o `ver_piloto3` do ~/.bashrc da BOOK copia as pastas e chama isto):
    PYTHONPATH="$PWD" .venv/bin/python scripts/painel_piloto.py runs_piloto ~/piloto_espelho/mint35 ~/piloto_espelho/pc4
"""
import argparse
import csv
import json
import math
import statistics
from pathlib import Path

from scripts.piloto_gemeos import coletar, medir

CONFIGS = ("rapido", "captura")


def p_sinal(k, n):
    """P(≥ k de n por acaso, moeda honesta) — unilateral."""
    return sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n if n else float("nan")


def _med(v):
    return statistics.median(v) if v else float("nan")


def por_fase(medidas):
    out = {}
    for m in medidas:
        for fase, d in m["fases_a0"]:
            out.setdefault(fase, []).append(d)
    return {f: _med(v) for f, v in out.items()}


def ritmo(pastas):
    atrasos = []
    for pasta in pastas:
        try:
            with (Path(pasta) / "steps.csv").open(encoding="utf8", newline="") as f:
                for r in csv.DictReader(f):
                    v = json.loads(r["resources"]).get("cadence_late_s")
                    if v is not None:
                        atrasos.append(float(v))
        except (OSError, ValueError, KeyError):
            continue
    return atrasos


def painel(roots, listas=()):
    dados = coletar(roots)
    med = {c: {m["sid"]: m for m in medir(dados.get(c, {}))} for c in CONFIGS}
    L = []
    # 1. andamento por máquina (pelas listas de ids, se dadas)
    if listas:
        L.append("ANDAMENTO (cenários com os 4 runs prontos)")
        for lista in listas:
            ids = json.loads(Path(lista).read_text()).get("test_ids", [])
            feitos = {c: sum(s in med[c] for s in ids) for c in CONFIGS}
            L.append(f"  {Path(lista).stem:<16} {len(ids)} cenários | " +
                     " | ".join(f"{c}: {feitos[c]}/{len(ids)}" for c in CONFIGS))
        L.append("")
    comuns = sorted(set(med["rapido"]) & set(med["captura"]))
    # 2. cenário a cenário
    L.append(f"CENÁRIO A CENÁRIO ({len(comuns)} com as duas configs)      sinal do ataque      |ruído A0| (gêmeos)")
    L.append(f"  {'cenário':<18} {'tipo':<7}{'rapido':>9}{'captura':>9}      {'rapido':>8}{'captura':>9}   mais ruidosa")
    mais = 0
    for sid in comuns:
        r, c = med["rapido"][sid], med["captura"][sid]
        pior = abs(c["ruido_a0"]) > abs(r["ruido_a0"])
        mais += pior
        L.append(f"  {sid:<18} {str(r['tipo']):<7}{r['sinal']:>9.3f}{c['sinal']:>9.3f}      "
                 f"{abs(r['ruido_a0']):>8.3f}{abs(c['ruido_a0']):>9.3f}   {'captura' if pior else 'rapido'}")
    if not comuns:
        L.append("  (nenhum cenário completo nas duas ainda)")
        return "\n".join(L)
    # 3. resumo
    R = {c: [med[c][s] for s in comuns] for c in CONFIGS}
    L.append("")
    L.append(f"RESUMO (mesmos {len(comuns)} cenários)                 rapido   captura")
    L.append(f"  mediana |ruído A0| do episódio             {_med([abs(m['ruido_a0']) for m in R['rapido']]):7.3f} "
             f"{_med([abs(m['ruido_a0']) for m in R['captura']]):8.3f}")
    L.append(f"  mediana |ruído 00| do episódio             {_med([abs(m['ruido_00']) for m in R['rapido']]):7.3f} "
             f"{_med([abs(m['ruido_00']) for m in R['captura']]):8.3f}")
    fr, fc = por_fase(R["rapido"]), por_fase(R["captura"])
    for fase in ("antes", "durante", "depois"):
        if fase in fr or fase in fc:
            L.append(f"  |Δ| por janela do A0, {fase:<8}             {fr.get(fase, float('nan')):7.3f} "
                     f"{fc.get(fase, float('nan')):8.3f}")
    L.append(f"  sinal do ataque (mediana)                  {_med([m['sinal'] for m in R['rapido']]):7.3f} "
             f"{_med([m['sinal'] for m in R['captura']]):8.3f}")
    acima = sum(med["captura"][s]["sinal"] >= med["rapido"][s]["sinal"] for s in comuns)
    p = p_sinal(mais, len(comuns))
    L.append(f"  'captura' mais ruidosa em {mais} de {len(comuns)} pares (chance de ser acaso: {p:.0%}); "
             f"sinal maior ou igual em {acima} de {len(comuns)}")
    # 4. ritmo
    pastas = [d for s, por in dados.get("captura", {}).items() for d in por.values()]
    at = ritmo(pastas)
    if at:
        L.append(f"  ritmo da 'captura': {sum(a <= 0.05 for a in at) / len(at):.0%} das {len(at)} janelas no prazo de 5 s")
    # leitura
    L.append("")
    if len(comuns) < 12:
        L.append("LEITURA: ainda poucos cenários — só acompanhe")
    elif p < 0.05:
        L.append("LEITURA: a 'captura' deixa os gêmeos mais diferentes na maioria dos pares — não usar como está")
    elif mais <= len(comuns) / 2:
        L.append("LEITURA: a 'captura' não aumenta o ruído (empata ou melhora) — pode usar")
    else:
        L.append("LEITURA: tendência de mais ruído na 'captura', mas pode ser acaso — decidir junto com as fases")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--listas", nargs="*", default=(), help="piloto_ids/ids*.json, para o andamento")
    args = ap.parse_args(argv)
    print(painel(args.roots, args.listas))


if __name__ == "__main__":
    main()
