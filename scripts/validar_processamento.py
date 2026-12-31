"""Valida o processamento rápido: dá EXATAMENTE os mesmos números que o caminho do scapy?

Lê as janelas guardadas em pcaps_validacao/ (crie o arquivo `guardar_pcaps_validacao` na raiz do repo
com o nº de janelas a guardar; a coleta copia as capturas sem mudar nada da medição) e, para cada uma,
roda os dois caminhos: `read_kpis` + `count_from` (scapy, atual) e `read_kpis_rapido`. Compara latência,
jitter e vazão de cada cliente e a contagem do ataque, valor por valor, e mostra o tempo de cada um.

Uso (na raiz do repo):
    PYTHONPATH="$PWD" .venv/bin/python scripts/validar_processamento.py pcaps_validacao
"""
import argparse
import contextlib
import io
import json
import time
from pathlib import Path


def comparar(base):
    from coord_seg_sla.net.smart_network.kpis import count_from, read_kpis
    from coord_seg_sla.net.smart_network.pcap_rapido import read_kpis_rapido
    meta = json.loads(Path(f"{base}.json").read_text())
    endpoints = {k: tuple(v) for k, v in meta["endpoints"].items()}
    edge, cli = f"{base}.edge.pcapng", f"{base}.clients.pcapng"
    with contextlib.redirect_stdout(io.StringIO()):       # a calculadora do SMART imprime cada métrica
        t0 = time.monotonic()
        antigo = read_kpis(edge, cli, endpoints, meta["duration"])
        cont_antigo = count_from(edge, meta["atacantes"])
        t1 = time.monotonic()
        novo, cont_novo = read_kpis_rapido(edge, cli, endpoints, meta["duration"], meta["atacantes"])
        t2 = time.monotonic()
    difs = [f"{h}.{k}: {antigo[h][k]!r} × {novo[h][k]!r}" for h in antigo for k in antigo[h]
            if antigo[h][k] != novo.get(h, {}).get(k)]
    if cont_antigo != cont_novo:
        difs.append(f"contagem do ataque: {cont_antigo} × {cont_novo}")
    return difs, t1 - t0, t2 - t1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("pasta", type=Path)
    args = p.parse_args(argv)
    bases = sorted(str(j)[:-5] for j in args.pasta.glob("*.json"))
    if not bases:
        print("nenhuma janela guardada ainda")
        return 1
    iguais, ta, tn = 0, [], []
    for base in bases:
        difs, a, n = comparar(base)
        ta.append(a)
        tn.append(n)
        iguais += not difs
        print(f"{Path(base).name}: {'IGUAL' if not difs else 'DIFERENTE: ' + '; '.join(difs[:3])} "
              f"| atual {a:.1f}s → rápido {n:.1f}s")
    print(f"\n{iguais}/{len(bases)} janelas iguais | tempo total atual {sum(ta):.0f}s → rápido {sum(tn):.0f}s"
          f" ({sum(ta) / max(sum(tn), 1e-9):.0f}× mais rápido)")
    print("VEREDITO:", "pode usar (resultado idêntico)" if iguais == len(bases) else "NÃO usar: há diferenças")
    return 0 if iguais == len(bases) else 2


if __name__ == "__main__":
    raise SystemExit(main())
