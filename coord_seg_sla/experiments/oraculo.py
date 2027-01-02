"""Oráculo reativo: o MELHOR CASO de uma ação, para medir se ela consegue defender (diagnóstico).

Fica parado até ver o ataque (a 1ª janela da fase 'durante' já medida) e então aplica UMA ação do
tipo pedido no grupo atacado DE VERDADE (`env.victims`, a vítima sorteada pelo ambiente na janela
que acabou). Enquanto o ataque continua, aplica a mesma ação nas outras vítimas, uma por decisão; depois
não faz mais nada (não desfaz). É uma defesa com detecção perfeita e resposta na primeira decisão possível
— um teto do que aquela ação entrega, não uma política realista.

Só LÊ o ambiente (fase da próxima janela e vítimas da janela anterior): não chama o sorteio de alvos,
então o ataque do run é o mesmo do A0 da mesma repetição (mesma semente).

Tipos: port_hopping, replica_increase, replica_expand, redirect (o 1º caminho alternativo do grupo),
bw_decrease (no enlace do caminho da vítima com mais uso) e, na v4, filtrar_origem / limitar_origem
(nas origens que o Snort marcou para o grupo; só existem com `defesas.filtro_origem`) e port_remap
(com `defesas.port_remap`).
"""
from coord_seg_sla.core.types import Action
from coord_seg_sla.experiments.policies import IDLE

TIPOS = ("port_hopping", "replica_increase", "replica_expand", "redirect", "bw_decrease",
         "filtrar_origem", "limitar_origem", "port_remap")


class OraculoReativo:
    def __init__(self, tipo):
        if tipo not in TIPOS:
            raise ValueError(f"tipo desconhecido: {tipo}")
        self.tipo = tipo
        self.env = None
        self.tratadas = set()

    def ligar(self, env):
        self.env = env

    def _proxima_fase(self):
        env = self.env
        return env.schedule[env.index][0] if env.index < len(env.schedule) else None

    def _acao(self, grupo, opcoes):
        net = self.env.fabric
        nomes = list(net.groups)
        i = nomes.index(grupo)
        if self.tipo == "redirect":
            alvo = next((o for o in opcoes if o.entity_index == i and o.action_type.startswith("redirect:")), None)
        elif self.tipo == "bw_decrease":
            enlaces = [l for l in net.path_links(grupo) if l in net.link_names]
            if not enlaces:
                return None
            pior = max(enlaces, key=lambda l: (net.link_util.get(l, 0.0), l))
            alvo = Action(len(nomes) + net.link_names.index(pior), "bw_decrease")
        else:
            alvo = Action(i, self.tipo)
        return alvo if alvo in opcoes else None

    def choose(self, observation, resources, options):
        if self.env is None or self._proxima_fase() != "durante":
            return IDLE
        for grupo in sorted(self.env.victims or ()):
            if grupo in self.tratadas:
                continue
            self.tratadas.add(grupo)
            acao = self._acao(grupo, options)
            if acao is not None:
                return acao
        return IDLE
