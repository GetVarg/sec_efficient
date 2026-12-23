#!/usr/bin/env bash
# Renomeia os modulos de nome duplicado por papel (base = compartilhado/v1; graph = v2),
# atualiza todas as referencias, roda os testes e so entao faz o commit.
# Rode na RAIZ do seu repo atualizado:  bash renomear_modulos.sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

echo ">> 1/4 renomeando arquivos (git mv; _v2->graph primeiro, depois base)"
git mv coord_seg_sla/core/observation_v2.py          coord_seg_sla/core/observation_graph.py
git mv coord_seg_sla/core/observation.py             coord_seg_sla/core/observation_base.py
git mv coord_seg_sla/net/smart_env_v2.py             coord_seg_sla/net/smart_env_graph.py
git mv coord_seg_sla/net/smart_env.py                coord_seg_sla/net/smart_env_base.py
git mv coord_seg_sla/net/smart_network/fabric_v2.py  coord_seg_sla/net/smart_network/fabric_graph.py
git mv coord_seg_sla/net/smart_network/fabric.py     coord_seg_sla/net/smart_network/fabric_base.py

echo ">> 2/4 reescrevendo referencias (imports, strings pontilhadas e usos _v2)"
python3 -I - <<'PY'
import re
from pathlib import Path

# tokens *_v2 e caminhos pontilhados nunca sao atributos -> seguros em qualquer linha
ANY = [
    (re.compile(r"\bobservation_v2\b"), "observation_graph"),
    (re.compile(r"\bsmart_env_v2\b"),   "smart_env_graph"),
    (re.compile(r"\bfabric_v2\b"),      "fabric_graph"),
    (re.compile(r"\.core\.observation\b"),        ".core.observation_base"),
    (re.compile(r"\.net\.smart_env\b"),           ".net.smart_env_base"),
    (re.compile(r"\.smart_network\.fabric\b"),    ".smart_network.fabric_base"),
]
# tokens base (bare) colidem com atributos (self.fabric) -> so em linhas de import (ex.: imports relativos)
IMP = [
    (re.compile(r"\bobservation\b"), "observation_base"),
    (re.compile(r"\bsmart_env\b"),   "smart_env_base"),
    (re.compile(r"\bfabric\b"),      "fabric_base"),
]
for path in Path(".").rglob("*.py"):
    if "/.git/" in str(path):
        continue
    out, changed = [], False
    for line in path.read_text(encoding="utf8").splitlines(keepends=True):
        new = line
        for rx, repl in ANY:
            new = rx.sub(repl, new)
        if "import" in new:
            for rx, repl in IMP:
                new = rx.sub(repl, new)
        changed |= new != line
        out.append(new)
    if changed:
        path.write_text("".join(out), encoding="utf8")
        print("   .", path)
PY

echo ">> 3/4 rodando pytest -m 'not vm' (o commit so ocorre se passar)"
PYTHONPATH=. python3 -m pytest -m "not vm" -q

echo ">> 4/4 commit"
git add -A
git commit -m "refactor: renomeia modulos duplicados por papel (base/graph)

Nomes que nao diziam o papel (observation vs observation_v2 etc.) passam a:
  core/observation.py            -> observation_base.py   (linhas de grupo; base compartilhada)
  core/observation_v2.py         -> observation_graph.py  (reusa a base e acrescenta enlaces reais)
  net/smart_env.py               -> smart_env_base.py
  net/smart_env_v2.py            -> smart_env_graph.py
  net/smart_network/fabric.py    -> fabric_base.py
  net/smart_network/fabric_v2.py -> fabric_graph.py

Atualiza todos os imports, strings de caminho de modulo e usos do modulo-alias.
Sem mudanca de comportamento; pytest -m 'not vm' verde."

echo ">> pronto. Revise com: git show --stat ; depois: git push"
