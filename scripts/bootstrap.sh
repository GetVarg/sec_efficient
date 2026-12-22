#!/usr/bin/env bash
# Bootstrap de uma máquina de coleta (Linux Mint 21.3 / Ubuntu 22.04, nativo).
# Instala as dependências de sistema, Snort 3 + LibDAQ, clona o repo e cria a venv.
# Rode uma vez por máquina:  bash scripts/bootstrap.sh
#
# A parte de apt + venv é sólida. A build do Snort 3 a partir do fonte é a
# etapa mais frágil; se falhar, conserte-a manualmente e rode o script de novo
# (ele é idempotente — pula o que já existe).
set -euo pipefail

REPO_URL="https://github.com/GetVarg/sec_efficient"
REPO_DIR="${REPO_DIR:-$HOME/coord-seg-sla}"
BRANCH="${BRANCH:-ataques-completos}"
LIBDAQ_TAG="v3.0.29"
SNORT_TAG="3.13.3.0"

echo "== 1/5 dependências de sistema (apt) =="
sudo apt-get update
# dumpcap sem interação (permite captura por não-root)
echo "wireshark-common wireshark-common/install-setuid boolean true" | sudo debconf-set-selections
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
  git build-essential cmake pkg-config \
  python3-venv python3-pip \
  mininet openvswitch-switch openvswitch-common \
  tshark hping3 apache2-utils tmux \
  libpcap-dev libpcre2-dev libdumbnet-dev zlib1g-dev liblzma-dev \
  libssl-dev libhwloc-dev libluajit-5.1-dev bison flex libfl-dev

echo "== 2/5 D-ITG (ITGSend/ITGRecv) =="
if ! command -v ITGSend >/dev/null; then
  sudo apt-get install -y d-itg || \
    echo "AVISO: D-ITG não veio pelo apt — build manual de http://www.grid.unina.it/software/ITG/ necessário."
fi

echo "== 3/5 Snort 3 + LibDAQ (fonte) =="
# Snort/LibDAQ querem a libdnet do Dug Song, que no Ubuntu é o pacote libdumbnet
# (header dumbnet.h). O CMake procura dnet.h, então criamos o link.
sudo ln -sf /usr/include/dumbnet.h /usr/include/dnet.h
if ! command -v snort >/dev/null; then
  tmp="$(mktemp -d)"
  git clone https://github.com/snort3/libdaq "$tmp/libdaq"
  ( cd "$tmp/libdaq" && git checkout "$LIBDAQ_TAG" && ./bootstrap && ./configure && make -j"$(nproc)" && sudo make install )
  git clone https://github.com/snort3/snort3 "$tmp/snort3"
  ( cd "$tmp/snort3" && git checkout "$SNORT_TAG" && ./configure_cmake.sh --prefix=/usr/local && cd build && make -j"$(nproc)" && sudo make install )
  sudo ldconfig
  rm -rf "$tmp"
fi
snort -V || { echo "ERRO: Snort não instalou — conserte a build e rode o script de novo."; exit 1; }

echo "== 4/5 repositório =="
if [ ! -d "$REPO_DIR/.git" ]; then
  git clone "$REPO_URL" "$REPO_DIR"
fi
cd "$REPO_DIR"
git fetch origin && git checkout "$BRANCH" && git pull
# submódulos: external/SMART (NetMetricsCalculator, lido em runtime) e external/REMTD
git submodule update --init --recursive

echo "== 5/5 ambiente Python =="
# --system-site-packages: a venv PRECISA enxergar o mininet instalado pelo apt
if [ ! -d .venv ]; then
  python3 -m venv --system-site-packages .venv
fi
# garante a flag mesmo numa venv criada antes sem ela
sed -i 's/^include-system-site-packages *=.*/include-system-site-packages = true/' .venv/pyvenv.cfg
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "== verificação dos imports críticos =="
.venv/bin/python -c "import mininet, scapy, yaml; print('mininet, scapy, yaml OK')" || {
  echo "ERRO: um import crítico falhou na venv (mininet/scapy/yaml)."; exit 1; }

echo
echo "Bootstrap concluído. Teste rápido (sem Mininet):"
echo "  cd $REPO_DIR && .venv/bin/python -m pytest -m 'not vm' -q"
echo "Snort esperado em /usr/local/etc/snort/snort.lua"
