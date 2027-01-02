"""Devolve à fila os cenários GRANDES que uma máquina rodou num horário (PLANO §18.2).

A escolha é por CONDIÇÃO (máquina + porte + horário em que rodou), nunca pelo resultado do run: refazer só os
que "parecem ruins" enviesaria os dados (PLANO §10.6). Caso de uso: os cenários grandes que a BOOK rodou de dia,
em uso, voltam para a fila e são refeitos à noite, com a BOOK parada.

O que faz (na máquina que rodou, como pedro):
  1. acha, em runs_v4/, os cenários do porte pedido com algum run terminado dentro do horário;
  2. move TODAS as pastas desses cenários (runs_v4 e runs_v4_gemeos) para <raiz>_devolvidos_<rotulo>/ — nada é
     apagado; os gêmeos de dia continuam disponíveis para a comparação dia × noite;
  3. na fila (mint35), põe esses cenários de volta como pendentes.
Sem --aplicar, só mostra o que faria.

  python -m scripts.devolver_por_horario --de "2027-01-02 07:00" --ate "2027-01-02 23:00"            # ver
  python -m scripts.devolver_por_horario --de "2027-01-02 07:00" --ate "2027-01-02 23:00" --aplicar  # fazer
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")
FILA = "pedro@192.168.0.35"
REPO_FILA = "coord-seg-sla-v2"


def _hora(texto):
    return datetime.datetime.strptime(texto, "%Y-%m-%d %H:%M").timestamp()


def escolher(raiz, inicio, fim, porte):
    """{sid: {"pastas": [...], "quando": (min, max)}} dos cenários do porte com algum run pronto no horário."""
    raiz = Path(raiz)
    por_sid = {}
    for pronto in raiz.glob("w*/*/pronto"):
        m = RUN.match(pronto.parent.name)
        if not m:
            continue
        por_sid.setdefault(m["sid"], []).append(pronto)
    out = {}
    for sid, prontos in por_sid.items():
        tempos = [p.stat().st_mtime for p in prontos]
        if not any(inicio <= t < fim for t in tempos):
            continue
        try:
            cen = json.loads((prontos[0] / "manifest.json").read_text())["scenario"]
        except (OSError, ValueError, KeyError):
            continue
        if (cen.get("strata") or {}).get("size") != porte:
            continue
        pastas = [d for r in (raiz, raiz.parent / f"{raiz.name}_gemeos") for d in r.glob(f"w*/{sid}-*")
                  if not d.name.startswith(".pending")]
        out[sid] = dict(pastas=pastas, quando=(min(tempos), max(tempos)))
    return out


def indices(sids, cenarios):
    from coord_seg_sla.experiments.scenarios import bank
    alvo, out = set(sids), {}
    for i, s in enumerate(bank(Path(cenarios))):
        if s["id"] in alvo:
            out[s["id"]] = i
    return out


DEVOLVER = r'''
import json, sys
from pathlib import Path
from scripts.queue_v2 import locked
alvo = set(json.loads(sys.argv[1]))
with locked(Path("queue_v4/queue.json")) as s:
    feitos, ocupados = [], []
    for k, j in s["jobs"].items():
        if int(k) not in alvo:
            continue
        if j["state"] == "claimed":
            ocupados.append(int(k))
            continue
        j.update(state="pending", by=None, tries=0)
        feitos.append(int(k))
print(json.dumps(dict(devolvidos=sorted(feitos), em_andamento=sorted(ocupados))))
'''


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raiz", default="runs_v4")
    p.add_argument("--de", required=True, help="'AAAA-MM-DD HH:MM' (horário desta máquina)")
    p.add_argument("--ate", required=True)
    p.add_argument("--porte", default="large")
    p.add_argument("--rotulo", default="dia")
    p.add_argument("--scenarios", default="configs/scenarios_v2.yaml")
    p.add_argument("--aplicar", action="store_true")
    args = p.parse_args(argv)

    esc = escolher(args.raiz, _hora(args.de), _hora(args.ate), args.porte)
    if not esc:
        print("nenhum cenário nesse horário e porte")
        return
    idx = indices(esc, args.scenarios)
    print(f"{len(esc)} cenários {args.porte} com runs entre {args.de} e {args.ate}:")
    for sid, info in sorted(esc.items(), key=lambda kv: kv[1]["quando"][0]):
        a, b = (datetime.datetime.fromtimestamp(t).strftime("%H:%M") for t in info["quando"])
        print(f"  {sid}  fila {idx.get(sid, '?'):>4}  runs {a}–{b}  pastas {len(info['pastas'])}")
    faltam = [s for s in esc if s not in idx]
    if faltam:
        sys.exit(f"ERRO: {len(faltam)} cenários fora do banco ({faltam[:3]}…); nada foi feito")
    if not args.aplicar:
        print("\n(só mostrando; acrescente --aplicar para devolver)")
        return

    # 1) fila primeiro: um cenário que a máquina já pegou de novo não pode ter as pastas movidas
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", FILA,
                        f"cd {REPO_FILA} && PYTHONPATH=$PWD .venv/bin/python - '{json.dumps(sorted(idx.values()))}'"],
                       input=DEVOLVER, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"ERRO na fila: {r.stderr.strip()}; nada foi movido")
    fila = json.loads(r.stdout.strip().splitlines()[-1])
    devolvidos = set(fila["devolvidos"])
    print(f"fila: {len(devolvidos)} devolvidos; em andamento (ficam): {fila['em_andamento']}")

    # 2) move as pastas só dos devolvidos (as pastas são do root: sudo mv)
    raiz = Path(args.raiz)
    destino_base = raiz.parent / f"{raiz.name}_devolvidos_{args.rotulo}"
    n = 0
    for sid, info in esc.items():
        if idx[sid] not in devolvidos:
            continue
        for pasta in info["pastas"]:
            rel = pasta.relative_to(pasta.parent.parent.parent)      # <raiz ou _gemeos>/wN/<run>
            destino = destino_base / rel
            subprocess.run(["sudo", "mkdir", "-p", str(destino.parent)], check=True)
            subprocess.run(["sudo", "mv", str(pasta), str(destino)], check=True)
            n += 1
    print(f"movidas {n} pastas para {destino_base}/ — os cenários serão refeitos pela fila")


if __name__ == "__main__":
    main()
