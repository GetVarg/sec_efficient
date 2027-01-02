"""Quanto as respostas ao alerta ajudam NA CONFIG ATUAL da v4, estimado nos próprios dados da coleta.

O melhor caso v4 (oráculo, +0,74) foi medido com a janela de 5 s; a coleta usa 2,5 s com a ação logo antes da
janela. Rodar o oráculo de novo tomaria as máquinas da coleta. Esta é uma estimativa com o que já foi coletado:

  para cada cenário, os 5 runs AD (mixture) comparados ao A0 do mesmo cenário: Δ = ΣSLA(AD) − ΣSLA(A0).
  Dentro do MESMO cenário, separa os runs que aplicaram a ação X durante o ataque dos que não aplicaram
  nenhuma resposta ao alerta durante o ataque. Efeito de X = média(Δ com X) − média(Δ sem resposta),
  média entre cenários, IC 95% por bootstrap de cenários.

NÃO é o oráculo: a mixture faz outras ações no mesmo run (réplicas, banda, rollback), e no modo 'rules' ela
responde quando há alerta. Comparar dentro do cenário tira o efeito do cenário, não o do momento. Vale como
ordem de grandeza e sinal; o oráculo é que isola a ação.

  python -m scripts.efeito_acoes_v4 runs_v4 ~/espelho_v4/*/runs_v4
"""
import argparse
import json
import random
import re
import statistics
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")
RESPOSTAS = ("port_hopping", "port_remap", "filtrar_origem", "limitar_origem")
CONEXAO = {"TCP", "HTTP", "POST", "STRESS", "SYN"}


def _sla(cen, pasta):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    _, rows = load_run(pasta)
    sla = episode_rewards(cen, rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))["sla"]
    durante = {r["action"]["action_type"].split(":")[0] for r in rows[1:]
               if (r.get("resources") or {}).get("phase") == "durante"}
    return sum(sla), durante


def carregar(raizes):
    runs = {}
    for raiz in raizes:
        for pronto in Path(raiz).glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if m and (pronto / "steps.csv").exists():
                runs.setdefault(m["sid"], {})[(m["variant"], int(m["rep"]))] = pronto
    cenarios = []
    for sid, rs in runs.items():
        if ("A0", 0) not in rs or not any(v == "AD" for v, _ in rs):
            continue
        try:
            cen = json.loads((rs[("A0", 0)] / "manifest.json").read_text())["scenario"]
            a0, _ = _sla(cen, rs[("A0", 0)])
            ads = [_sla(cen, p) for (v, _), p in sorted(rs.items()) if v == "AD"]
        except (OSError, ValueError, KeyError):
            continue
        cenarios.append(dict(sid=sid, tipo=(cen.get("strata") or {}).get("attack_type"),
                             porte=(cen.get("strata") or {}).get("size"),
                             ads=[(s - a0, d) for s, d in ads]))
    return cenarios


def _ic(v, n=2000, semente=0):
    rng = random.Random(semente)
    medias = sorted(statistics.mean(rng.choices(v, k=len(v))) for _ in range(n))
    return medias[int(0.025 * n)], medias[int(0.975 * n)]


def efeito(cenarios, escolher):
    """escolher(cenário) -> ação X (ou None). Diferença dentro do cenário: com X − sem resposta."""
    difs, com_abs = [], []
    for c in cenarios:
        x = escolher(c)
        if not x:
            continue
        com = [d for d, acoes in c["ads"] if x in acoes]
        sem = [d for d, acoes in c["ads"] if not acoes & set(RESPOSTAS)]
        if com and sem:
            difs.append(statistics.mean(com) - statistics.mean(sem))
        if com:
            com_abs.append(statistics.mean(com))
    return difs, com_abs


def _linha(nome, difs, com_abs):
    if len(difs) < 3:
        return f"  {nome:<16} poucos cenários com e sem a ação (n={len(difs)})"
    lo, hi = _ic(difs)
    return (f"  {nome:<16} {statistics.mean(difs):+.3f} [{lo:+.3f}; {hi:+.3f}]  n={len(difs):>3} cenários"
            f"  | Δ médio contra o A0 quando usada: {statistics.mean(com_abs):+.3f}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("raizes", nargs="+")
    args = p.parse_args(argv)
    cen = carregar(args.raizes)
    print(f"{len(cen)} cenários com A0 e AD | {sum(len(c['ads']) for c in cen)} runs AD")
    print("\nefeito da ação durante o ataque = Δ(com ela) − Δ(sem nenhuma resposta), dentro do mesmo cenário")
    for x in RESPOSTAS:
        print(_linha(x, *efeito(cen, lambda c, x=x: x)))
    print("\ncombinado (o que o melhor caso sugere): port_remap nos ataques por conexão, limitar_origem nos volumétricos")
    comb = lambda c: "port_remap" if c["tipo"] in CONEXAO else "limitar_origem"
    print(_linha("combinado", *efeito(cen, comb)))
    for porte in ("small", "large"):
        print(_linha(f"  só {porte}", *efeito([c for c in cen if c["porte"] == porte], comb)))
    print("\npor tipo de ataque (ação do combinado):")
    for tipo in sorted({c["tipo"] for c in cen if c["tipo"]}):
        print(_linha(f"  {tipo}", *efeito([c for c in cen if c["tipo"] == tipo], comb)))
    print("\nreferência: melhor caso v4 (oráculo, janela de 5 s): combinado +0,738 [+0,284; +1,192];"
          " port_remap +0,79; limitar +0,40. Ruído típico do episódio (gêmeos): ~0,3–0,5")


if __name__ == "__main__":
    main()
