# Ataques

Os 7 tipos de ataque do SMART, realizados com **ferramentas nativas** (não MHDDoS),
lançados em `coord_seg_sla/net/smart_network/fabric.py::Fabric.attack`. A escolha de
alvo (perfis SC/SV/MC/MV do RE-MTD) fica em `coord_seg_sla/net/attackers_remtd.py`.

## Mapa dos tipos

| Tipo | Camada | Ataque do SMART (referência) | Realização nativa | Regra Snort |
| --- | --- | --- | --- | --- |
| `ICMP` | L3 | ScapyFlooding ICMP | `ping -s 1400 -i 0.001` | sid 1000001 (`itype:8`) |
| `SYN` | L4 | ScapyFlooding SYN | `hping3 -S -p 80 -i u2000` | sid 1000003 (`flags:S`) |
| `UDP` | L4 | MHDDoS `UDP <ip>:80 50 100000` | `hping3 --udp -p 80 -d 1400 -i u1000` | sid 1000002 (`udp`) |
| `TCP` | conexão | MHDDoS `TCP <ip>:80 50 100000` | `conn_flood.py` (exaustão de conexão, estilo slowloris) | sid 1000004 (envia GET parcial) |
| `HTTP` | L7 | MHDDoS `GET ...` | `ab -c 100` | sid 1000004 (`content:"GET "`) |
| `POST` | L7 | MHDDoS `POST ...` | `ab -c 100 -p <corpo>` | sid 1000005 (`content:"POST "`) |
| `STRESS` | L7 | MHDDoS `STRESS ...` | `ab -c 200` | sid 1000004 |

Os parâmetros de intensidade (taxas, concorrência, tamanho de pacote, nº de conexões)
são **provisórios**, escolhidos para degradar/detectar sem gerar pcaps que travem o
`scapy`. Ajustar conforme a calibração.

### Por que ferramentas nativas e não MHDDoS

O SMART dispara os ataques pelo MHDDoS (externo, com proxies) e pelo ScapyFlooding
(lento). Para não trazer essa dependência e por desempenho, cada tipo foi realizado
com uma ferramenta já disponível (`ping`, `hping3`, `ab`) que reproduz o mesmo
**comportamento**. O comando do MHDDoS fica como especificação na tabela acima.

### TCP e o modelo do RE-MTD

O `TCP` é realizado como **exaustão de conexão** (`conn_flood.py`): abre muitas
conexões e as mantém com requisição incompleta, prendendo o servidor de thread única.
É a realização prática do ataque do RE-MTD, cujo atacante enche a capacidade de
conexões do serviço. Como envia um `GET` parcial, é detectado pela regra 1000004.

## Detecção de camada 7

A regra 1000004 **não usa** `http_method`/`http_inspect` — ela casa o método como
**conteúdo bruto** (`content:"GET "` em TCP porta 80), o que funciona com a
reassembly padrão (`stream_tcp`) sem depender da configuração de inspeção HTTP do
`snort.lua`. Foi assim que o HTTP passou de falso-negativo a detectado. A 1000005
cobre POST da mesma forma. Ver `docs/SNORT.md`.

## O que foi medido e o que falta confirmar

- **Medido (pós-fix de roteamento + perda no SLA):** o ataque **HTTP (L7)** degrada o
  serviço — violou o SLA (excesso ~32×, perda alta), só no grupo-vítima, com recuperação.
- **A confirmar com o teste atual:** se os volumétricos **ICMP/SYN** degradam ou não.
  Os testes anteriores deles foram feitos **antes** do fix de roteamento do atacante e
  da métrica de perda, então não valem como conclusão. Rodar `test_ataques.py` no
  ambiente atual é o que decide — não pressupor.
- **UDP, TCP, POST, STRESS:** recém-implementados, medir pela primeira vez no teste.

## Validar todos de uma vez

```bash
sudo .venv/bin/python -m pytest tests/test_ataques.py -s
```

Imprime, para cada um dos 7, se **degrada** (excesso de SLA > 0 sob ataque) e se
**detecta** (Snort marca o grupo). O teste mede e tabela; não afirma resultado por
tipo de antemão.

## Sustentação dos floods L7 (ab)

Os ataques HTTP/POST/STRESS usam `ab -t 300` **com `-n 1000000`**. O `-n` alto é
obrigatório: sem ele o `ab` assume o default de 50000 requisições e **encerra sozinho**
no meio da fase `durante` (com `-c 200` isso acontece em 2-3 janelas). Diagnóstico via
pcap/steps.csv mostrou `delivered_packets` caindo a 0 após a rajada inicial, derrubando
a taxa de detecção aparente — não por falha da regra 1000004, mas por falta de tráfego.
O `-n` não pode ser gigante (o `ab` aloca memória proporcional a `-n`); 1000000 sustenta
a fase de 10s com folga.
