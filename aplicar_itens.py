"""Aplica os 3 itens (priorização por RAM, repetições=3, seed de timing do ataque).

Base-independente: faz substituição exata de trechos; se algum não casar (repo
divergente), PARA e diz qual, sem corromper. Rode na raiz do repo:
    python aplicar_itens.py
Depois:
    PYTHONPATH=. python -m pytest -m "not vm" -q
    git add -A && git commit -m "coleta: priorizacao por RAM, 9 execucoes/cenario, seed de timing do ataque"
"""
from pathlib import Path

EDITS = [
 # ---------- Item 1: ordem de reivindicação por tamanho ----------
 ("scripts/queue_v2.py",
  '''def claim(state, worker, budget, base, per_host, safety):
    """Devolve (resultado, índice): 'ok' | 'wait' (há trabalho, mas nada cabe agora) | 'none'."""
    pool = [(int(i), j) for i, j in state["jobs"].items()
            if j["state"] == "pending"
            or (j["state"] == "failed" and j["by"] == worker and j["tries"] < MAX_TRIES)]
    if not pool:
        return "none", None
    fits = [(reserve(j, base, per_host, safety), -i, i, j) for i, j in pool
            if reserve(j, base, per_host, safety) <= budget]
    if not fits:
        return "wait", None
    _, _, index, job = max(fits, key=lambda f: (f[0], f[1]))
    job.update(state="claimed", by=worker, tries=job["tries"] + 1)
    return "ok", index''',
  '''def claim(state, worker, budget, base, per_host, safety, prefer="large"):
    """Devolve (resultado, índice): 'ok' | 'wait' (há trabalho, mas nada cabe agora) | 'none'.

    `prefer`: 'large' (padrão) devolve o MAIOR job que cabe — mantém máquinas grandes
    em cenários grandes; 'small' devolve o MENOR que cabe — para máquinas de pouca RAM
    chewarem os cenários pequenos sem disputar os médios/grandes. Desempate: menor índice.
    """
    pool = [(int(i), j) for i, j in state["jobs"].items()
            if j["state"] == "pending"
            or (j["state"] == "failed" and j["by"] == worker and j["tries"] < MAX_TRIES)]
    if not pool:
        return "none", None
    fits = [(reserve(j, base, per_host, safety), i, j) for i, j in pool
            if reserve(j, base, per_host, safety) <= budget]
    if not fits:
        return "wait", None
    if prefer == "small":
        _, index, job = min(fits, key=lambda f: (f[0], f[1]))   # menor reserva; desempate menor índice
    else:
        _, index, job = max(fits, key=lambda f: (f[0], -f[1]))  # maior reserva; desempate menor índice
    job.update(state="claimed", by=worker, tries=job["tries"] + 1)
    return "ok", index'''),

 ("scripts/queue_v2.py",
  '''    parser.add_argument("--safety", type=int, default=200)
    args = parser.parse_args(argv)''',
  '''    parser.add_argument("--safety", type=int, default=200)
    parser.add_argument("--prefer", choices=("large", "small"), default="large",
                        help="large: maior job que cabe; small: menor que cabe (máquinas de pouca RAM)")
    args = parser.parse_args(argv)'''),

 ("scripts/queue_v2.py",
  '''            result, index = claim(state, args.worker, args.budget, args.base, args.per_host, args.safety)''',
  '''            result, index = claim(state, args.worker, args.budget, args.base, args.per_host,
                                   args.safety, args.prefer)'''),

 # ---------- Item 1/2: schedule.py ----------
 ("scripts/schedule.py",
  '''    parser.add_argument("--repetitions", type=int, default=1)''',
  '''    parser.add_argument("--repetitions", type=int, default=3,
                        help="repetições por cenário: produz 00×R, A0×R, AD×R (padrão 3 = 9 execuções)")'''),

 ("scripts/schedule.py",
  '''    parser.add_argument("--safety", type=int, default=200, help="MB de folga por job")''',
  '''    parser.add_argument("--safety", type=int, default=200, help="MB de folga por job")
    parser.add_argument("--claim-order", choices=("large", "small"), default="large",
                        help="large: pega o maior job que cabe; small: o menor (use nas máquinas de pouca RAM, ex. a de 3.5GB)")'''),

 ("scripts/schedule.py",
  '''    cost = ["--base", args.ram_base, "--per-host", args.ram_per_host, "--safety", args.safety]''',
  '''    cost = ["--base", args.ram_base, "--per-host", args.ram_per_host, "--safety", args.safety,
            "--prefer", getattr(args, "claim_order", "large")]'''),

 # ---------- Item 2: run_simulation.py ----------
 ("scripts/run_simulation.py",
  '''    parser.add_argument("--repetitions", type=int, default=1)''',
  '''    parser.add_argument("--repetitions", type=int, default=3)'''),

 # ---------- Item 3: jitter_phases em scenarios.py ----------
 ("coord_seg_sla/experiments/scenarios.py",
  '''    for name, remaining in zip(("antes", "durante", "depois"), phases):
        while remaining > 1e-9:
            length = min(remaining, seconds)
            yield name, length
            remaining -= length''',
  '''    for name, remaining in zip(("antes", "durante", "depois"), phases):
        while remaining > 1e-9:
            length = min(remaining, seconds)
            yield name, length
            remaining -= length


def jitter_phases(phases, seconds, rng):
    """Varia o INÍCIO do ataque entre repetições, sem mudar a duração nem a potência.

    Desloca uma folga δ entre 'antes' e 'depois' (mantém 'durante' e a soma totais
    constantes), então o ataque começa um pouco antes/depois a cada repetição. δ fica
    limitado a uma janela de captura e nunca deixa 'antes'/'depois' negativos. É
    determinístico dado `rng` — a rede e a potência do ataque não mudam.
    """
    antes, durante, depois = phases
    span = min(seconds, antes, depois)
    if span <= 0:
        return [antes, durante, depois]
    delta = rng.uniform(-span, span)
    return [antes + delta, durante, depois - delta]'''),

 # ---------- Item 3: smart_env_base.py ----------
 ("coord_seg_sla/net/smart_env_base.py",
  '''from coord_seg_sla.experiments.scenarios import windows''',
  '''from coord_seg_sla.experiments.scenarios import windows, jitter_phases'''),

 ("coord_seg_sla/net/smart_env_base.py",
  '''    def reset(self, seed):
        self.close()
        self.seed, self.index = seed, 0
        self.reward = SmartReward()''',
  '''    def reset(self, seed, realization=None):
        # `seed` define a REDE/cenário (fixa entre repetições); `realization` varia a
        # realização estocástica (início/timing do ataque, escolha de alvos) por repetição.
        # Sem realization, cai no seed do cenário (comportamento antigo).
        realization = seed if realization is None else realization
        self.close()
        self.seed, self.index = seed, 0
        self.reward = SmartReward()'''),

 ("coord_seg_sla/net/smart_env_base.py",
  '''        self.schedule = list(
            windows(self.scenario["phases"], self.timing["capture_window_s"])
        )''',
  '''        phases = jitter_phases(
            self.scenario["phases"], self.timing["capture_window_s"],
            Random(derive_seed(realization, "timing")),
        )
        self.schedule = list(windows(phases, self.timing["capture_window_s"]))'''),

 ("coord_seg_sla/net/smart_env_base.py",
  '''                    Random(derive_seed(seed, "attack")),''',
  '''                    Random(derive_seed(realization, "attack")),'''),

 # ---------- Item 3: collector.py ----------
 ("coord_seg_sla/experiments/collector.py",
  '''        seed = scenario["seed"]
        policy = Policy(
            name, env.valid_actions, derive_seed(seed, repetition, "policy")
        )

        def episode():
            observation = env.reset(seed)''',
  '''        seed = scenario["seed"]
        realization = derive_seed(seed, repetition, "realization")
        policy = Policy(
            name, env.valid_actions, derive_seed(seed, repetition, "policy")
        )

        def episode():
            observation = env.reset(seed, realization)'''),

 # ---------- testes: ajustar o fake do runner ----------
 ("tests/test_simulation.py",
  '''        def reset(self, seed):
            size = len(groups)''',
  '''        def reset(self, seed, realization=None):
            size = len(groups)'''),

 ("tests/test_simulation.py",
  '''    monkeypatch.setattr(sys, "argv", ["runner", "--cfg", "teste", "--output", str(tmp_path)])''',
  '''    monkeypatch.setattr(sys, "argv",
                        ["runner", "--cfg", "teste", "--output", str(tmp_path), "--repetitions", "1"])'''),
]

NEW_TEST = ("tests/test_realization_seed.py",
'''"""Seed de realização: varia o início/timing do ataque entre repetições sem mudar rede/potência."""

from random import Random

from coord_seg_sla.experiments.scenarios import jitter_phases


def test_jitter_phases_preserva_soma_e_duracao_do_ataque():
    phases, sec = [5.0, 10.0, 5.0], 2.5
    out = jitter_phases(phases, sec, Random(1))
    assert abs(sum(out) - sum(phases)) < 1e-9     # duração total constante
    assert out[1] == phases[1]                    # 'durante' (duração do ataque) intacta
    assert out[0] >= 0 and out[2] >= 0            # fases não-negativas
    assert jitter_phases(phases, sec, Random(1)) == out        # determinístico pela seed
    assert jitter_phases(phases, sec, Random(2)) != out        # varia entre repetições


def test_jitter_phases_sem_folga_nao_mexe():
    assert jitter_phases([0.0, 10.0, 5.0], 2.5, Random(1)) == [0.0, 10.0, 5.0]  # antes=0 -> span=0
''')

CLAIM_TEST = '''


def test_claim_prefer_small_pega_o_menor_que_cabe():
    # máquina de pouca RAM: pede os MENORES cenários primeiro (não disputa os grandes)
    state = queue_v2.init_state(COSTS)
    assert queue_v2.claim(state, "A", 10 ** 6, prefer="small", **PARAMS) == ("ok", 0)  # 10
    assert queue_v2.claim(state, "A", 10 ** 6, prefer="small", **PARAMS) == ("ok", 3)  # 20
    assert queue_v2.claim(state, "A", 10 ** 6, prefer="small", **PARAMS) == ("ok", 1)  # 40
    assert queue_v2.claim(state, "A", 10 ** 6, prefer="small", **PARAMS) == ("ok", 2)  # 70 (empate: menor índice)
    assert queue_v2.claim(state, "A", 10 ** 6, prefer="small", **PARAMS) == ("ok", 4)  # 70
    state = queue_v2.init_state(COSTS)
    assert queue_v2.claim(state, "B", 10 ** 6, **PARAMS) == ("ok", 2)                  # 'large' (padrão): maior, menor índice
'''


def main():
    for path, old, new in EDITS:
        p = Path(path)
        text = p.read_text(encoding="utf8")
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"ABORTADO: trecho {'não encontrado' if n == 0 else f'ambíguo ({n}x)'} em {path}\n"
                             f"(repo divergente — me avise que eu mando o trecho desse arquivo à mão)")
        p.write_text(text.replace(old, new), encoding="utf8")
        print("  editado", path)

    # novo arquivo de teste
    Path(NEW_TEST[0]).write_text(NEW_TEST[1], encoding="utf8")
    print("  criado", NEW_TEST[0])

    # append do teste de claim (idempotente)
    tq = Path("tests/test_queue_v2.py")
    if "test_claim_prefer_small_pega_o_menor_que_cabe" not in tq.read_text(encoding="utf8"):
        with tq.open("a", encoding="utf8") as f:
            f.write(CLAIM_TEST)
        print("  teste de claim anexado em tests/test_queue_v2.py")
    print("OK — rode os testes e comite.")


if __name__ == "__main__":
    main()
