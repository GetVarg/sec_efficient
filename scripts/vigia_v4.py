"""Vigia da regra de paralelismo da coleta v4 (PLANO §14), rodando em cada máquina junto com a coleta.

A cada 20 min, nas primeiras 3 h, mede os gêmeos e o ritmo DESTA máquina (monitor_coleta.medir sobre
runs_v4) e aplica a regra fixada antes: mediana de |ruído A0| > 1,15 × 0,306 ou ritmo > 5% → escreve 1 em
coleta_v4.slots (o escalonador relê e deixa de lançar até sobrar 1 simulação) e termina. Se as 3 h passam sem
estourar, registra que mantém e termina. Tudo em vigia_v4.log.
"""
import argparse
import socket
import time
from datetime import datetime
from pathlib import Path

from scripts.monitor_coleta import medir, regra_v4


def checar(raiz, reps):
    m = medir(Path(raiz), Path(f"{raiz}_gemeos"), reps)
    linha = regra_v4({socket.gethostname(): m})[1]
    return linha, "VOLTAR" in linha, bool(m.get("gemeos"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raiz", default="runs_v4")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--arquivo", default="coleta_v4.slots")
    ap.add_argument("--intervalo-min", type=float, default=20)
    ap.add_argument("--duracao-h", type=float, default=3)
    args = ap.parse_args(argv)
    fim = time.time() + 3600 * args.duracao_h
    log = lambda msg: print(f"{datetime.now():%Y-%m-%d %H:%M} {msg}", flush=True)
    log(f"vigia iniciado: confere a cada {args.intervalo_min:.0f} min por {args.duracao_h:.0f} h")
    while time.time() < fim:
        time.sleep(60 * args.intervalo_min)
        try:
            linha, estourou, tem = checar(args.raiz, args.reps)
        except Exception as erro:          # medir não pode derrubar o vigia (ex.: run sendo escrito)
            log(f"não consegui medir agora ({erro}); tento de novo")
            continue
        log(linha.strip())
        if estourou:
            Path(args.arquivo).write_text("1\n")
            log(f"REGRA ESTOUROU: {args.arquivo} = 1 (o escalonador para de lançar até sobrar 1 simulação)")
            return
    log("3 h sem estourar a regra: mantém o nº de simulações")


if __name__ == "__main__":
    main()
