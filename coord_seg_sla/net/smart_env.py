import socket
import time
from pathlib import Path
from coord_seg_sla import ROOT
from coord_seg_sla.core.types import Action, StepRecord
from coord_seg_sla.core.interface import EntityEnv
from coord_seg_sla.core.sla import load_classes
from coord_seg_sla.core.observation import observe
from coord_seg_sla.core.reward import SmartReward
from coord_seg_sla.core.action_taxonomy import classify
from coord_seg_sla.detection.snort import run_snort_on_pcap, alerts_to_host_flags
from coord_seg_sla.experiments.scenarios import windows
from coord_seg_sla.experiments.policies import IDLE
from .smart_network.fabric import Fabric
from .smart_network.capture import capture
from .smart_network.kpis import read_kpis


class SmartEnv(EntityEnv):
    def __init__(self, instance, scenario, timing, cfg, folder, variant):
        self.instance, self.scenario, self.timing = instance, scenario, timing
        self.cfg, self.folder, self.variant = cfg, Path(folder), variant
        self.classes = load_classes()
        self.fabric = None

    def close(self):
        if self.fabric:
            self.fabric.__exit__(None, None, None)
            self.fabric = None

    def reset(self, seed):
        self.close()
        self.seed, self.index = seed, 0
        self.reward = SmartReward()
        self.schedule = list(
            windows(self.scenario["phases"], self.timing["capture_window_s"])
        )
        topology = ROOT / "configs/smart_topologies" / self.scenario["topology"]
        fabric = Fabric(self.instance, topology, self.scenario["reserve"])
        self.fabric = fabric.__enter__()
        try:
            return self.measure(self.timing["capture_window_s"], "initial")[0]
        except BaseException:
            self.close()
            raise

    def measure(self, duration, label):
        net = self.fabric
        cap = self.folder / f"{label}.pcapng"
        client_cap = self.folder / f"{label}.clients.pcapng"
        edge_ports = [net.links[net.edge, path].name for path in net.transit.values()]
        client_ports = [
            net.links[net.access[g], net.clients[h]].name
            for g, hosts in net.groups.items()
            for h in hosts
        ]
        with capture(cap, edge_ports), capture(client_cap, client_ports):
            probes = net.sample(duration)
        start = time.monotonic()
        samples = read_kpis(cap, client_cap, net.endpoints(), duration)
        for name, metrics in samples.items():
            metrics["probe"] = probes[name]
        alerts = run_snort_on_pcap(cap, self.cfg, self.folder / f"{label}.alerts.jsonl")
        flags = alerts_to_host_flags(
            alerts, {h.IP(): name for name, h in net.clients.items()}
        )
        obs = observe(
            net.groups,
            samples,
            flags,
            self.classes,
            self.scenario["classes"],
            net.bandwidth,
            net.paths,
        )
        if not self.timing["save_step_pcap"]:
            cap.unlink()
            client_cap.unlink()
        return obs, samples, time.monotonic() - start

    def valid_actions(self):
        net = self.fabric
        names = list(net.groups)
        actions = [IDLE]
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
        added = 0.0
        kind = action.action_type
        if action.entity_index is not None:
            name = names[action.entity_index % len(names)]
            if kind.startswith("bw_"):
                old = net.bandwidth[name]
                new = max(
                    1.0,
                    min(10.0, round(old + (0.3 if kind == "bw_increase" else -0.3), 1)),
                )
                net.shape(name, new)
                added = max(0.0, new - old)
            elif kind.startswith("redirect:"):
                net.route(name, kind.split(":")[1])
            else:
                net.services[name].apply(kind)
        return added

    def step(self, action):
        if self.index >= len(self.schedule):
            raise ValueError("Episódio encerrado")
        net = self.fabric
        added = self.apply(action)
        phase, duration = self.schedule[self.index]
        observation, samples, elapsed = self.measure(duration, str(self.index))
        score = self.reward.evaluate(
            list(samples.values()), action == IDLE, True, added
        )
        truth = dict(
            attackers=[],
            attack_type=None,
            victim=None,
            legitimate=samples,
            attacker_metrics={},
        )
        resources = dict(
            phase=phase,
            bandwidth_mbps=dict(net.bandwidth),
            paths=dict(net.paths),
            replicas={g: s.active for g, s in net.services.items()},
            ports={g: s.port for g, s in net.services.items()},
            effective=action != IDLE,
            processing_over_budget=elapsed > self.timing["processing_budget_s"],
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
        )
        self.index += 1
        return observation, score, self.index == len(self.schedule), record
