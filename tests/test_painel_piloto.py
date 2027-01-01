"""Painel do piloto captura × rapido (dados sintéticos)."""
import json

import scripts.painel_piloto as pp


def _m(sid, ruido, sinal=0.5):
    return dict(sid=sid, tipo="SYN", ruido_a0=ruido, ruido_00=0.1, sinal=sinal,
                fases_a0=[("antes", 0.05), ("durante", abs(ruido) / 3), ("depois", 0.1)])


def test_painel_compara_pares_e_fases(monkeypatch, tmp_path):
    dados = {"rapido": {f"s{i}": {} for i in range(13)}, "captura": {f"s{i}": {} for i in range(13)}}
    monkeypatch.setattr(pp, "coletar", lambda roots: dados)
    monkeypatch.setattr(pp, "medir", lambda d: [_m(s, 0.3 if d is dados["rapido"] else 0.2) for s in d])
    lista = tmp_path / "ids2_book.json"
    lista.write_text(json.dumps({"test_ids": ["s0", "s1", "x"]}))
    out = pp.painel(["r"], [lista])
    assert "ids2_book        3 cenários | rapido: 2/3 | captura: 2/3" in out
    assert "mais ruidosa em 0 de 13" in out and "não aumenta o ruído" in out and "RESUMO captura × rapido" in out
    assert "durante" in out


def test_p_sinal():
    assert round(pp.p_sinal(5, 6), 3) == 0.109 and pp.p_sinal(0, 4) == 1.0
