"""Teste rápido de funcionamento da v4 (≤ 30 min): o código novo roda na rede de verdade?

Em cada máquina, 1 cenário de treino (ataques de conexão, onde o port hopping atua; o menor vai para a
mint35), com configs/step_timing_v4.yaml: 00, A0 e o oráculo com o port hopping que remapeia (rep 0).
Não é um teste de efeito — é só para confirmar, antes da coleta, que:
  1. os 3 runs terminam;
  2. as fases saem em janelas inteiras: 1–2 antes, 3–4 de ataque, ≥ 2 depois;
  3. o oráculo agiu (port hopping) durante o ataque;
  4. o ritmo segura (≤ 5% das janelas atrasadas) e a sonda responde (nenhuma janela vazia);
  5. as recompensas são números finitos.

    sudo tmux new -d -s t4 "bash -c '.venv/bin/python -m scripts.teste_v4 rodar > teste_v4.log 2>&1'"
    .venv/bin/python -m scripts.teste_v4 conferir
"""
import argparse
import json
import math
import re
import socket
from pathlib import Path

CONFIG = "configs/step_timing_v4.yaml"
SAIDA = Path("runs_teste_v4")
ATAQUES = ("TCP", "POST", "HTTP")
MAQUINAS = {"BOOK": "book", "DESKTOP-RRPORS0": "pc4", "pedro-300E5M-300E5L": "mint35"}


def maquina():
    h = socket.gethostname()
    for k, v in MAQUINAS.items():
        if h.lower().startswith(k.lower()):
            return v
    raise SystemExit(f"máquina desconhecida: {h}")


def cenario_da_maquina(scenarios="configs/scenarios_v2.yaml", split="configs/split_v3.json"):
    from coord_seg_sla.experiments.scenarios import bank
    treino = set(json.loads(Path(split).read_text())["train"])
    cand = sorted((c for c in bank(Path(scenarios)) if c["id"] in treino
                   and (c.get("strata") or {}).get("attack_type") in ATAQUES),
                  key=lambda c: (len(c["topology"]), c["id"]))
    ordem = {"mint35": 0, "pc4": 1, "book": 2}          # o menor para a mint35
    return cand[ordem[maquina()]]


def cmd_rodar(args):
    import yaml
    from coord_seg_sla.experiments.collector import clean_reference, collect
    from coord_seg_sla.experiments.oraculo import OraculoReativo
    from coord_seg_sla.net.instance import Instance
    from scripts.schedule import _matar_orfaos
    timing = yaml.safe_load(Path(CONFIG).read_text())
    cen = cenario_da_maquina()
    print(f"{maquina()}: cenário {cen['id']} ({(cen.get('strata') or {}).get('attack_type')}, "
          f"{len(cen['topology'])} hosts)", flush=True)
    _matar_orfaos()
    inst = Instance(0)
    clean, calibrado = clean_reference(SAIDA, inst, cen, timing, args.cfg, 0)
    print(clean, flush=True)
    print(collect(SAIDA, inst, calibrado, timing, args.cfg, "nothing", 0, attack=True), flush=True)
    print(collect(SAIDA, inst, calibrado, timing, args.cfg, "forte_ph", 0, attack=True,
                  agent=OraculoReativo("port_hopping")), flush=True)
    print("FIM", flush=True)


RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r0$")


def conferir(raiz=SAIDA):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    from scripts.validar_coleta import _n_sonda
    runs = {}
    for pronto in Path(raiz).glob("w*/*/pronto"):
        m = RUN.match(pronto.parent.name)
        if m and (pronto / "steps.csv").exists():
            runs[m["variant"] if m["variant"] != "AD" else m["name"]] = load_run(pronto)
    L, ok = [f"== {socket.gethostname()}: runs prontos {sorted(runs)}"], []

    def crit(nome, cond, det):
        ok.append(cond)
        L.append(f"   {'OK    ' if cond else 'FALHOU'} {nome}: {det}")

    crit("1 runs", set(runs) >= {"00", "A0", "forte_ph"}, f"{len(runs)}/3")
    if "A0" in runs:
        meta, rows = runs["A0"]
        fases = [(r.get("resources") or {}).get("phase") for r in rows]
        n = {f: fases.count(f) for f in ("antes", "durante", "depois")}
        crit("2 fases", 1 <= n["antes"] <= 2 and 3 <= n["durante"] <= 4 and n["depois"] >= 2,
             f"{n} ({len(fases)} janelas)")
    if "forte_ph" in runs:
        _, rows = runs["forte_ph"]
        acoes = [((r.get("resources") or {}).get("phase"), r["action"]["action_type"]) for r in rows]
        crit("3 oráculo", any(a == "port_hopping" and f == "durante" for f, a in acoes),
             ", ".join(f"{f}:{a}" for f, a in acoes if a != "NOTHING") or "nenhuma ação")
    atrasos, vazias, finitos = [], 0, True
    for nome, (meta, rows) in runs.items():
        for r in rows:
            res = r.get("resources") or {}
            if res.get("cadence_late_s") is not None:
                atrasos.append(res["cadence_late_s"])
            perc = (r.get("observation") or {}).get("sla_percentiles") or {}
            vazias += bool(perc) and all(_n_sonda(v) == 0 for v in perc.values())
        t = episode_rewards(meta["scenario"], rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))
        finitos &= all(math.isfinite(x) for x in t["reward"])
    frac = sum(a > 0.05 for a in atrasos) / len(atrasos) if atrasos else 1.0
    crit("4 ritmo e sonda", frac <= 0.05 and vazias == 0, f"{frac:.0%} das janelas atrasadas, {vazias} janelas sem sonda")
    crit("5 recompensas", finitos and bool(runs), "finitas" if finitos else "NaN/inf")
    L.append(f"   VEREDITO: {'FUNCIONA' if ok and all(ok) else 'NÃO FUNCIONA — me mande esta saída e o fim do teste_v4.log'}")
    return "\n".join(L), all(ok)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rodar")
    r.add_argument("--cfg", default="/usr/local/etc/snort/snort.lua")
    sub.add_parser("conferir")
    args = ap.parse_args(argv)
    if args.cmd == "rodar":
        cmd_rodar(args)
    else:
        print(conferir()[0])


if __name__ == "__main__":
    main()
