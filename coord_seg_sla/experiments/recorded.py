"""Incorpora episódios já capturados com ações e resultados medidos."""

import json
import time
from coord_seg_sla.core.action_taxonomy import classify
from coord_seg_sla.core.logging import atomic_folder, digest, write_steps
from coord_seg_sla.core.observation_base import observe
from coord_seg_sla.core.reward import SmartReward
from coord_seg_sla.core.types import Action, StepRecord
from coord_seg_sla.detection.snort import run_snort_on_pcap, alerts_to_host_flags
from coord_seg_sla.net.smart_network.kpis import read_kpis
from coord_seg_sla.net.smart_actions import translate


def import_episode(description, cfg, destination):
    meta = json.loads(description.read_text(encoding="utf8"))
    scenario, groups = meta["scenario"], meta["groups"]
    if meta["variant"] not in {"AD", "A0", "00"}:
        raise ValueError("Variante inválida")
    folder = description.parent
    inverse = {pair[0]: host for host, pair in meta["endpoints"].items()}
    reward = SmartReward()
    # Descrições antigas trazem apenas o nome da classe do SLA absoluto.
    legacy_limits = {"critico": (0.003, 0.001), "padrao": (0.006, 0.01),
                     "melhor_esforco": (0.012, 0.05)}
    for group, assignment in scenario["classes"].items():
        if isinstance(assignment, str):
            delay, loss = legacy_limits[assignment]
            scenario["classes"][group] = dict(
                sla_class=assignment, tolerable_latency_s=delay,
                tolerable_jitter_s=delay, tolerable_loss=loss,
            )
    with atomic_folder(destination / "pronto") as stage:

        def rows():
            for index, step in enumerate(meta["steps"]):
                duration = step["duration_s"]
                if duration <= 0:
                    raise ValueError("Janela inválida")
                start = time.monotonic()
                edge = folder / step["edge_pcap"]
                kpis = read_kpis(
                    edge, folder / step["client_pcap"], meta["endpoints"], duration
                )
                alerts = run_snort_on_pcap(edge, cfg, stage / f"{index}.alerts.jsonl")
                flags = alerts_to_host_flags(alerts, inverse)
                resources = step["resources"]
                # O PCAP fornece KPIs agregados, sem amostras por transação.
                samples = {host: {"probe": {"transactions": []}, **values}
                           for host, values in kpis.items()}
                obs = observe(
                    groups,
                    samples,
                    flags,
                    scenario["classes"],
                    resources["bandwidth_mbps"],
                    resources["paths"],
                )
                truth = dict(step["ground_truth"])
                sources = set(truth["attackers"])
                if sources - set(kpis):
                    raise ValueError("Origem rotulada ausente da topologia")
                if meta["variant"].startswith("0") and sources:
                    raise ValueError(
                        "Origens de ataque rotuladas na variante de controle"
                    )
                truth["legitimate"] = {
                    h: m for h, m in kpis.items() if h not in sources
                }
                truth["attacker_metrics"] = {
                    h: dict(kpis[h], delivered_packets=truth["delivered_packets"][h])
                    for h in sources
                }
                truth["source_groups"] = [
                    g for g, hosts in groups.items() if sources.intersection(hosts)
                ]
                raw_action = step["action"]
                if isinstance(raw_action, str):
                    links = meta.get(
                        "controlled_links", [(g, "s0") for g in sorted(groups)]
                    )
                    action = translate(raw_action, groups, links)
                else:
                    action = Action(**raw_action)
                category = classify(action, truth.get("attacker_path", []))
                if meta["variant"].endswith("0") and category != "nada":
                    raise ValueError("Ação incompatível com o controle")
                score = reward.evaluate(
                    list(truth["legitimate"].values()),
                    category == "nada",
                    resources["effective"],
                    resources.get("bandwidth_added_mbps", 0.0),
                    resources.get("path_added", 0.0),
                )
                yield StepRecord(
                    scenario["id"],
                    index,
                    scenario["seed"],
                    meta["variant"],
                    obs,
                    action,
                    category,
                    score,
                    truth,
                    duration,
                    meta["machine"],
                    meta["worker"],
                    time.monotonic() - start,
                    resources,
                )

        write_steps(stage / "steps.csv", rows())
        fields = (
            "scenario",
            "machine",
            "worker",
            "variant",
            "policy",
            "repetition",
            "timing",
            "commit",
        )
        manifest = {k: meta[k] for k in fields}
        manifest.update(
            run=f"{scenario['id']}-{meta['variant']}-{meta['policy']}-r{meta['repetition']}",
            sha256=digest(stage / "steps.csv"),
            source="captura_preexistente",
        )
        (stage / "manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf8"
        )
