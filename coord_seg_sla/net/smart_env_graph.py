"""Ambiente do dataset v2 (schema 2). Reaproveita o `step` do v1; muda rede, ações e observação.

Ações (índice de entidade → alvo):
  * 0..G-1: grupos — port_hopping, replica_*, ``redirect:<j>`` (j = índice do caminho candidato);
  * G..G+L-1: enlaces (ordenados pelo nome) — bw_increase / bw_decrease.
O passo de banda é 3% da capacidade base do enlace (no v1: 0,3 Mbit/s em 10 Mbit/s)
e a banda fica entre 10% e 100% da base.

Defesas da v4 (chave `defesas:` da config de tempo; sem ela, tudo como acima — os dados da v3 seguem
válidos e comparáveis):
  * port_remap: liga a ação port_remap — a porta pública muda e só os clientes do grupo passam (o resto
    do TCP para o VIP:80 é descartado), sem reiniciar servidor. O port_hopping continua sendo o de sempre
    (troca a porta INTERNA e reinicia os servidores; o atacante segue, porque a borda reescreve o VIP:80);
  * filtro_origem: liga filtrar_origem / limitar_origem nas origens que o Snort marcou para o grupo
    (limite_origem_mbps, padrão 1,0).
"""

from functools import partial
from coord_seg_sla.core.observation_graph import observe_v2
from coord_seg_sla.core.types import Action
from coord_seg_sla.detection.snort import alerts_to_host_flags
from coord_seg_sla.experiments.policies import IDLE
from .smart_env_base import SmartEnv

BW_STEP = 0.03
BW_FLOOR = 0.10


class SmartEnvV2(SmartEnv):
    def make_fabric(self):
        from .smart_network.fabric_graph import FabricV2

        return FabricV2(self.instance, self.scenario)

    def capture_ports(self, net):
        return net.capture_ports()

    def host_flags(self, net, alerts):
        ip_to_host = {host.IP(): name for name, host in net.clients.items()}
        vip_to_host = {net.services[g].vip: hosts[0] for g, hosts in net.groups.items()}
        # origens que o Snort marcou mandando tráfego para o VIP de cada grupo (na janela que acabou):
        # é o que o defensor sabe para bloquear/limitar na entrada (v4, defesas.filtro_origem)
        vip_grupo = {net.services[g].vip: g for g in net.groups}
        marcadas = {g: set() for g in net.groups}
        for alert in alerts:
            g = vip_grupo.get(alert.dst_addr)
            if g is not None and alert.src_addr:
                marcadas[g].add(alert.src_addr)
        if self is not None:
            self.origens_marcadas = marcadas
        return alerts_to_host_flags(alerts, ip_to_host, vip_to_host)

    def build_observation(self, net, samples, flags, capacity):
        groups = sorted(net.groups)
        group_links = {g: net.path_links(g) for g in groups}
        capacity_of = {g: min(net.bandwidth[n] for n in group_links[g]) for g in groups}
        return observe_v2(
            net.groups, samples, flags, self.scenario["classes"], capacity_of, group_links,
            net.link_names, net.bandwidth, net.link_util, capacity,
        )

    def _defesas(self):
        return getattr(self.fabric, "defesas", None) or {}

    def _novas_origens(self, grupo, kind):
        """Origens marcadas para o grupo que a ação ainda não cobre.

        O filtro vale por (grupo, origem): descarta só o tráfego da origem para o VIP DESTE grupo, então a
        mesma origem atacando outro grupo continua filtrável lá. O limite vale por origem: restringe a
        interface do host, e isso já cobre todos os grupos que ela ataca.
        """
        marcadas = (getattr(self, "origens_marcadas", None) or {}).get(grupo, set())
        if kind == "filtrar_origem":
            feitas = {ip for g, ip in getattr(self, "origens_filtradas", set()) if g == grupo}
        else:
            feitas = getattr(self, "origens_limitadas", set())
        return sorted(marcadas - feitas)

    def _bw_limits(self, net, link):
        base = net.base_bandwidth[link]
        return BW_FLOOR * base, base, BW_STEP * base

    def valid_actions(self):
        net = self.fabric
        names = list(net.groups)
        actions = [IDLE]
        if self.undo_history:
            actions.append(Action(None, "rollback"))
        for i, name in enumerate(names):
            svc = net.services[name]
            kinds = ["port_hopping"]
            if svc.active < len(svc.pool):
                kinds += ["replica_increase", "replica_expand"]
            if svc.active > 1:
                kinds += ["replica_decrease", "replica_shrink"]
            kinds += [f"redirect:{j}" for j in range(len(net.candidates[name]))
                      if j != net.paths[name]]
            if self._defesas().get("port_remap") and not svc.restrito:
                kinds += ["port_remap"]
            if self._defesas().get("filtro_origem"):
                kinds += [k for k in ("filtrar_origem", "limitar_origem") if self._novas_origens(name, k)]
            actions.extend(Action(i, k) for k in kinds)
        for k, link in enumerate(net.link_names):
            low, high, _ = self._bw_limits(net, link)
            if net.bandwidth[link] < high - 1e-9:
                actions.append(Action(len(names) + k, "bw_increase"))
            if net.bandwidth[link] > low + 1e-9:
                actions.append(Action(len(names) + k, "bw_decrease"))
        return actions

    def apply(self, action):
        if action not in self.valid_actions():
            raise ValueError("Ação inválida")
        net = self.fabric
        names = list(net.groups)
        kind = action.action_type
        if action == IDLE:
            return 0.0
        if kind == "rollback":
            restore, bandwidth_cost = self.undo_history[-1]
            restore()
            self.undo_history.pop()
            return bandwidth_cost
        delta = 0.0
        if kind.startswith("bw_"):
            link = net.link_names[action.entity_index - len(names)]
            low, high, step = self._bw_limits(net, link)
            old = net.bandwidth[link]
            new = old + (step if kind == "bw_increase" else -step)
            new = round(max(low, min(high, new)), 3)
            net.shape(link, new)
            restore = partial(net.shape, link, old)
            delta = new - old
        else:
            name = names[action.entity_index]
            service = net.services[name]
            if kind.startswith("redirect:"):
                restore = partial(net.route, name, net.paths[name])
                net.route(name, int(kind.split(":")[1]))
            elif kind in ("filtrar_origem", "limitar_origem"):
                ips = self._novas_origens(name, kind)
                if kind == "filtrar_origem":
                    chaves, atributo = {(name, ip) for ip in ips}, "origens_filtradas"
                    cookie = net.filtrar_origem(name, ips)
                    desfazer = partial(net.desfiltrar, name, ips, cookie)
                else:
                    chaves, atributo = set(ips), "origens_limitadas"
                    feitas = net.limitar_origem(ips, self._defesas().get("limite_origem_mbps", 1.0))
                    desfazer = partial(net.deslimitar, feitas)
                setattr(self, atributo, getattr(self, atributo, set()) | chaves)

                def restore(chaves=chaves, atributo=atributo, desfazer=desfazer):
                    desfazer()
                    setattr(self, atributo, getattr(self, atributo) - chaves)
            elif kind == "port_remap":
                service.restringir([net.clients[h].IP() for h in net.groups[name]])
                restore = service.liberar
            elif kind == "port_hopping":
                restore = partial(service.set_port, service.port)
                service.apply(kind)
            else:
                restore = partial(service.set_replicas, service.active)
                service.apply(kind)
        self.undo_history.append((restore, max(0.0, -delta)))
        return max(0.0, delta)
