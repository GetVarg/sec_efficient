import json
import socket
import subprocess
import time
from random import Random
from statistics import median
from coord_seg_sla import ROOT
from coord_seg_sla.core.logging import STEP_SCHEMA, atomic_folder, digest, write_steps
from coord_seg_sla.core.seeding import derive_seed
from coord_seg_sla.core.percentiles import sla_value
from coord_seg_sla.detection.snort import GRAPH_DETECTOR
from .policies import Policy
from .scenarios import thresholds_for


def _assignments(scenario, baselines):
    rng = Random(derive_seed(scenario["seed"], "sla"))
    return {
        group: thresholds_for(scenario["class_names"][group], base, scenario["factor_ranges"], rng)
        for group, base in sorted(baselines.items())
    }


def calibrate_clean(scenario, records):
    """Mede as medianas do 00 e atualiza as margens antes da publicação."""
    groups = sorted(scenario["class_names"])
    baselines = {
        group: {
            metric: median(
                r.observation.kpi[i][column] if metric == "loss" else
                sla_value(r.observation.sla_percentiles[group], metric)
                for r in records
            )
            for metric, column in (("latency_s", 2), ("jitter_s", 6), ("loss", 27))
        }
        for i, group in enumerate(groups)
    }
    classes = _assignments(scenario, baselines)
    for record in records:
        obs = record.observation
        for i, group in enumerate(groups):
            limits = classes[group]
            obs.sla[i][1:] = [
                limits["tolerable_latency_s"] - sla_value(obs.sla_percentiles[group], "latency_s"),
                limits["tolerable_jitter_s"] - sla_value(obs.sla_percentiles[group], "jitter_s"),
                limits["tolerable_loss"] - obs.kpi[i][27],
            ]
    return dict(scenario, baselines=baselines, classes=classes, sla_percentile=95)


def clean_reference(root, instance, scenario, timing, cfg, repetition):
    """Recupera os mesmos limiares inclusive ao retomar um quarteto incompleto."""
    import fcntl

    # Duas coletas avulsas em workers distintos podem pedir o mesmo 00.
    locks = root / ".locks"
    locks.mkdir(parents=True, exist_ok=True)
    with (locks / f"{scenario['id']}-r{repetition}").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        folder = collect(root, instance, scenario, timing, cfg, "nothing", repetition)
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    return folder, manifest["scenario"]


def collect(root, instance, scenario, timing, cfg, name, repetition=0, *, attack=False, agent=None):
    from coord_seg_sla.net.smart_env_base import SmartEnv

    if scenario.get("schema", 1) == 2:   # dataset v2: ambiente próprio (o v1 segue intocado)
        from coord_seg_sla.net.smart_env_graph import SmartEnvV2 as SmartEnv

    idle = name == "nothing"
    variant = ("A" if attack else "0") + ("0" if idle else "D")
    run = f"{scenario['id']}-{variant}-{name}-r{repetition}"
    existing = list(root.glob(f"w*/{run}/pronto"))
    if existing:
        return existing[0]  # já concluído (em qualquer worker): retoma sem refazer
    destination = root / f"w{instance.worker_id}" / run / "pronto"
    inicio = time.monotonic()
    with atomic_folder(destination) as stage:
        if variant == "00" and "class_names" in scenario:
            # A política inativa só precisa do formato da observação antes da medição.
            zeros = {g: dict(latency_s=0, jitter_s=0) for g in scenario["class_names"]}
            scenario = dict(scenario, classes=_assignments(scenario, zeros))
        env = SmartEnv(instance, scenario, timing, cfg, stage, variant)
        if agent is not None and hasattr(agent, "ligar"):
            agent.ligar(env)   # agentes de diagnóstico (oráculo) leem o ambiente; o DT não usa
        seed = scenario["seed"]
        realization = derive_seed(seed, repetition, "realization")
        policy = None if agent is not None else Policy(
            name, env.valid_actions, derive_seed(seed, repetition, "policy")
        )

        def _resources():
            net = env.fabric
            return dict(bandwidth_mbps=dict(net.bandwidth), paths=dict(net.paths),
                        replicas={g: s.active for g, s in net.services.items()})

        def episode():
            observation = env.reset(seed, realization)
            done = False
            while not done:
                if agent is not None:
                    action = agent.choose(observation, _resources(), list(env.valid_actions()))
                else:
                    action = policy.choose(observation)
                observation, _, done, record = env.step(action)
                if policy is not None:   # de onde veio a ação: 'random' é sorteio puro; as regras olham o estado
                    record.resources["policy_mode"] = policy.last_mode
                yield record

        try:
            records = episode()
            if variant == "00" and "class_names" in scenario:
                records = list(records)
                scenario = calibrate_clean(scenario, records)
            write_steps(stage / "steps.csv", records, schema=STEP_SCHEMA)
        finally:
            env.close()
        head = subprocess.run(
            ["git", "-c", f"safe.directory={ROOT}", "rev-parse", "--verify", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        metadata = dict(
            schema=STEP_SCHEMA,
            run=run,
            scenario=scenario,
            policy=name,
            variant=variant,
            machine=socket.gethostname(),
            worker=instance.worker_id,
            repetition=repetition,
            timing=timing,
            commit=head.stdout.strip() or None,
            sha256=digest(stage / "steps.csv"),
            # quanto tempo cada etapa levou (montagem, desmontagem, run inteiro): só registro
            tempos=dict(getattr(env, "tempos", None) or {}, run_total=round(time.monotonic() - inicio, 1)),
        )
        if scenario.get("schema") == 2:
            metadata["detector"] = GRAPH_DETECTOR
        (stage / "manifest.json").write_text(
            json.dumps(metadata, indent=2), encoding="utf8"
        )
    return destination
