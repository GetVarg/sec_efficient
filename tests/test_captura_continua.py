"""Captura contínua recortada por horário (sem dumpcap: um pipe alimentado com um pcapng)."""
import io
import os
import threading
import time

import pytest

pytest.importorskip("scapy.all")
from scapy.all import Ether, IP, UDP, rdpcap  # noqa: E402
from scapy.utils import PcapNgWriter  # noqa: E402

from coord_seg_sla.net.smart_network import capture as cap_mod  # noqa: E402


def _pcapng(tmp_path, tempos):
    caminho = tmp_path / "fonte.pcapng"
    w = PcapNgWriter(str(caminho))
    for i, t in enumerate(tempos):
        p = Ether() / IP(src="10.0.0.1", dst="10.254.0.1") / UDP(sport=i + 1, dport=9)
        p.time = t
        w.write(p)
    w.close()
    return caminho.read_bytes()


class _ProcFalso:
    """Faz o papel do dumpcap: escreve os bytes no pipe aos poucos."""

    def __init__(self, dados, pedaco=300, pausa=0.001):
        r, w = os.pipe()
        self.stdout = os.fdopen(r, "rb")
        self.stderr = io.BytesIO()
        self._w = os.fdopen(w, "wb", buffering=0)
        self._rodando = True

        def escrever():
            for i in range(0, len(dados), pedaco):
                self._w.write(dados[i:i + pedaco])
                time.sleep(pausa)
            self._w.close()
            self._rodando = False
        threading.Thread(target=escrever, daemon=True).start()

    def poll(self):
        return None if self._rodando else 0

    def send_signal(self, _):
        pass

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def _captura(monkeypatch, dados, **kw):
    monkeypatch.setattr(cap_mod.subprocess, "Popen", lambda *a, **k: _ProcFalso(dados, **kw))
    return cap_mod.CapturaContinua(["eth-falsa"])


def _portas(arquivo):
    return [p[UDP].sport for p in rdpcap(str(arquivo))]


def test_recorta_exatamente_a_janela_e_guarda_o_resto(tmp_path, monkeypatch):
    base = 1_700_000_000.0
    # pacotes a cada 0,1 s de base a base+9,9; dois fora de ordem perto do fim da 1ª janela
    tempos = [base + 0.1 * i for i in range(100)]
    tempos[30], tempos[29] = tempos[29], tempos[30]
    dados = _pcapng(tmp_path, tempos)
    c = _captura(monkeypatch, dados)
    n1 = c.recortar(base + 0.5, base + 3.0, tmp_path / "j1.pcapng")
    n2 = c.recortar(base + 5.0, base + 7.5, tmp_path / "j2.pcapng")
    c.parar()
    esperado1 = [i + 1 for i, t in enumerate(tempos) if base + 0.5 <= t < base + 3.0]
    esperado2 = [i + 1 for i, t in enumerate(tempos) if base + 5.0 <= t < base + 7.5]
    assert sorted(_portas(tmp_path / "j1.pcapng")) == sorted(esperado1) and n1 == len(esperado1)
    assert sorted(_portas(tmp_path / "j2.pcapng")) == sorted(esperado2) and n2 == len(esperado2)


def test_o_recorte_preserva_os_bytes_e_o_carimbo(tmp_path, monkeypatch):
    base = 1_700_000_000.0
    tempos = [base + 0.01 * i for i in range(300)]
    dados = _pcapng(tmp_path, tempos)
    c = _captura(monkeypatch, dados, pedaco=4096)
    c.recortar(base + 1.0, base + 2.0, tmp_path / "j.pcapng")
    c.parar()
    original = {p[UDP].sport: (float(p.time), bytes(p)) for p in rdpcap(str(tmp_path / "fonte.pcapng"))}
    for p in rdpcap(str(tmp_path / "j.pcapng")):
        t, raw = original[p[UDP].sport]
        assert abs(float(p.time) - t) < 1e-6 and bytes(p) == raw


def test_nao_espera_para_sempre_sem_trafego(tmp_path, monkeypatch):
    base = 1_700_000_000.0
    dados = _pcapng(tmp_path, [base + 0.1, base + 0.2])
    c = _captura(monkeypatch, dados)
    t = time.monotonic()
    n = c.recortar(base, base + 2.5, tmp_path / "j.pcapng", espera_max=0.5)
    c.parar()
    assert n == 2 and time.monotonic() - t < 2.0
