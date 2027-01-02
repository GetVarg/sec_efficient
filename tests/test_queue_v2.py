"""Fila compartilhada de cenários: regras de reserva, concorrência e o laço do escalonador."""

import argparse
import contextlib
import io
import threading
from pathlib import Path

import pytest

from scripts import queue_v2, schedule

COSTS = {0: 10, 1: 40, 2: 70, 3: 20, 4: 70}
PARAMS = dict(base=250, per_host=21.0, safety=200)


def test_claim_pega_o_maior_que_cabe_e_distingue_espera_de_fim():
    state = queue_v2.init_state(COSTS)
    big = queue_v2.reserve({"hosts": 70}, **PARAMS)
    assert queue_v2.claim(state, "A", big, **PARAMS) == ("ok", 2)          # empate (70): menor índice
    assert queue_v2.claim(state, "B", big - 1, **PARAMS) == ("ok", 1)      # 4 (70) não cabe: o 40 cabe
    small = queue_v2.reserve({"hosts": 10}, **PARAMS)
    assert queue_v2.claim(state, "B", small, **PARAMS) == ("ok", 0)
    assert queue_v2.claim(state, "B", small, **PARAMS) == ("wait", None)   # sobra o 20 e o 70, nada cabe
    assert queue_v2.claim(state, "B", 10 ** 6, **PARAMS) == ("ok", 4)
    assert queue_v2.claim(state, "B", 10 ** 6, **PARAMS) == ("ok", 3)
    assert queue_v2.claim(state, "B", 10 ** 6, **PARAMS) == ("none", None)


def test_concluidos_na_criacao_e_falha_so_retoma_na_mesma_maquina():
    state = queue_v2.init_state(COSTS, done={0, 1})
    assert queue_v2.counts(state) == {"done": 2, "pending": 3}
    _, index = queue_v2.claim(state, "A", 10 ** 6, **PARAMS)
    queue_v2.finish(state, index, ok=False)
    # outra máquina não pode refazer (regeraria o 00 e recalibraria o SLA)
    seen = {queue_v2.claim(state, "B", 10 ** 6, **PARAMS)[1] for _ in range(4)}
    assert index not in seen
    # a mesma máquina retoma, até o limite de tentativas
    assert queue_v2.claim(state, "A", 10 ** 6, **PARAMS) == ("ok", index)
    queue_v2.finish(state, index, ok=False)
    assert queue_v2.claim(state, "A", 10 ** 6, **PARAMS) == ("none", None)


def test_release_devolve_reservas_da_propria_maquina():
    state = queue_v2.init_state(COSTS)
    _, a = queue_v2.claim(state, "A", 10 ** 6, **PARAMS)
    _, b = queue_v2.claim(state, "B", 10 ** 6, **PARAMS)
    assert queue_v2.release(state, "A") == 1
    assert state["jobs"][str(a)]["state"] == "failed" and state["jobs"][str(b)]["state"] == "claimed"
    assert queue_v2.claim(state, "A", 10 ** 6, **PARAMS)[1] == a


def test_claims_concorrentes_nao_duplicam(tmp_path):
    with queue_v2.locked(tmp_path / "queue.json") as state:
        state.update(queue_v2.init_state({i: 10 for i in range(40)}))
    got, lock = [], threading.Lock()

    def worker(name):
        while True:
            with queue_v2.locked(tmp_path / "queue.json") as state:
                result, index = queue_v2.claim(state, name, 100000, **PARAMS)
            if result != "ok":
                return
            with lock:
                got.append(index)

    threads = [threading.Thread(target=worker, args=(f"m{i}",)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(got) == list(range(40))


class Fast:
    returncode = 0

    def __init__(self, ok=True):
        self.returncode = 0 if ok else 1
        self.polls = 0

    def poll(self):
        self.polls += 1
        return self.returncode if self.polls > 1 else None


def test_laco_do_escalonador_em_modo_fila(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "scripts").mkdir()
    with queue_v2.locked(repo / "queue_v2" / "queue.json") as state:
        state.update(queue_v2.init_state({i: 10 for i in range(6)}))
    scenarios = [{"topology": {f"h{k}": {} for k in range(10)}}] * 6
    started = []
    monkeypatch.setattr(schedule, "start_job", lambda a, i, n, w: started.append(i) or Fast(ok=i != 3))
    monkeypatch.setattr(schedule, "_cleanup_interfaces", lambda w: None)
    monkeypatch.setattr(schedule, "_matar_orfaos", lambda: None)
    monkeypatch.setattr(schedule, "mem_available_mb", lambda: 10 ** 6)
    monkeypatch.setattr(schedule.RemoteQueue, "call", lambda self, *w: queue_v2_call(repo, *w))
    args = argparse.Namespace(queue=f"local:{repo}", worker_name="teste", ram_base=250, ram_per_host=21.0,
                              safety=200, id_base=0, max_slots=2, poll=0.0, budget_frac=0.8,
                              scenarios=Path("x"), timing=Path("y"), cfg="c", output=Path("o"), repetitions=1)
    failures = schedule.run_queue(args, scenarios, total=10 ** 6, budget=10 ** 6)
    assert sorted(started) == [0, 1, 2, 3, 3, 4, 5] and failures == 2   # o 3 falha e é retomado 1 vez
    with queue_v2.locked(repo / "queue_v2" / "queue.json") as state:
        assert queue_v2.counts(state) == {"done": 5, "failed": 1}


def queue_v2_call(repo, *words):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        queue_v2.main([str(w) for w in words] + ["--dir", str(repo / "queue_v2")])
    return out.getvalue().strip()


def test_cliente_roda_como_usuario_original_e_monta_o_ssh(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return type("R", (), dict(returncode=0, stdout="ok 7\n", stderr=""))()

    monkeypatch.setattr(schedule.subprocess, "run", fake_run)
    monkeypatch.setattr(schedule.os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", "pedro")
    out = schedule.RemoteQueue("pedro@192.168.0.35:/home/pedro/coord seg v2").call("claim", "--worker", "w 1")
    cmd = calls[0][0]
    assert out == "ok 7" and cmd[:3] == ["sudo", "-u", "pedro"] and cmd[3] == "ssh"
    assert "BatchMode=yes" in cmd and "pedro@192.168.0.35" in cmd
    assert cmd[-1] == ("cd '/home/pedro/coord seg v2' && .venv/bin/python -m scripts.queue_v2 "
                       "claim --worker 'w 1' --dir queue_v2")
    monkeypatch.setattr(schedule.os, "geteuid", lambda: 1000)
    schedule.RemoteQueue("local:/r").call("status")
    assert calls[1][0][0] != "sudo" and calls[1][1]["cwd"] == "/r"


def test_extend_acrescenta_sem_zerar(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = Path(__file__).resolve().parents[1] / "configs" / "scenarios_v2.yaml"
    queue_v2.main(["init", "--scenarios", str(cfg), "--first", "24"])
    queue_v2.main(["claim", "--worker", "w", "--budget", "100000"])
    queue_v2.main(["extend", "--scenarios", str(cfg), "--first", "36"])
    jobs = __import__("json").loads((tmp_path / "queue_v2" / "queue.json").read_text())["jobs"]
    assert len(jobs) == 36 and sum(j["state"] == "claimed" for j in jobs.values()) == 1
    assert all(jobs[str(i)]["state"] == "pending" for i in range(24, 36))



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


def test_fila_separada_por_pasta(monkeypatch):
    calls = []
    monkeypatch.setattr(schedule.subprocess, "run",
                        lambda cmd, **kw: calls.append(cmd) or type("R", (), dict(returncode=0, stdout="", stderr=""))())
    monkeypatch.setattr(schedule.os, "geteuid", lambda: 1000)
    schedule.RemoteQueue("pedro@h:/repo", "queue_v3").call("status")
    assert calls[0][-1].endswith("scripts.queue_v2 status --dir queue_v3")


def test_start_job_repassa_gemeos(monkeypatch):
    cmds = []
    monkeypatch.setattr(schedule.subprocess, "Popen", lambda cmd: cmds.append(cmd))
    base = dict(scenarios=Path("s"), timing=Path("t"), cfg="c", output=Path("runs_v3"), repetitions=3)
    schedule.start_job(argparse.Namespace(**base, gemeos_frac=0.05), 7, 500, 1)
    schedule.start_job(argparse.Namespace(**base, gemeos_frac=0.0), 7, 500, 1)
    assert cmds[0][-2:] == ["--gemeos-frac", "0.05"] and "--gemeos-frac" not in cmds[1]


def test_gemeos_iniciais_nos_primeiros_cenarios(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    with queue_v2.locked(repo / "queue_v2" / "queue.json") as state:
        state.update(queue_v2.init_state({i: 10 for i in range(5)}))
    fracs = []
    monkeypatch.setattr(schedule, "start_job", lambda a, i, n, w: fracs.append(a.gemeos_frac) or Fast())
    monkeypatch.setattr(schedule, "_cleanup_interfaces", lambda w: None)
    monkeypatch.setattr(schedule, "_matar_orfaos", lambda: None)
    monkeypatch.setattr(schedule, "mem_available_mb", lambda: 10 ** 6)
    monkeypatch.setattr(schedule.RemoteQueue, "call", lambda self, *w: queue_v2_call(repo, *w))
    feito = tmp_path / "runs_v3_gemeos" / "w0" / "s9-A0-nothing-r0" / "pronto"
    feito.mkdir(parents=True)                                   # 1 gêmeo já feito antes de reiniciar
    args = argparse.Namespace(queue=f"local:{repo}", worker_name="t", ram_base=250, ram_per_host=21.0,
                              safety=200, id_base=0, max_slots=1, poll=0.0, budget_frac=0.8,
                              scenarios=Path("x"), timing=Path("y"), cfg="c", output=tmp_path / "runs_v3",
                              repetitions=3, gemeos_frac=0.05, gemeos_iniciais=3)
    schedule.run_queue(args, [{"topology": {"h": {}}}] * 5, total=10 ** 6, budget=10 ** 6)
    assert fracs == [1.0, 1.0, 0.05, 0.05, 0.05]


def test_orfaos_so_pega_filhos_do_init_antigos_da_simulacao():
    ps = """ 563225       1   1700 /home/p/.venv/bin/python /home/p/coord_seg_sla/net/probe.py server 10.254.0.1
 2169700 2168270     90 ITGSend -a 10.254.0.1 -T UDP -C 1519
 3868313       1   3643 ITGSend -a 10.254.0.4 -T UDP -C 1280
     914       1 186000 ovs-vswitchd unix:/var/run/openvswitch/db.sock
 777777       1     30 ITGSend -a 10.254.0.9
 888888       1    900 hping3 --flood 10.254.0.2
 999999       1    900 /usr/bin/python3 meu_script.py"""
    assert schedule.orfaos(ps) == [563225, 3868313, 888888]


def test_reabrir_devolve_concluidos_so_para_a_maquina_que_os_fez(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    with queue_v2.locked(repo / "queue_v2" / "queue.json") as state:
        state.update(queue_v2.init_state({0: 10, 1: 10, 2: 10}))
        _, a = queue_v2.claim(state, "A", 10 ** 6, **PARAMS)
        queue_v2.finish(state, a, ok=True)
        _, b = queue_v2.claim(state, "B", 10 ** 6, **PARAMS)
        queue_v2.finish(state, b, ok=True)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        queue_v2.main(["reabrir", "--dir", str(repo / "queue_v2")])
    assert "reabertos 2" in out.getvalue()
    with queue_v2.locked(repo / "queue_v2" / "queue.json") as state:
        assert queue_v2.counts(state) == {"failed": 2, "pending": 1}
        pegos_b = {queue_v2.claim(state, "B", 10 ** 6, **PARAMS)[1] for _ in range(3)}
        assert a not in pegos_b and b in pegos_b             # o de A só volta para A


def test_restringir_deixa_so_o_treino_na_fila(tmp_path, monkeypatch):
    import json
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    cen = [dict(id=f"s{i}") for i in range(5)]
    monkeypatch.setattr("coord_seg_sla.experiments.scenarios.bank", lambda path: iter(cen))
    with queue_v2.locked(repo / "queue_v2" / "queue.json") as state:
        state.update(queue_v2.init_state({i: 10 for i in range(5)}))
        _, a = queue_v2.claim(state, "A", 10 ** 6, **PARAMS)          # um em andamento
    split = tmp_path / "split.json"
    split.write_text(json.dumps(dict(train=["s0", "s2"], val=["s1"], test=["s3", "s4"])))
    with contextlib.redirect_stdout(io.StringIO()) as out:
        queue_v2.main(["restringir", "--dir", str(repo / "queue_v2"), "--ids", str(split), "--scenarios", "x"])
    with queue_v2.locked(repo / "queue_v2" / "queue.json") as state:
        estados = {i: j["state"] for i, j in state["jobs"].items()}
        pegos = [queue_v2.claim(state, "B", 10 ** 6, **PARAMS)[1] for _ in range(3)]
    fora = {str(i) for i in range(5) if f"s{i}" not in ("s0", "s2") and i != a}
    assert all(estados[i] == "fora" for i in fora) and estados[str(a)] == "claimed"
    assert set(p for p in pegos if p is not None) <= {0, 2} and "fora" in out.getvalue()
    with contextlib.redirect_stdout(io.StringIO()):
        queue_v2.main(["liberar", "--dir", str(repo / "queue_v2")])
    with queue_v2.locked(repo / "queue_v2" / "queue.json") as state:
        assert "fora" not in {j["state"] for j in state["jobs"].values()}


def test_teto_slots_rele_o_arquivo(tmp_path):
    arq = tmp_path / "slots"
    args = argparse.Namespace(max_slots=3, slots_arquivo=str(arq))
    assert schedule.teto_slots(args) == 3                  # sem arquivo: o --max-slots
    arq.write_text("1\n")
    assert schedule.teto_slots(args) == 1
    arq.write_text("9\n")
    assert schedule.teto_slots(args) == 3                  # nunca passa do --max-slots
    arq.write_text("lixo")
    assert schedule.teto_slots(args) == 3


def test_vigia_baixa_para_1_quando_a_regra_estoura(tmp_path, monkeypatch):
    from scripts import vigia_v4
    monkeypatch.setattr(vigia_v4, "medir", lambda *a: dict(gemeos=[dict(ruido_a0=0.9)] * 3, ritmo_estourado=0.0))
    monkeypatch.setattr(vigia_v4.time, "sleep", lambda s: None)
    arq = tmp_path / "coleta_v4.slots"
    vigia_v4.main(["--arquivo", str(arq), "--duracao-h", "1"])
    assert arq.read_text().strip() == "1"


def test_claim_por_tamanho_so_pega_o_porte_pedido():
    """pc4/mint35 na v4: só os pequenos; a BOOK (sem --tamanho) pega qualquer um, os maiores primeiro."""
    state = queue_v2.init_state({0: 20, 1: 40, 2: 70}, sizes={0: "small", 1: "small", 2: "large"})
    assert queue_v2.claim(state, "pc4", 10 ** 6, **PARAMS, tamanho="small") == ("ok", 1)
    assert queue_v2.claim(state, "book", 10 ** 6, **PARAMS) == ("ok", 2)
    assert queue_v2.claim(state, "pc4", 10 ** 6, **PARAMS, tamanho="large") == ("none", None)
    assert queue_v2.claim(state, "pc4", 10 ** 6, **PARAMS, tamanho="small") == ("ok", 0)
