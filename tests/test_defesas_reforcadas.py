"""Defesas reforçadas (chave `defesas:`), sem subir a rede: o padrão não muda nada."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coord_seg_sla.core.types import Action
from coord_seg_sla.net import defenses_remtd
from coord_seg_sla.net.defenses_remtd import Service
from coord_seg_sla.net.smart_env_graph import SmartEnvV2


def _env(tmp_path, monkeypatch, defesas=None):
    comandos = []
    monkeypatch.setattr(defenses_remtd, "of", lambda sw, cmd, arg: comandos.append((cmd, arg)))
    service = Service(0, "edge", ["b0", "b1", "b2"], [1, 2, 3])
    monkeypatch.setattr(service, "listen", Mock(return_value=[]))
    monkeypatch.setattr(service, "stop", Mock())
    bandwidth = {"l1": 10.0}
    net = SimpleNamespace(
        groups={"g": ["h1", "h2"]}, services={"g": service}, paths={"g": 0}, candidates={"g": [["x"], ["y"]]},
        clients={"h1": SimpleNamespace(IP=lambda: "10.0.0.1"), "h2": SimpleNamespace(IP=lambda: "10.0.0.2")},
        link_names=["l1"], base_bandwidth={"l1": 10.0}, bandwidth=bandwidth,
        shape=Mock(side_effect=bandwidth.__setitem__), route=Mock())
    if defesas is not None:
        net.defesas = defesas
    env = SmartEnvV2(None, {}, {}, None, tmp_path, "AD")
    env.fabric = net
    return env, service, bandwidth, comandos


def test_padrao_continua_como_sempre(tmp_path, monkeypatch):
    env, service, bandwidth, comandos = _env(tmp_path, monkeypatch)
    env.apply(Action(0, "port_hopping"))
    assert service.port == 8081 and not service.restrito          # reinicia na porta interna nova
    env.apply(Action(1, "bw_decrease"))
    assert bandwidth["l1"] == pytest.approx(9.7)                   # passo de 3%
    assert Action(1, "bw_increase") in env.valid_actions()
    env.apply(Action(1, "bw_increase"))
    assert Action(1, "bw_increase") not in env.valid_actions()     # teto = base


def test_port_remap_e_acao_propria_so_clientes_passam_e_rollback_libera(tmp_path, monkeypatch):
    env, service, _, comandos = _env(tmp_path, monkeypatch, {"port_remap": True})
    assert Action(0, "port_hopping") in env.valid_actions() and Action(0, "port_remap") in env.valid_actions()
    env.apply(Action(0, "port_remap"))
    assert service.restrito and service.port == 8080               # não reinicia servidor
    assert Action(0, "port_remap") not in env.valid_actions()      # já remapeado
    fluxos = [a for c, a in comandos if c == "add-flow"]
    assert any("nw_src=10.0.0.1" in f and "priority=160" in f for f in fluxos)
    assert any("nw_src=10.0.0.2" in f for f in fluxos)
    assert any("priority=155" in f and f.endswith("actions=drop") for f in fluxos)
    env.apply(Action(None, "rollback"))
    assert not service.restrito and ("del-flows", f"cookie={service.cookie}/-1") in comandos
    env.apply(Action(0, "port_hopping"))                           # o port_hopping de sempre continua igual
    assert service.port == 8081 and not service.restrito


def test_sem_a_chave_nao_ha_port_remap(tmp_path, monkeypatch):
    env, *_ = _env(tmp_path, monkeypatch)
    assert Action(0, "port_remap") not in env.valid_actions()


def test_filtrar_e_limitar_origem_so_com_a_chave_e_com_origem_marcada(tmp_path, monkeypatch):
    env, service, _, _ = _env(tmp_path, monkeypatch)
    net = env.fabric
    env.origens_marcadas = {"g": {"10.9.9.9"}}
    assert Action(0, "filtrar_origem") not in env.valid_actions()        # sem a chave: catálogo de sempre
    net.defesas = {"filtro_origem": True, "limite_origem_mbps": 2.0}
    chamadas = []
    net.filtrar_origem = lambda g, ips: chamadas.append(("filtra", g, tuple(ips))) or "ck"
    net.desfiltrar = lambda g, ips, ck: chamadas.append(("desfiltra", g, tuple(ips), ck))
    net.limitar_origem = lambda ips, mbps: chamadas.append(("limita", tuple(ips), mbps)) or ["intf"]
    net.deslimitar = lambda feitas: chamadas.append(("deslimita", tuple(feitas)))
    assert Action(0, "filtrar_origem") in env.valid_actions() and Action(0, "limitar_origem") in env.valid_actions()
    env.apply(Action(0, "filtrar_origem"))
    assert chamadas[-1] == ("filtra", "g", ("10.9.9.9",))
    assert Action(0, "filtrar_origem") not in env.valid_actions()        # já filtrada para este grupo
    assert Action(0, "limitar_origem") in env.valid_actions()            # limitar ainda muda algo (o host todo)
    env.apply(Action(None, "rollback"))
    assert chamadas[-1] == ("desfiltra", "g", ("10.9.9.9",), "ck")
    assert Action(0, "filtrar_origem") in env.valid_actions()            # o rollback devolve a origem
    env.apply(Action(0, "limitar_origem"))
    assert chamadas[-1] == ("limita", ("10.9.9.9",), 2.0)
    assert Action(0, "limitar_origem") not in env.valid_actions()


def test_a_mesma_origem_atacando_dois_grupos_e_filtravel_nos_dois(tmp_path, monkeypatch):
    """O filtro descarta só o tráfego para o VIP de UM grupo; já filtrar no 1º não pode esconder o 2º.
    O limite age no host, então limitar uma vez já cobre os dois."""
    env, _, _, _ = _env(tmp_path, monkeypatch)
    net = env.fabric
    outro = Service(1, "edge", ["c0", "c1"], [4, 5])
    net.groups["k"] = ["h3"]
    net.services["k"], net.paths["k"], net.candidates["k"] = outro, 0, [["z"]]
    net.clients["h3"] = SimpleNamespace(IP=lambda: "10.0.1.1")
    net.defesas = {"filtro_origem": True}
    net.filtrar_origem = lambda g, ips: "ck"
    net.desfiltrar = lambda g, ips, ck: None
    net.limitar_origem = lambda ips, mbps: ["intf"]
    net.deslimitar = lambda feitas: None
    env.origens_marcadas = {"g": {"10.9.9.9"}, "k": {"10.9.9.9"}}
    env.apply(Action(0, "filtrar_origem"))
    assert Action(1, "filtrar_origem") in env.valid_actions()
    env.apply(Action(1, "filtrar_origem"))
    assert Action(1, "filtrar_origem") not in env.valid_actions()
    env.apply(Action(0, "limitar_origem"))
    assert Action(1, "limitar_origem") not in env.valid_actions()


def test_modelo_da_v3_carrega_com_o_vocabulario_novo(tmp_path):
    import torch
    from coord_seg_sla.learning.decision_engine import load_model
    from coord_seg_sla.learning.model import ManagementTransformer
    estado = ManagementTransformer().state_dict()
    estado["action.weight"] = estado["action.weight"][:10].clone()      # como um modelo da v3 (10 ações)
    torch.save(estado, tmp_path / "m.pt")
    modelo = load_model(tmp_path / "m.pt")
    w = modelo.state_dict()["action.weight"]
    assert w.shape[0] == 13 and torch.equal(w[:10], estado["action.weight"]) and not w[10:].any()


def test_mixture_sorteia_a_resposta_ao_alerta_so_quando_ha_mais_de_uma():
    import random
    from coord_seg_sla.experiments.policies import Policy
    so_ph = [Action(0, "port_hopping")]
    rng = random.Random(1)
    estado = rng.getstate()
    assert Policy._rule("rules", {0: (0.1,)}, [True], so_ph, rng) == Action(0, "port_hopping")
    assert rng.getstate() == estado                                 # v3: não gasta sorteio
    v4 = so_ph + [Action(0, "port_remap"), Action(0, "filtrar_origem"), Action(0, "limitar_origem")]
    vistas = {Policy._rule("rules", {0: (0.1,)}, [True], v4, rng).action_type for _ in range(200)}
    assert vistas == {"port_hopping", "port_remap", "filtrar_origem", "limitar_origem"}


def test_reinicio_com_pausa_deixa_o_servico_fora_do_ar_e_sobe_depois(tmp_path, monkeypatch):
    import time
    env, service, _, comandos = _env(tmp_path, monkeypatch)
    service.processes = ["antigo"]
    service.listen.return_value = ["novo"]
    service.reinicio_s = 0.2
    inicio = time.monotonic()
    env.apply(Action(0, "port_hopping"))
    assert time.monotonic() - inicio < 0.15                       # não trava o passo
    service.stop.assert_called_with(["antigo"])                   # derrubou antes de subir
    assert service.port == 8081 and service.processes == []       # fora do ar, já apontando para a porta nova
    assert not service.listen.called
    service.concluir_subida()
    service.listen.assert_called_once_with(8081)
    assert service.processes == ["novo"]
    env.apply(Action(None, "rollback"))                           # o rollback também reinicia (e também pausa)
    assert service.port == 8080 and service.processes == []
    service.concluir_subida()
    assert service.processes == ["novo"]


def test_sem_pausa_o_reinicio_e_instantaneo_como_sempre(tmp_path, monkeypatch):
    env, service, _, _ = _env(tmp_path, monkeypatch)
    service.processes = ["antigo"]
    service.listen.return_value = ["novo"]
    env.apply(Action(0, "port_hopping"))
    assert service.processes == ["novo"] and service.port == 8081   # sobe o novo antes de derrubar o velho


def test_desmontagem_cancela_subida_pendente(tmp_path, monkeypatch):
    env, service, _, _ = _env(tmp_path, monkeypatch)
    service.processes = ["antigo"]
    service.reinicio_s = 5.0
    env.apply(Action(0, "port_hopping"))
    service.concluir_subida(cancelar=True)
    assert not service.listen.called and service.processes == []


def test_subida_que_falha_tenta_de_novo(tmp_path, monkeypatch):
    env, service, _, _ = _env(tmp_path, monkeypatch)
    service.processes = ["antigo"]
    service.reinicio_s = 0.05
    service.listen.side_effect = [RuntimeError("Servidor indisponível"), ["novo"]]
    env.apply(Action(0, "port_hopping"))
    service.concluir_subida()
    assert service.listen.call_count == 2 and service.processes == ["novo"]
