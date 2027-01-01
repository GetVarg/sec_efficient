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

CONFIGS = ("rapido", "captura", "captura75")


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


def _resumo(L, med, base, nova):
    comuns = sorted(set(med[base]) & set(med[nova]))
    if not comuns:
        return None
    R = {c: [med[c][s] for s in comuns] for c in (base, nova)}
    L.append(f"RESUMO {nova} × {base} (mesmos {len(comuns)} cenários)      {base:>9} {nova:>9}")
    L.append(f"  mediana |ruído A0| do episódio             {_med([abs(m['ruido_a0']) for m in R[base]]):9.3f} "
             f"{_med([abs(m['ruido_a0']) for m in R[nova]]):9.3f}")
    L.append(f"  mediana |ruído 00| do episódio             {_med([abs(m['ruido_00']) for m in R[base]]):9.3f} "
             f"{_med([abs(m['ruido_00']) for m in R[nova]]):9.3f}")
    fb, fn = por_fase(R[base]), por_fase(R[nova])
    for fase in ("antes", "durante", "depois"):
        if fase in fb or fase in fn:
            L.append(f"  |Δ| por janela do A0, {fase:<8}             {fb.get(fase, float('nan')):9.3f} "
                     f"{fn.get(fase, float('nan')):9.3f}")
    L.append(f"  sinal do ataque (mediana)                  {_med([m['sinal'] for m in R[base]]):9.3f} "
             f"{_med([m['sinal'] for m in R[nova]]):9.3f}")
    mais = sum(abs(med[nova][s]["ruido_a0"]) > abs(med[base][s]["ruido_a0"]) for s in comuns)
    acima = sum(med[nova][s]["sinal"] >= med[base][s]["sinal"] for s in comuns)
    p = p_sinal(mais, len(comuns))
    L.append(f"  '{nova}' mais ruidosa em {mais} de {len(comuns)} pares (chance de ser acaso: {p:.0%}); "
             f"sinal maior ou igual em {acima} de {len(comuns)}")
    L.append("")
    return len(comuns), mais, p


def painel(roots, listas=(), configs=CONFIGS):
    dados = coletar(roots)
    configs = [c for c in configs if c in dados] or list(CONFIGS)
    med = {c: {m["sid"]: m for m in medir(dados.get(c, {}))} for c in configs}
    base = configs[0]
    L = []
    if listas:
        L.append("ANDAMENTO (cenários com os 4 runs prontos)")
        for lista in listas:
            ids = json.loads(Path(lista).read_text()).get("test_ids", [])
            L.append(f"  {Path(lista).stem:<16} {len(ids)} cenários | " +
                     " | ".join(f"{c}: {sum(s in med[c] for s in ids)}/{len(ids)}" for c in configs))
        L.append("")
    todos = sorted(set().union(*[set(med[c]) for c in configs]))
    L.append("CENÁRIO A CENÁRIO — sinal do ataque / |ruído A0| (diferença entre os gêmeos)")
    L.append(f"  {'cenário':<18} {'tipo':<7}" + "".join(f"{c:>20}" for c in configs))
    for sid in todos:
        tipo = next((med[c][sid]["tipo"] for c in configs if sid in med[c]), "")
        cel = [f"{med[c][sid]['sinal']:>9.3f} /{abs(med[c][sid]['ruido_a0']):>7.3f}  " if sid in med[c] else f"{'-':>20}"
               for c in configs]
        L.append(f"  {sid:<18} {str(tipo):<7}" + "".join(f"{x:>20}" for x in cel))
    L.append("")
    resultados = {}
    for nova in configs[1:]:
        r = _resumo(L, med, base, nova)
        if r:
            resultados[nova] = r
    for nova in configs[1:]:
        pastas = [d for s, por in dados.get(nova, {}).items() for d in por.values()]
        at = ritmo(pastas)
        if at:
            L.append(f"RITMO '{nova}': {sum(a <= 0.05 for a in at) / len(at):.0%} das {len(at)} janelas no prazo")
    L.append("")
    for nova, (n, mais, p) in resultados.items():
        if n < 12:
            leitura = "ainda poucos cenários — só acompanhe"
        elif p < 0.05:
            leitura = f"deixa os gêmeos mais diferentes que a '{base}' na maioria dos pares"
        elif mais <= n / 2:
            leitura = f"não aumenta o ruído em relação à '{base}' (empata ou melhora)"
        else:
            leitura = "tendência de mais ruído, mas pode ser acaso — olhar as fases"
        L.append(f"LEITURA '{nova}': {leitura}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--listas", nargs="*", default=(), help="piloto_ids/ids*.json, para o andamento")
    ap.add_argument("--configs", nargs="*", default=list(CONFIGS), help="a primeira é a referência")
    args = ap.parse_args(argv)
    print(painel(args.roots, args.listas, args.configs))


if __name__ == "__main__":
    main()
