# Dataset v2 — topologias, carga e ataques diversificados

Branch: `dataset-v2-topologias` (a partir de `treinamento/encoder-transformer-offline`).
O v1 (`runs/`, 500 cenários, schema 1) **não é alterado**: o v2 tem `schema = 2` no cenário
(e portanto no `manifest.json`), gera em `runs_v2/` e usa `configs/scenarios_v2.yaml`.

## O que muda
| | v1 | v2 |
|---|---|---|
| rede | só o vetor de tamanhos dos grupos; 1 edge; 1 enlace de trânsito por grupo | grafo de switches de 4 famílias (`star`, `tree`, `leaf_core`, `ring`), 1–4 edges, 0–6 agregadores, capacidade {5,10,20} Mbit/s, atraso {1,5,10} ms |
| roteamento | `redirect:<grupo>` | `redirect:<j>`, j = índice do caminho candidato (até 3 por grupo, ≥2 garantidos) |
| enlaces | 1 por grupo | todos os enlaces switch–switch são entidades `LINK` (ordenadas por nome `a-b`) |
| carga legítima | ~2 kbit/s por grupo | por grupo, dimensionada para que o enlace mais carregado atinja ρ_L ∈ {0,10–0,30; 0,40–0,70; 0,80–0,95} |
| atacante | um por grupo, entrada fixa | um, ligado a um ponto de entrada sorteado (`access`, `core`, `edge`), intensidade ι ∈ {0,5; 1; 2; 4} × gargalo |
| SLA | crítico 0,9–1,5 × mediana do 00 | `configs/sla_classes_v2.yaml`: crítico 1,1–1,6 |

Quotas: família × faixa de carga em contagem exata (`i mod 12`); ι, entrada e tipo de ataque
balanceados por bloco. **Qualquer prefixo do banco é estratificado**: o piloto são os 120
primeiros (`--first 120`), 10 por célula, e depois vira parte dos 1008 sem refazer nada.

## Compatibilidade
* `topology` mantém o formato de hosts do v1 → contagem de hosts por grupo, recompensa e `ram_hosts` funcionam.
* O cálculo de recompensa (`learning/reward.py`) usa só as linhas de grupo e `resources["replicas"]`: **funciona no v2**
  (o relatório do piloto o usa).
* `learning/features.py` e `actions.py` **ainda são v1** (um enlace por grupo): treinar no v2 levanta `NotImplementedError`
  de propósito. A generalização (tipos de entidade, incidência por caminho, `redirect:<j>`) é o próximo patch.
* `schedule.py` ganhou `--first` e `--id-base`; `run_node.sh`/`bootstrap.sh`/`aggregate.sh` aceitam variáveis de ambiente
  (padrões = comportamento do v1).

## Estado de validação
* **Testado sem rede** (`pytest -m "not vm"`): geração e quotas, boa formação dos grafos, caminhos, carga prevista = ρ_L,
  árvore do atacante, **roteamento ida-e-volta simulado para todos os caminhos candidatos e para o atacante**, troca de caminho,
  comandos de ataque, observação v2, relatório do piloto, divisão de pendentes.
* **NÃO executado** (precisa de Mininet/OVS): `net/smart_network/fabric_v2.py`, `net/smart_env_v2.py` (tradução para OVS, `tc` com
  atraso, contadores de enlace, captura, ataques). Valide com `sudo .venv/bin/python -m scripts.smoke_v2 --cfg ...` antes do piloto.

## Fluxo
1. `scripts.smoke_v2` numa máquina (4 cenários, uma por família) → "TUDO OK".
2. Piloto: 120 cenários (`--first 120`) em `runs_v2/`; `scripts.pilot_v2_report` → critérios de go/no-go.
3. Se passar: o restante: `queue_v2 extend --first 1008` (fila viva, sem reiniciar as máquinas); PC novo só entra com `--queue`.

## Fila compartilhada (várias máquinas, velocidades diferentes)
A divisão fixa (`--shard/--of`) deixa a máquina rápida parada enquanto a lenta termina. Com `--queue`, cada máquina
pega o próximo cenário quando tem vaga e RAM (maiores primeiro). A fila é um JSON (`queue_v2/queue.json`) numa
máquina **central**, acessado por SSH sem senha (chave sem passphrase) com `flock`.
* Cenário que falha só pode ser retomado pela MESMA máquina (até 2 tentativas): refazer em outra regera o 00 e
  recalibra o SLA, o que criou cópias A0/AD de calibrações diferentes no v1 (ver `paired`).
* Ao reiniciar, a máquina devolve as reservas que tinha antes de cair (`release`).
* Comandos: `python -m scripts.queue_v2 init|status|claim|done|fail|release`; `status` mostra o andamento por máquina.
