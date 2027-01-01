import os
import socket
import time
from functools import partial
from pathlib import Path
from coord_seg_sla import ROOT
from coord_seg_sla.core.types import Action, StepRecord
from coord_seg_sla.core.interface import EntityEnv
from coord_seg_sla.core.sla import load_classes
from coord_seg_sla.core.observation_base import observe
from coord_seg_sla.core.reward import SmartReward


def esperar_cadencia(inicio, periodo, agora=time.monotonic, dormir=time.sleep):
    """Ritmo fixo: espera até `inicio + periodo`. Devolve o atraso (s) se o prazo já passou."""
    falta = inicio + periodo - agora()
    if falta > 0:
        dormir(falta)
        return 0.0
    return -falta
from coord_seg_sla.core.action_taxonomy import classify
from coord_seg_sla.detection.snort import run_snort_on_pcap, alerts_to_host_flags
from coord_seg_sla.experiments.scenarios import fases_em_janelas, windows, jitter_phases
from coord_seg_sla.experiments.policies import IDLE
from .smart_network.capture import capture
from .smart_network.kpis import read_kpis
from .smart_network.kpis import read_kpis, count_from
from .attackers_remtd import TargetSelector
from random import Random
from coord_seg_sla.core.seeding import derive_seed


class SmartEnv(EntityEnv):
    def __init__(self, instance, scenario, timing, cfg, folder, variant):
        self.instance, self.scenario, self.timing = instance, scenario, timing
        self.cfg, self.folder, self.variant = cfg, Path(folder), variant
        self.classes = load_classes()
        self.fabric = None
        self.victims = set()
        self.undo_history = []

    def _parar_capturas(self):
        capturas, self._capturas = getattr(self, "_capturas", None), None
        if capturas:
            for c in capturas[1:]:
                try:
                    c.parar()
                except Exception:
                    pass

    def close(self):
        self.undo_history.clear()
        self._parar_capturas()                  # antes de a rede sumir
        if self.fabric:
            fabric = self.fabric
            fabric.__exit__(None, None, None)
            self.tempos = dict(getattr(fabric, "tempos", {}) or {})
            self.fabric = None

    def make_fabric(self):
        from .smart_network.fabric_base import Fabric

        topology = self.scenario["topology"]
        if isinstance(topology, str):
            topology = ROOT / "configs/smart_topologies" / topology
        return Fabric(self.instance, topology, self.scenario["reserve"])

    def reset(self, seed, realization=None):
        # `seed` define a REDE/cenário (fixa entre repetições); `realization` varia a
        # realização estocástica (início/timing do ataque, escolha de alvos) por repetição.
        # Sem realization, cai no seed do cenário (comportamento antigo).
        realization = seed if realization is None else realization
        self.close()
        self.seed, self.index = seed, 0
        self.reward = SmartReward()
        # --- preparação do ataque (antes de a rede existir) ---
        attack = self.scenario.get("attack")
        self.attack_on = self.variant in ("AD", "A0") and attack is not None
        self.attack_type = attack["type"] if attack else None
        self.selector = None
        self.last_obs = None
        # ------------------------------------------------------
        if self.timing.get("fases_em_janelas"):
            # v4 (PLANO §12, C2): janelas inteiras, ataque do tamanho sorteado pelo cenário, início por repetição
            phases = fases_em_janelas(
                self.timing["fases_em_janelas"], self.timing["capture_window_s"],
                Random(derive_seed(seed, "fases_em_janelas")), Random(derive_seed(realization, "timing")),
            )
        else:
            phases = jitter_phases(
                self.scenario["phases"], self.timing["capture_window_s"],
                Random(derive_seed(realization, "timing")),
            )
        self.schedule = list(windows(phases, self.timing["capture_window_s"]))
        fabric = self.make_fabric()
        fabric.ovs_batch = bool(self.timing.get("ovs_batch", False))   # padrão: como sempre foi
        fabric.defesas = dict(self.timing.get("defesas") or {})        # padrão: ações como sempre foram
        self.fabric = fabric.__enter__()
        # modo da sonda de SLA e do tráfego legítimo (configs/step_timing*.yaml); sem a chave = como sempre foi
        self.fabric.probe_mode = self.timing.get("probe_mode", "spawn")
        self.fabric.traffic_mode = self.timing.get("traffic_mode", "window")
        self.fabric.traffic_warmup_s = self.timing.get("traffic_warmup_s", self.timing["capture_window_s"])
        self.cadence_late_s = None
        try:
            if self.attack_on:
                self.selector = TargetSelector(
                    attack["profile"],
                    list(fabric.groups),
                    Random(derive_seed(realization, "attack")),
                )
            t0 = time.monotonic()
            obs = self.measure(self.timing["capture_window_s"], "initial")[0]
            if isinstance(getattr(self.fabric, "tempos", None), dict):   # inclui aquecimento e sondas
                self.fabric.tempos["medida_inicial"] = round(time.monotonic() - t0, 3)
            self.last_obs = obs
            return obs
        except BaseException:
            self.close()
            raise
        

    def measure(self, duration, label):
        self.window_start = time.monotonic()   # referência do ritmo fixo (fixed_cadence)
        net = self.fabric
        cap = self.folder / f"{label}.pcapng"
        client_cap = self.folder / f"{label}.clients.pcapng"
        edge_ports, client_ports = self.capture_ports(net)
        t_abrir = time.monotonic()
        if self.timing.get("capture_mode") == "continuous":
            # captura ligada o episódio inteiro; a janela é recortada pelo horário, no MESMO intervalo da sonda
            if getattr(net, "probe_mode", None) != "persistent":
                raise ValueError("capture_mode: continuous exige probe_mode: persistent")
            portas = (tuple(edge_ports), tuple(client_ports))
            if getattr(self, "_capturas", None) is None or self._capturas[0] != portas:
                self._parar_capturas()
                from .smart_network.capture import CapturaContinua
                self._capturas = (portas, CapturaContinua(edge_ports), CapturaContinua(client_ports))
            t_janela = time.monotonic()
            probes = net.sample(duration)
            t_fechar = time.monotonic()
            t0w, t1w = net.janela_relogio
            # o ritmo conta do início da JANELA DA SONDA (não do início da medida): assim a 1ª janela não
            # herda o tempo de ligar as capturas e aquecer o tráfego na medida inicial
            self.window_start = net.janela_mono
            self._capturas[1].recortar(t0w, t1w, cap)
            self._capturas[2].recortar(t0w, t1w, client_cap)
        else:
            with capture(cap, edge_ports), capture(client_cap, client_ports):
                t_janela = time.monotonic()
                probes = net.sample(duration)
                t_fechar = time.monotonic()
        start = time.monotonic()
        # onde vai o tempo da janela (só registro): abrir as capturas, a janela da sonda (inclui esperar
        # os pedidos começados nela terminarem) e fechar as capturas
        etapas_captura = dict(captura_abrir=round(t_janela - t_abrir, 3), janela_sonda=round(t_fechar - t_janela, 3),
                              captura_fechar=round(start - t_fechar, 3))
        from .smart_network import kpis as _kpis
        atacantes = getattr(net, "all_attacker_ips", list(net.attacker_ips.values()))
        alerts = delivered = None
        if self.timing.get("processing") == "rapido":
            # mesmo resultado numérico, mais rápido: só os pacotes dos clientes são dissecados, a contagem
            # do ataque sai na mesma passada e o Snort (processo à parte) roda em paralelo
            from concurrent.futures import ThreadPoolExecutor
            from .smart_network.pcap_rapido import NaoSuportado, read_kpis_rapido
            with ThreadPoolExecutor(1) as pool:
                snort = pool.submit(run_snort_on_pcap, cap, self.cfg, self.folder / f"{label}.alerts.jsonl")
                try:
                    samples, delivered = read_kpis_rapido(
                        cap, client_cap, net.endpoints(), duration, atacantes,
                        vazio_ok=self.timing.get("capture_mode") == "continuous")
                except NaoSuportado:
                    samples = read_kpis(cap, client_cap, net.endpoints(), duration)
                perfil = dict(_kpis.TEMPOS)
                marca = time.monotonic()
                alerts = snort.result()
                perfil["snort_espera"] = round(time.monotonic() - marca, 3)
        else:
            samples = read_kpis(cap, client_cap, net.endpoints(), duration)
            perfil = dict(_kpis.TEMPOS)              # quanto cada parte do processamento levou (só registro)
        marca = time.monotonic()
        for name, metrics in samples.items():
            probe = probes[name]
            # guarda o cálculo do pcap (SMART) só para análise
            metrics["pcap"] = {
                k: metrics[k] for k in ("latency_s", "jitter_s", "throughput_bps")
            }
            metrics["probe"] = probe
            # latência e jitter do SLA vêm da sonda (ida-e-volta HTTP, sem casar seq/ack)
            metrics["latency_s"] = probe["latency_s"]
            metrics["jitter_s"] = probe["jitter_s"]
            metrics["loss"] = probe["loss"]
            # throughput continua do pcap: é o fluxo D-ITG real, usado na utilização
        if alerts is None:
            alerts = run_snort_on_pcap(cap, self.cfg, self.folder / f"{label}.alerts.jsonl")
            perfil["snort"] = round(time.monotonic() - marca, 3)
        marca = time.monotonic()
        flags = self.host_flags(net, alerts)
        capacity = {
            g: (len(net.services[g].pool) - net.services[g].active)
            / len(net.services[g].pool)
            for g in net.groups
        }
        obs = self.build_observation(net, samples, flags, capacity)
        perfil["observacao"] = round(time.monotonic() - marca, 3)
        marca = time.monotonic()
        self.delivered = delivered if delivered is not None else count_from(cap, atacantes)
        perfil["contagem_ataque"] = round(time.monotonic() - marca, 3)
        perfil.update(etapas_captura)
        self.perfil_proc = perfil
        if (ROOT / "guardar_pcaps_validacao").exists():   # amostras para validar o caminho rápido (só cópia)
            self._guardar_para_validacao(cap, client_cap, net.endpoints(), atacantes, duration, label)
        if not self.timing["save_step_pcap"]:
            cap.unlink()
            client_cap.unlink()
        return obs, samples, time.monotonic() - start

    def _guardar_para_validacao(self, cap, client_cap, endpoints, atacantes, duration, label):
        """Copia as capturas desta janela para pcaps_validacao/ (até N = conteúdo do arquivo-gatilho)."""
        import json as _json
        import shutil as _shutil
        destino = ROOT / "pcaps_validacao"
        try:
            limite = int((ROOT / "guardar_pcaps_validacao").read_text().strip() or 10)
            destino.mkdir(exist_ok=True)
            n = len(list(destino.glob("*.json")))
            if n >= limite:
                return
            base = destino / f"{self.scenario['id']}-{self.variant}-{label}-{n}"
            _shutil.copy(cap, f"{base}.edge.pcapng")
            _shutil.copy(client_cap, f"{base}.clients.pcapng")
            Path(f"{base}.json").write_text(_json.dumps(dict(
                endpoints=endpoints, atacantes=list(atacantes), duration=duration)))
        except OSError:
            pass

    # --- pontos de extensão (o SmartEnvV2 sobrescreve estes três) ---
    def capture_ports(self, net):
        edge_ports = [net.links[net.edge, path].name for path in net.transit.values()]
        client_ports = [
            net.links[net.access[g], net.clients[h]].name
            for g, hosts in net.groups.items()
            for h in hosts
        ]
        return edge_ports, client_ports

    def host_flags(self, net, alerts):
        ip_to_host = {h.IP(): name for name, h in net.clients.items()}
        for group, ip in net.attacker_ips.items():
            ip_to_host[ip] = net.groups[group][0]   # alerta do atacante marca o grupo
        return alerts_to_host_flags(alerts, ip_to_host)

    def build_observation(self, net, samples, flags, capacity):
        return observe(
            net.groups,
            samples,
            flags,
            self.scenario["classes"],   # limiares já calibrados por grupo
            net.bandwidth,
            net.paths,
            capacity,
        )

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
            kinds += ["redirect:" + g for g in names if net.paths[name] != g]
            actions.extend(Action(i, k) for k in kinds)
            for kind, allowed in [
                ("bw_increase", net.bandwidth[name] < 10),
                ("bw_decrease", net.bandwidth[name] > 1),
            ]:
                if allowed:
                    actions.append(Action(i + len(names), kind))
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

        name = names[action.entity_index % len(names)]
        service = net.services[name]
        delta = 0.0
        if kind.startswith("bw_"):
            old = net.bandwidth[name]
            new = max(1.0, min(10.0, round(old + (0.3 if kind == "bw_increase" else -0.3), 1)))
            net.shape(name, new)
            restore = partial(net.shape, name, old)
            delta = new - old
        elif kind.startswith("redirect:"):
            restore = partial(net.route, name, net.paths[name])
            net.route(name, kind.split(":")[1])
        elif kind == "port_hopping":
            restore = partial(service.set_port, service.port)
            service.apply(kind)
        else:
            restore = partial(service.set_replicas, service.active)
            service.apply(kind)
        self.undo_history.append((restore, max(0.0, -delta)))
        return max(0.0, delta)

    def step(self, action):
        if self.index >= len(self.schedule):
            raise ValueError("Episódio encerrado")
        # action_timing 'immediate': a ação entra em vigor assim que o agente decide (logo depois de processar a
        # janela anterior) e a espera do ritmo vem DEPOIS — a próxima janela mede a ação já assentada (~4–5 s).
        # Padrão ('window'): espera primeiro e aplica a ação logo antes da janela, como sempre foi.
        imediata = self.timing.get("action_timing") == "immediate"
        if imediata:
            catalog = [option.catalog_entry() for option in self.valid_actions()]
            added = self.apply(action)
            t_acao = time.monotonic()
        if self.timing.get("fixed_cadence"):
            # cada janela começa sempre o mesmo tempo depois da anterior (janela + folga de processamento),
            # qualquer que tenha sido a demora do processamento e da decisão; o atraso, se houver, é gravado
            self.cadence_late_s = esperar_cadencia(
                self.window_start, self.timing["capture_window_s"] + self.timing["processing_budget_s"])
        net = self.fabric
        if not imediata:
            catalog = [option.catalog_entry() for option in self.valid_actions()]
        phase, duration = self.schedule[self.index]
        victims = set()
        if self.attack_on and phase == "durante":
            util = {
                g: self.last_obs.kpi[i][12]
                for i, g in enumerate(sorted(net.groups))
            }
            victims = self.selector.choose(util)
            net.stop_attack(set(net.groups) - victims)
            net.attack(victims, self.attack_type)
        else:
            net.stop_attack()
        self.victims = victims
        if imediata:
            antecedencia = round(time.monotonic() - t_acao, 3)   # quanto tempo a ação teve antes da janela
        else:
            added = self.apply(action)
            antecedencia = 0.0
        phase, duration = self.schedule[self.index]
        observation, samples, elapsed = self.measure(duration, str(self.index))
        score = self.reward.evaluate(
            list(samples.values()), action == IDLE, True, added
        )
        attacker_ips = {net.attacker_ips[g] for g in victims}
        truth = dict(
            attackers=sorted(attacker_ips),
            attack_type=self.attack_type if victims else None,
            victim=sorted(victims),
            source_groups=sorted(victims),
            legitimate=samples,
            attacker_metrics={
                net.attackers[g].name: {
                    "delivered_packets": self.delivered.get(net.attacker_ips[g], 0)
                }
                for g in victims
            },
            delivered_packets={
                net.attackers[g].name: self.delivered.get(net.attacker_ips[g], 0)
                for g in victims
            },
        )
        resources = dict(
            phase=phase,
            bandwidth_mbps=dict(net.bandwidth),
            paths=dict(net.paths),
            replicas={g: s.active for g, s in net.services.items()},
            ports={g: s.port for g, s in net.services.items()},
            effective=action != IDLE,
            processing_over_budget=elapsed > self.timing["processing_budget_s"],
            cadence_late_s=self.cadence_late_s,
            action_lead_s=antecedencia,
            # carga da máquina ao fim da janela (média de 1 min) e nº de núcleos: mostra depois se a
            # medição foi feita com a CPU disputada (carga > núcleos), sem mudar nada no experimento
            load1=round(os.getloadavg()[0], 2) if hasattr(os, "getloadavg") else None,
            processamento=getattr(self, "perfil_proc", None),   # tempo de cada parte do processamento da janela
            cpus=os.cpu_count(),
        )
        record = StepRecord(
            self.scenario["id"],
            self.index,
            self.seed,
            self.variant,
            observation,
            action,
            classify(action),
            score,
            truth,
            duration,
            socket.gethostname(),
            self.instance.worker_id,
            elapsed,
            resources,
            valid_actions=catalog,
        )
        self.index += 1
        return observation, score, self.index == len(self.schedule), record

