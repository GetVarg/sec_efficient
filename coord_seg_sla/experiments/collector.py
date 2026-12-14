import json
import socket
import subprocess
from coord_seg_sla import ROOT
from coord_seg_sla.core.logging import atomic_folder, digest, write_steps
from coord_seg_sla.core.seeding import derive_seed
from .policies import Policy


def collect(root, instance, scenario, timing, cfg, name, repetition=0, model=None, attack=False):
    from coord_seg_sla.net.smart_env import SmartEnv

    idle = name == "nothing"
    variant = ("A" if attack else "0") + ("0" if idle else "D")
    run = f"{scenario['id']}-{variant}-{name}-r{repetition}"
    existing = list(root.glob(f"w*/{run}/pronto"))
    if existing:
        return existing[0]  # já concluído (em qualquer worker): retoma sem refazer
    destination = root / f"w{instance.worker_id}" / run / "pronto"
    with atomic_folder(destination) as stage:
        env = SmartEnv(instance, scenario, timing, cfg, stage, variant)
        seed = scenario["seed"]
        policy = Policy(
            name, env.valid_actions, derive_seed(seed, repetition, "policy"), model
        )

        def episode():
            observation = env.reset(seed)
            done = False
            while not done:
                action = policy.choose(observation)
                observation, _, done, record = env.step(action)
                yield record

        try:
            write_steps(stage / "steps.csv", episode())
        finally:
            env.close()
        head = subprocess.run(
            ["git", "-c", f"safe.directory={ROOT}", "rev-parse", "--verify", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        metadata = dict(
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
        )
        (stage / "manifest.json").write_text(
            json.dumps(metadata, indent=2), encoding="utf8"
        )
    return destination
