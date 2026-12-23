"""Item 12: detecção real (snort atribuindo por destino) no lugar do oráculo.

Base-independente: substituição exata; se não casar, PARA sem corromper. Raiz do repo:
    python aplicar_deteccao.py
Depois:
    PYTHONPATH=. python -m pytest -m "not vm" -q
    git add -A && git commit -m "deteccao: snort por dst_addr (VIP->grupo), sem oraculo de self.victims"
"""
from pathlib import Path

EDITS = [
 ("coord_seg_sla/net/smart_env_graph.py",
  '''    def host_flags(self, net, alerts):
        flags = alerts_to_host_flags(alerts, {h.IP(): n for n, h in net.clients.items()})
        attacker = next(iter(net.attacker_ips.values()))
        if any(a.src_addr == attacker for a in alerts):
            for group in self.victims:          # o alerta do atacante marca os grupos sob ataque
                flags[net.groups[group][0]] = 1
        return flags''',
  '''    def host_flags(self, net, alerts):
        # Detecção real: um grupo é marcado se o snort levantou um alerta destinado ao
        # VIP dele. Sem oráculo — `self.victims` continua só para LANÇAR o ataque, não
        # para detectar. Logo o attack_detected passa a ter FP/FN reais do snort.
        flags = alerts_to_host_flags(alerts, {h.IP(): n for n, h in net.clients.items()})
        vip_to_group = {net.services[g].vip: g for g in net.groups}
        for alert in alerts:
            group = vip_to_group.get(alert.dst_addr)
            if group is not None:
                flags[net.groups[group][0]] = 1
        return flags'''),
]


def main():
    for path, old, new in EDITS:
        p = Path(path)
        text = p.read_text(encoding="utf8")
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"ABORTADO: trecho {'não encontrado' if n == 0 else f'ambíguo ({n}x)'} em {path}\n"
                             f"(repo divergente — me avise que eu mando o trecho à mão)")
        p.write_text(text.replace(old, new), encoding="utf8")
        print("  editado", path)
    print("OK — rode os testes e comite.")


if __name__ == "__main__":
    main()
