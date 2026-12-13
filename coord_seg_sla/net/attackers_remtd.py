"""Seleção de alvo dos quatro perfis de atacante do RE-MTD (SC, SV, MC, MV).

Este módulo NÃO gera pacotes. Decide, a cada passo, QUAIS serviços o atacante
mira. O disparo é feito pela rede (Fabric.attack), reutilizando o ScapyFlooding
do SMART. Rede Mininet isolada, para pesquisa de defesa contra DDoS.

  S = alvo único   | M = espalhado por todos os serviços
  C = alvo fixo    | V = alvo muda reagindo às defesas (maior carga observada)
"""

import random


class TargetSelector:
    def __init__(self, profile, services, rng=None):
        if profile not in {"SC", "SV", "MC", "MV"}:
            raise ValueError("Perfil deve ser SC, SV, MC ou MV")
        self.spread = profile[0] == "M"
        self.variable = profile[1] == "V"
        self.services = sorted(services)
        if not self.services:
            raise ValueError("Pelo menos um serviço é necessário")
        self.rng = rng or random.Random()
        self.hits = {s: 0 for s in self.services}
        self.fixed = None

    def choose(self, load):
        """`load`: dict serviço -> carga observável (ex.: utilização em [0,1])."""
        missing = set(self.services) - set(load)
        if missing:
            raise ValueError(f"Carga ausente para: {sorted(missing)}")
        if self.spread:
            targets = set(self.services)
        elif self.variable:
            weight = {s: 0.9 * load[s] + 0.1 * self.hits[s] for s in self.services}
            best = max(weight.values())
            targets = {next(s for s in self.services if weight[s] == best)}
        else:  # SC: fixa no serviço de maior carga do primeiro passo
            if self.fixed is None:
                best = max(load[s] for s in self.services)
                self.fixed = next(s for s in self.services if load[s] == best)
            targets = {self.fixed}
        for s in targets:
            self.hits[s] += 1
        return targets