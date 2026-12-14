# Origens

| Material | Referência | Uso |
| --- | --- | --- |
| SMART | `756d92fe0cb01a6fb96872722106b28ac82341dc` | Submódulo em `external/SMART` |
| RE-MTD | `40bf9e7a2f571954dee4ece80791ff60bbf575f9` | Submódulo em `external/REMTD` |
| SMART, `input-data/*.json` | Mesmo commit | Dez arquivos copiados com o nome original |
| SMART, `reinforcement/NetMetricsCalculator.py` | Mesmo commit | Carregado do submódulo. O adaptador chama `calculate_latency`, `calculate_jitter` e `calculate_throughput` |
| SMART, `reinforcement/Environment.py` | Mesmo commit | `SmartReward.evaluate` reexpressa `calculate_reward`, `calculate_latency_reward` e `calculate_jitter_reward`. Recebe as medições dos clientes legítimos e os custos explícitos |
| SMART e RE-MTD, `LICENSE` | Commits acima | Textos em `licenses/` |
| SMART, `reinforcement/DdqnAgent.py::build_model` | Mesmo commit SMART | `baselines/smart_ddqn/model.py::prepare` adapta GI/GOI, max-pooling, saída global e saídas de banda para as novas dimensões e ações |
| RE-MTD, estratégias de defesa | Mesmo commit | Implementação própria com grupos select e reescrita de porta TCP no OVS |
| SMART, `tools/hoststopo/HostsTopoGenerator.py` | Mesmo commit | `experiments/topologies.py` reusa o esquema de endereçamento (IP `10.0.1.{k}`, MAC `…:{k:02d}`, `router_switch=s{k}`, `default_path_switch=s{101+i}`) e o teto de 99 hosts. A camada de amostragem aleatória de grupos e populações, seeded, é própria |
| Snort 3 | 3.13.3.0 | Executável externo. Configuração complementar e regras locais |

O código de rede, o coletor, os modelos auxiliares e os testes foram escritos para este projeto. Os componentes originais de HTTP, agrupamento, TCP e intermediação continuam acessíveis no submódulo SMART.

## Ataques (tipos do SMART)

Os 7 tipos de ataque (`ICMP, SYN, TCP, UDP, HTTP, POST, STRESS`) seguem a
especificação do SMART (`Main.get_supported_attack_types` e o disparo via MHDDoS/
ScapyFlooding no `network/ApiManager.py`), mas são **reimplementados** com ferramentas
nativas (`ping`, `hping3`, `ab`, `conn_flood.py`), sem vendorizar o MHDDoS. Ver
`docs/ATAQUES.md`.
