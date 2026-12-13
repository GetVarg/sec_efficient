# coord-seg-sla

Ambiente experimental para medir como as defesas de rede afetam a latência, o jitter e a conformidade com SLA. Cada worker opera uma rede Mininet. As dez descrições de hosts do SMART estão em `configs/smart_topologies`.

## Execução

Execute os comandos a partir da raiz do repositório. O ambiente de referência do projeto é Ubuntu 20.04, Python 3.8 e Mininet 2.2.2. A validação local usou Ubuntu 24.04 no WSL2, Mininet 2.3.0, OVS, tshark/dumpcap, Scapy, D-ITG e Snort 3. Os módulos de modelos salvos também requerem TensorFlow e NumPy. Instale os pacotes de Python no mesmo interpretador usado pelo Mininet.

```bash
git submodule update --init
sudo apt install mininet openvswitch-switch tshark d-itg python3-scapy python3-yaml python3-pytest
python3 -m pytest -m 'not vm'
sudo python3 -m pytest -m vm
python3 -m scripts.validate_snort tests/data/icmp-limiar.pcap --cfg /usr/local/etc/snort/snort.lua
sudo python3 -m scripts.run_collection --cfg /usr/local/etc/snort/snort.lua --policy rules_a --output runs
python3 -m scripts.merge_dataset runs --output dataset
```

O coletor usa a rede para as variantes 0D e 00. Para episódios AD e A0, o importador lê capturas previamente obtidas e os rótulos correspondentes. Cada episódio produz um CSV por passo, os alertas brutos e um manifesto. O comando de merge exige um destino novo e lista os cenários do banco que faltam.

## Calibração e avaliação

```bash
sudo python3 -m scripts.run_calibration_step --cfg /usr/local/etc/snort/snort.lua --save /tmp/evidencias.json
python3 -m scripts.run_calibration_step /tmp/evidencias.json
python3 -m coord_seg_sla.metrics.report runs/w0/ID-DA-EXECUCAO/pronto --recovery-s 10
python3 -m scripts.compare_variants runs
```

A calibração mede as janelas de 5, 10, 15 e 20 segundos. Para medir a detecção, use `--examples exemplos.json` com uma lista de objetos contendo `window_s`, `type`, `source_ip` e `pcap`. Cada arquivo deve conter somente a primeira janela rotulada do evento. O comparador exige quatro variantes por cenário, máquina e repetição. Os pesos do DDQN original dependem da representação antiga. Os construtores de redes Q e a política de inferência estão em `coord_seg_sla/baselines`.

[Arquitetura e formato dos dados](docs/ARQUITETURA.md) · [Multi-instância](docs/MULTI_INSTANCIA.md) · [Snort](docs/SNORT.md) · [Origens](docs/ORIGENS.md) · [Licenças](docs/LICENCAS.md) · [Limitações](docs/PROBLEMAS_CONHECIDOS.md)

[Resultados medidos no WSL2](docs/VALIDACAO.md)
