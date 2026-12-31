"""Teste do ovs_batch: a rede montada em lote é IDÊNTICA à montada do jeito atual? E quanto mais rápido?

Monta e desmonta só a REDE (sem episódio, sem ataque) de alguns cenários, alternando os dois modos, e
compara o que importa para o experimento: portas de cada switch, regras OpenFlow (sem contadores), filas
e classes de banda (tc) de cada interface. Imprime o tempo de cada etapa nos dois modos.

Usa a instância 9 (interfaces w9_*), que não colide com a coleta (w0/w1). Leve: não roda episódio.
Uso (numa máquina com Mininet; dá para rodar com a coleta ligada numa máquina folgada como a BOOK):
    sudo .venv/bin/python -m scripts.testar_ovs_batch --cenarios 3
"""
import argparse
import re
import statistics
import subprocess
from pathlib import Path

NUMEROS_VOLATEIS = re.compile(r"(duration|n_packets|n_bytes|idle_age|hard_age)=[^,\s]+,?\s*")


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def retrato(fabric):
    """O estado da rede que o experimento enxerga, sem números que mudam com o tempo."""
    out = {}
    for sw in fabric.net.switches:
        portas = sorted(_run(["ovs-vsctl", "list-ports", sw.name]).split())
        regras = sorted(NUMEROS_VOLATEIS.sub("", l).strip()
                        for l in _run(["ovs-ofctl", "-O", "OpenFlow13", "dump-flows", sw.name]).splitlines()
                        if "actions=" in l)
        out[sw.name] = dict(portas=portas, regras=regras)
    for intf in sorted({i for (a, b), i in fabric.links.items()}, key=lambda i: i.name):
        out["tc:" + intf.name] = sorted(_run(["tc", "qdisc", "show", "dev", intf.name]).splitlines()
                                        + _run(["tc", "class", "show", "dev", intf.name]).splitlines())
    return out


def diferencas(a, b):
    difs = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            difs.append(k)
    return difs


def montar(cenario, batch, instancia=9):
    import time
    from coord_seg_sla.net.instance import Instance
    from coord_seg_sla.net.smart_network.fabric_graph import FabricV2
    f = FabricV2(Instance(instancia), cenario)
    f.ovs_batch = batch
    t0 = time.monotonic()
    f.__enter__()
    try:
        foto = retrato(f)
    finally:
        f.__exit__(None, None, None)
    return foto, dict(f.tempos, total=round(time.monotonic() - t0, 2))


def main(argv=None):
    from coord_seg_sla import ROOT
    from coord_seg_sla.experiments.scenarios import bank
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cenarios", type=int, default=3)
    p.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios_v2.yaml")
    args = p.parse_args(argv)
    todos = list(bank(args.scenarios))[:350]
    # um grande, um médio e um pequeno (o tempo de montagem cresce com o tamanho)
    por_tamanho = sorted(todos, key=lambda s: len(s["topology"]))
    escolhidos = [por_tamanho[-1], por_tamanho[len(por_tamanho) // 2], por_tamanho[0]][: args.cenarios]
    tempos = {False: [], True: []}
    iguais = True
    for cen in escolhidos:
        foto_a, t_a = montar(cen, False)
        foto_b, t_b = montar(cen, True)
        tempos[False].append(t_a)
        tempos[True].append(t_b)
        difs = diferencas(foto_a, foto_b)
        iguais &= not difs
        print(f"{cen['id']} ({len(cen['topology'])} hosts): rede {'IDÊNTICA' if not difs else 'DIFERENTE em ' + ', '.join(difs[:5])}"
              f" | total atual {t_a['total']:.1f}s → lote {t_b['total']:.1f}s")
    print("\nETAPA (mediana s)                     atual    lote")
    etapas = sorted({k for t in tempos[False] + tempos[True] for k in t})
    for k in etapas:
        a = [t[k] for t in tempos[False] if k in t]
        b = [t[k] for t in tempos[True] if k in t]
        if a and b:
            print(f"  {k:<34} {statistics.median(a):7.2f} {statistics.median(b):7.2f}")
    print("\nVEREDITO:", "pode ligar (rede idêntica)" if iguais else "NÃO ligar: a rede saiu diferente")


if __name__ == "__main__":
    main()
