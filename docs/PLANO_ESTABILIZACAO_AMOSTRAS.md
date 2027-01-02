# Plano de estabilização das amostras (medição de SLA)

**Projeto:** coord-seg-sla · **Data:** 31/12/2026 · **Status:** plano (nada implementado)

## 1. Por que este plano existe

A validação pareada do ciclo (50 cenários de teste; `scripts/comparar_pareado.py`) deu empate
entre todas as políticas — `dt_best2`, `dt_iter2`, `dt_iter2_top3` e a mixture (AD original) —
e nenhuma supera o A0 em SLA. O `scripts/ruido.py` mostrou o motivo de fundo:

| Medida | Validação | Ciclo |
|---|---|---|
| Run **sem nenhuma ação**, mesma semente do A0 (= o A0 rodado de novo): dp do ΔSLA | **0,279** (p5..p95 = ±0,45) | 0,305 |
| idem, semente de tráfego diferente (rep ≥ 1) | — | 0,367 |
| Runs que agiram: dp do ΔSLA | 0,390 | 0,463 |
| Razão ruído / efeito | **0,71** | 0,66 |
| \|ρ\| mediano de um run que não fez nada | 0,40 | 0,38 |

Ou seja: **o mesmo experimento, repetido, muda o SLA quase tanto quanto qualquer defesa.**
Consequências já observadas:

- a seleção "melhor-2-de-4" do ciclo escolheu sorte: a média das 2 melhores de 4 amostras com
  dp ≈ 0,3 fica ≈ 0,66 dp acima da mediana por acaso (≈ +0,2) — o mesmo ρ +0,22 visto na
  colheita, que não reapareceu no teste;
- os rótulos de treino (retorno relativo a **um** A0) carregam esse ruído;
- a validação com 1 rep por cenário não separa políticas.

Repetir o A0 e tirar média **não resolve**: o AD continua sendo uma amostra igualmente
ruidosa. O objetivo é que **cada run, sozinho, meça de forma estável**. Repetir o mesmo run
serve só como *termômetro* para provar que uma correção funcionou.

## 2. Onde está a fragilidade (código atual)

| Item | Valor atual | Onde |
|---|---|---|
| Janela de medição | 2,5 s | `configs/step_timing.yaml` (`capture_window_s`) |
| Episódio | 6 janelas = **15 s** no total, ~5 decisões | `configs/scenarios_v2.yaml` (`phase_plan`) |
| Sonda de SLA | HTTP **serial** por host: requisição → resposta (servidor espera 0,2 s) → pausa de 0,2 s no cliente | `coord_seg_sla/net/probe.py` (`measure`) |
| Amostras por host por janela | ≤ ~5–6 (≥ 0,4 s por ciclo) | idem |
| Timeout por requisição | 2 s (uma requisição presa come quase a janela inteira) | idem |
| SLA do grupo | **p95** das latências de todos os hosts do grupo; jitter = p95 das diferenças consecutivas | `coord_seg_sla/core/percentiles.py` |
| Janela sem amostra | latência = **2,0 s** (violação grave); jitter = 0 | `sla_value` em `percentiles.py` |
| Peso no dano | os piores grupos, ponderados pelo nº de hosts | `reward.window_terms` |

Leitura: um grupo com 1–3 hosts tem 5–15 amostras por janela, e o p95 delas é praticamente o
**máximo**. Uma única requisição lenta (escalonamento do Mininet/OVS, CPU da máquina) decide a
janela; se nenhuma completa, a janela vira "dano máximo". Com só ~5 decisões por episódio,
poucas janelas assim mudam o episódio inteiro.

## 3. Restrições (o que NÃO muda)

- **Ataque:** tipo, intensidade, perfil, duração, alvo — nada (decisão do autor).
- **Serviço vítima:** a espera de 0,2 s do servidor (`Handler.do_GET`) e o backlog (32) fazem
  parte de como o serviço sofre o ataque; mexer neles muda o efeito do ataque. Ficam como estão.
- **Divisão treino/validação/teste:** congelada (treino `b7b5f3d6e5c7`, validação
  `7be4662e14bb`, teste `d6fc356ce29f`).
- Toda mudança entra **configurável, com o valor atual como padrão**, gravada no manifesto de
  cada run. Dados de configurações de medição diferentes **não se misturam** no treino.

## 4. Fases

### Fase 0 — Diagnóstico com os dados que já existem (offline; ~1–2 h de trabalho, 0 de máquina)
Responder, a partir de `~/val_junto` e `~/ciclo_junto` (o `n` de amostras por grupo e janela
já está gravado em `sla_percentiles` da observação):

1. **Amostras por janela:** distribuição de `n` por grupo; fração de janelas com `n = 0`
   (latência forçada a 2,0 s), no 00, no A0 e nos runs sem ação.
2. **Onde os gêmeos divergem:** nos pares A0 × run-sem-ação (mesma semente), quanto da
   diferença vem de (a) janelas com `n = 0` em um e não no outro, (b) janelas com `n` pequeno
   (p95 ≈ máximo), (c) janelas bem amostradas.
3. **Por métrica e fase:** latência × jitter × perda; antes × durante × depois do ataque.
4. **Por máquina e tamanho:** ruído na BOOK × mint35 × pc4 (hipótese: CPU/escalonamento) e
   em redes pequenas × grandes (mais hosts = mais processos competindo, mas mais amostras).

**Entrega:** tabela "quanto do ruído vem de cada fonte". Ela decide quais alavancas da fase 2
testar primeiro e pode descartar algumas.

### Fase 1 — Instrumentação e alavancas configuráveis (offline; ~meio dia de trabalho)
Nada muda por padrão; tudo testado com `pytest -m "not vm"`.

- **Registro por janela:** tentativas, sucessos, falhas/timeouts da sonda; duração real da
  janela (atraso de relógio); carga da máquina (load average) e nº de instâncias simultâneas.
- **Alavancas de medição** (em `step_timing.yaml`, padrão = atual):

  | Alavanca | Padrão | Ideia |
  |---|---|---|
  | `probe_pause_s` | 0,2 | menos pausa → mais amostras por janela |
  | `probe_concurrency` | 1 | 2–4 requisições em paralelo por host → mais amostras sem alongar a janela |
  | `probe_timeout_s` | 2,0 | uma requisição presa ocupa menos a janela |
  | `sla_stat` | p95 | p95 só quando houver amostras suficientes (ex.: `n ≥ 20`), senão mediana/p90 |
  | `empty_window` | 2,0 s | tratar cada requisição que falhou como uma amostra ruim, em vez de condenar a janela inteira |
  | `sla_smoothing` | 1 janela | SLA calculado sobre as últimas *k* janelas (ex.: 4 = 10 s), sem mudar o nº de decisões |

- **Termômetro:** `scripts/gemeos.py` roda o mesmo cenário/variante duas vezes com a mesma
  semente e reporta a divergência (ΔSLA, \|ρ\|, janelas que mudam de classe).
- **Manifesto:** a configuração de medição (com hash) vai em cada run; `discover()` recusa
  misturar hashes diferentes.

**Sobre alongar a janela:** mudar `capture_window_s` com o `phase_plan` atual (15 s) parte as
fases em janelas desiguais e muda o nº de passos — é outro conjunto de dados. Alongar o
episódio exige mudar o `phase_plan`, o que **muda os ids dos cenários** (o id é hash do
cenário) e o banco inteiro. Por isso a ordem de preferência é: mais amostras dentro da mesma
janela → suavização entre janelas → só então mexer na duração.

### Fase 2 — Piloto nas máquinas (~3–4 h de máquina)
- **Cenários:** 12, estratificados (tamanho pequeno/grande, famílias, tipos de ataque), tirados
  do **treino** (o teste fica intocado).
- **Configurações** (cada uma com gêmeos A0 + gêmeos 00):
  - C0 — atual (referência);
  - C1 — mais amostras: `probe_pause_s` baixo + `probe_concurrency` 2–4;
  - C2 — C1 + `sla_stat` robusto + `empty_window` por requisição;
  - C3 — C2 + `sla_smoothing` 4.
- **Execução:** uma instância por máquina, máquina sem outras cargas (sem coleta em paralelo).
- **Medidas:** dispersão dos gêmeos (dp do ΔSLA, \|ρ\|); amostras por janela; fração de janelas
  vazias; **sensibilidade** = dano(A0) − dano(00), que precisa continuar alto (estabilidade não
  pode vir de deixar a medição cega ao ataque); carga extra da sonda nos enlaces.

### Fase 3 — Decisão
**Critério de sucesso** (para a configuração escolhida):
- dp do ΔSLA entre gêmeos **≤ 0,10** (hoje 0,28–0,31);
- janelas vazias **< 5 %**;
- relação sinal/ruído — (dano A0 − dano 00) / ruído dos gêmeos — **pelo menos 3× a atual**;
- carga da sonda **< 2 %** da capacidade do enlace mais fraco do caminho;
- custo de tempo por episódio aceitável (≤ 1,5× o atual).

**Se nenhuma configuração atingir:** investigar o ambiente de execução (fixar CPUs, prioridade
dos processos de rede, desligar ambiente gráfico na mint35, `tc` / relógio do Mininet). Se
ainda assim não atingir, documentar como limitação: neste ambiente emulado o ruído de medição é
da ordem do efeito das contramedidas — resultado metodológico, já medido e reproduzível.

### Fase 4 — Recoleta com a medição estável (só se a fase 3 passar)
- Mesmos ids de treino (356), validação (40) e teste (50); 00 + A0 + AD (mixture).
- Com a medição estável, **1–2 reps por cenário** devem bastar (hoje 3); confirmar com o
  `ruido.py` nos primeiros 30 cenários antes de seguir.
- Estimativa: ~2.000–2.300 runs; nas 3 máquinas, ~4–6 dias (depende do custo extra da sonda).
- Depois: treino do DT sem seleção "melhor-de-N" (que, mesmo com medição estável, só deve ser
  usada quando a diferença entre reps superar o ruído medido), e validação pareada com ≥ 2 reps
  por modelo (`comparar_pareado.py` + `ruido.py`).

### Fase 5 — Documentação
Resultados de cada fase neste documento e no relatório; o v2 atual fica registrado como linha de
base (incluindo a análise de ruído que motivou este plano).

## 5. Cronograma e custo

| Fase | Trabalho (Claude) | Máquina | Depende de |
|---|---|---|---|
| 0 Diagnóstico | 1–2 h | — | — |
| 1 Instrumentação | ~meio dia | — | 0 |
| 2 Piloto | — | 3–4 h | 1 |
| 3 Decisão | 1 h | — | 2 |
| 4 Recoleta | — | 4–6 dias | 3 aprovado |

Até a decisão (fases 0–3): **~1 dia de calendário, ~4 h de máquina.** A parte cara (fase 4) só
começa se o piloto mostrar que a estabilização funciona.

## 6. Riscos

- **Mais sondas = mais tráfego:** pode alterar o próprio cenário. Mitigação: medir a carga
  (critério < 2 %) e comparar o 00 de C0 × C1.
- **Suavização atrasa o sinal:** SLA sobre 4 janelas reage mais devagar à defesa; verificar se a
  resposta às ações continua visível.
- **Incompatibilidade com os dados atuais:** a recoleta gera um conjunto novo (v3); modelos e
  resultados do v2 não se comparam diretamente com os do v3 — o v2 fica como linha de base.
- **O ruído pode não ser da medição** (ex.: CPU/escalonamento): a fase 0 e os gêmeos do piloto
  separam isso antes de qualquer recoleta.

## 7. Andamento (31/12/2026)

### 7.1 O que já foi medido
- **Diagnóstico** (`scripts/diagnostico_ruido.py`, 79 pares de gêmeos da validação): o ruído não vem
  da troca de alvo do ataque (78/79 pares atacaram os mesmos grupos), nem do tempo de processamento
  entre janelas (correlação −0,04), nem de janelas sem resposta (nenhuma). Ele existe **antes** do
  ataque tanto quanto durante e depois → é da emulação/medição, não do serviço atacado.
- **Recálculo do SLA** sobre os dados existentes (`scripts/recalcular_sla.py`): nenhuma regra de
  agregação (p50, média, suavização) reduz o ruído → não dá para salvar os dados atuais só no cálculo.
- **Sonda contínua** (`probe_mode: persistent`, piloto com 7 cenários comparáveis): reduz a diferença
  entre gêmeos **antes** (0,209 → 0,094) e **durante** o ataque (0,149 → 0,049) e torna o ataque mais
  visível (sinal 0,26 → 0,77), mas **não** reduz o ruído do episódio: 00 0,36 → 0,40; depois do ataque
  0,17 → 0,22. Mantida por decisão do autor.

### 7.2 Hipótese em teste: config `estavel` (`configs/step_timing_estavel.yaml`)
Sonda contínua + **tráfego legítimo contínuo** (`traffic_mode: continuous`: o D-ITG não é mais
religado a cada janela, a rede não recomeça vazia) + **ritmo fixo entre janelas**
(`fixed_cadence: true`: cada janela começa 2,5 + 7 s depois da anterior). Nada muda no ataque, no
servidor nem nos cenários; tudo desligado por padrão.

### 7.3 Critérios de decisão para coletar os 500 — fixados ANTES do resultado
Avaliados automaticamente por `scripts/relatorio_piloto.py`, nos mesmos cenários, com IC 95% bootstrap
pareado por cenário (estavel × continua, salvo indicação):

| | critério | limite |
|---|---|---|
| C1 | ruído dos gêmeos do 00 (sem ataque) | ≤ 50% do da 'continua', IC superior < 1 |
| C2 | diferença por janela depois do ataque | ≤ 60% da 'continua', IC superior < 1 |
| C3 | antes e durante do ataque não pioram | ≤ 1,2× a 'continua' |
| C4 | o ataque continua visível (00 − A0) | ≥ 70% do sinal da 'continua' |
| C5 | fidelidade: latência e utilização de base do 00 | a ±30% da config original; < 5% de janelas sem resposta |
| C6 | ritmo fixo cumprido | estourado em < 10% das janelas |

Veredito: **VAI** se tudo passa (estimativa e IC); **AMPLIAR O PILOTO** (+10 cenários) se nada falha
mas algo está no limite ou sem dado; **NÃO VAI** se algum critério falha — nesse caso, sem mais ajustes
de execução: a variação restante passa a ser tratada pela estatística (muitos cenários, comparação
pareada com controle "sem ação", 2 A0 por cenário) ou registrada como limitação.

### 7.4 Resultado das configs de rede e hipótese da fórmula (31/12, tarde)
- `estavel` e `trafego` **pioram muito a fase de ataque** (Δ por janela ~6–11× a da `continua`, IC
  todo acima de 1). O fator comum às duas é o **tráfego contínuo**: legítimo + ataque sem pausa satura
  os enlaces e o regime saturado não se repete. A `trafego` melhora o "depois" (0,44×) e deixa o ataque
  mais visível, mas falha C3. Pela regra combinada, **paramos os ajustes de execução de rede**.
- **Nova hipótese (fórmula, não rede):** o termo de duração `C_dur` é binário com tolerância zero
  (`u > 0`) e tem o maior peso (0,5). Um grupo 1 ms acima do limite conta como violado inteiro; perto do
  limite, gêmeos pulam de "ok" para "violado" (saltos de ~0,1–0,25 por janela). Isso casa com o padrão
  medido: mediana da diferença por janela ≈ 0 e média alta.
- **Teste** (`scripts/testar_metrica.py`, offline): V0 atual; V1/V2 `C_dur` suave (`dur_soft` τ = 0,10 /
  0,25: cada grupo conta min(1, u/τ)); V3 binário com peso 0,25; V4 suave τ = 0,25 com peso 0,25. A
  duração **não é retirada** (decisão do autor). **Regra fixada antes:** escolher a de maior SNR com
  SNR ≥ 1,5× V0 (IC inferior > 1), Spearman ≥ 0,8 com a V0 (mede o mesmo fenômeno) e menos saltos;
  senão fica a V0 e a coleta segue com a sonda contínua + estatística. Mudar a fórmula muda o objetivo
  otimizado: só se adota com justificativa conceitual (violação medida de forma graduada), registrada aqui.

### 7.5 Resultados finais do piloto e decisão (31/12, noite)
- **Fórmula:** nenhuma versão bateu a V0 (C_dur suave: SNR 0,87–0,90× da V0; peso 0,25: 1,00×). Pela
  regra fixada, **a fórmula da recompensa fica como está (V0)**.
- **Config de rede, com 8 cenários completos** (a leitura de 7.4 foi feita com poucos cenários e um
  run da `continua` à tarde fora da curva):

  | gêmeos (dp do ruído do episódio / |Δ| por janela) | atual | continua | trafego |
  |---|---|---|---|
  | A0, episódio | 0,665 | 0,865 | **0,529** |
  | 00, episódio | 0,358 | 0,869* | **0,352** |
  | A0 depois do ataque, por janela | — | 0,256 | **0,105** |
  | A0 durante o ataque, por janela | — | 0,075 | 0,092 |

  \* inflado por um run da tarde. Gêmeos mais parecidos na `trafego` em **8 de 8** cenários.
- **Critério que ficou no limite:** C3 "durante" deu 1,22× a `continua` (limite 1,2; IC 0,44–4,84,
  inclui 1; em valor absoluto 0,092 contra 0,075). Formalmente FALHA por 0,02 com 8/10 cenários (com 7
  dava VAI). **Decisão do autor:** seguir com a `trafego`, porque ela é melhor no episódio inteiro (que é
  o que entra no rótulo) e em todos os cenários; o "durante" fica registrado como limitação e é
  vigiado na coleta pelos gêmeos de controle.

## 8. Coleta v3 (dataset novo, do zero)
- **O quê:** os **500 primeiros cenários do banco**, na ordem (`configs/scenarios_v2.yaml`, `--first 500`);
  por cenário 00 ×1, A0 ×1, AD mixture ×3 (`runs_v3/`). O split treino/validação/teste é refeito
  depois, sobre o v3 — nada do v2 entra misturado.
- **Config:** `configs/step_timing_trafego.yaml` (sonda contínua + tráfego legítimo contínuo, sem ritmo fixo).
- **Gêmeos de controle:** em ~5% dos cenários, **sorteados pelo id** (sha256, antes de qualquer
  resultado — não dependem do comportamento do cenário), o 00 e o A0 rodam de novo logo em seguida,
  idênticos (`runs_v3_gemeos/`, `run_simulation --gemeos-frac 0.05`). Medem o ruído durante a coleta.
  Com só 5%, o primeiro julgamento (≥ 6 gêmeos) viria perto do cenário 120; por isso os **4 primeiros
  cenários de cada máquina** também ganham gêmeos (`schedule --gemeos-iniciais 4`, ~12 pares, < 1% do
  custo). Assim o efeito de 2 simulações por máquina aparece nas primeiras horas.
- **Paralelismo:** 2 simulações na BOOK e na pc4, 1 na mint35. `scripts/monitor_coleta.py` compara o
  ruído dos gêmeos com o piloto (A0 0,529) e com a coleta antiga (0,665): **ALERTA** (pior que a antiga)
  → BOOK e pc4 voltam a 1 simulação (`echo 1 > coleta_v3.slots` e reiniciar a sessão `coleta`).
- **Fila:** `queue_v3/` na mint35 (`schedule --queue-dir queue_v3`), separada da `queue_v2`.
- **Disparo:** a mesma linha nas três máquinas — `scripts/coleta_v3.sh` descobre a máquina pelo hostname,
  confere tudo (`--checar`) e reinicia sozinho se cair (retoma do último run terminado).
- **Depois da coleta:** split novo (teste maior, para poder estatístico), treino sem best-of-N, peso de
  cenário por visibilidade do ataque estimada por categoria (tipo × intensidade × faixa de carga — não
  por cenário, para não cair em regressão à média), avaliação pareada com controle "sem ação".

## 9. Teste de aprendibilidade (as ações superam a instabilidade?)
`scripts/aprendibilidade.py`. Unidade: run AD contra o A0 do mesmo cenário, y = ΣSLA(AD) − ΣSLA(A0).
1. **Teto pelo ruído:** 1 − var(ruído)/var(y | contexto); ruído = runs AD que não agiram (+ gêmeos).
2. **R² das ações em cenários novos:** regressão de y nas contagens de cada tipo de ação por tipo de
   ataque, validação cruzada de 5 folds **por cenário**, incremental sobre o modelo "só contexto";
   p por permutação das ações entre runs do mesmo tipo de ataque.
3. **Ganho da regra aprendida em cenários novos:** melhor ação dominante por tipo de ataque escolhida
   no treino; no teste, y(seguiu) − y(não seguiu) dentro do ataque; em SLA e em múltiplos do ruído; p por permutação.

**Critério fixado antes:** APRENDÍVEL se R² > 0 e ganho > 0, ambos com p < 0,05; FRACO se só um; NÃO se nenhum.
Só com política que escolhe ao acaso (`--politica mixture`): com o DT a ação fica confundida com a gravidade.
**Poder (simulado):** um efeito do tamanho do ruído (~0,3), concentrado numa ação e em metade dos
ataques, é detectado com ~150 cenários; metade do ruído (~0,15) pede ~400. Com 50 cenários, só efeitos grandes.

**Modo da mixture gravado (coleta v3).** A `mixture` sorteia a cada decisão um modo: `random` 30% (ação
válida ao acaso), `rules` 25%, `capacity` 25% e `rollback_aware` 20% (os três últimos olham o estado:
alerta do Snort, margens, piora). Em dados antigos isso não fica registrado, e a ação escolhida pelas
regras se confunde com a gravidade da situação. A partir do v3 cada passo grava `resources.policy_mode`
(sem mudar nenhuma decisão: o sorteio é o mesmo). O teste de aprendibilidade continua testando **todas
as ações** por padrão (decisão do autor: não reduzir o dado); `--so-sorteadas` fica só como verificação
opcional (só as ações do modo 'random', as das regras como controle).

### 8.1 CPU (31/12, 15h)
Nos primeiros 30 min com 2 simulações, a carga média de 15 min passou do nº de núcleos na BOOK (24,9/22)
e na pc4 (11,5/8) — começaram pelos cenários maiores — e o dp dos gêmeos da BOOK deu 2,30 (3 pares).
BOOK e pc4 voltaram a 1 simulação. Cada janela agora grava `resources.load1` (carga de 1 min) e
`resources.cpus`; o monitor mostra carga/núcleo e a fração de janelas com carga > núcleos por máquina.
Próximo passo, com esses dados: admitir a 2ª simulação só quando a carga estimada couber com folga
(admissão por CPU no escalonador, além da RAM), calibrada pela carga medida por tamanho de topologia.

### 8.2 Tempo por run (31/12, 15h45)
Mediana ~2,7 min por run: ~1,2 min de episódio (6 janelas; a maior parte é o processamento entre janelas)
e ~1,5 min de montagem/desmontagem da rede. **Reaproveitar a rede entre runs** cortaria até ~50%, mas exige
"zerar" o estado (restos do flood, conexões no servidor, filas, mudanças das ações) e pode criar viés
sistemático entre 00/A0/AD que os gêmeos não detectam — só com piloto A/B (rede nova × reaproveitada).
**Acelerar o processamento entre janelas** muda o intervalo real entre as janelas (o ataque continua
correndo) — muda o experimento, não é só velocidade. **Seguro:** acelerar etapas de montagem/desmontagem
que deixam a rede idêntica no início do episódio. Para escolher, cada run grava agora no manifest o tempo de
cada etapa (`tempos`: nós/enlaces, net.build, net.start, banda, serviços/ARP/rotas, atacante, medida
inicial, desmontagem); `scripts/tempo_runs.py` resume.

### 8.3 Refazer runs com a CPU estourada (31/12, 16h)
Inspirado no Mininet-HiFi (isolamento + monitor que invalida execuções fora das condições): se mais de
20% das janelas de um run tiveram carga (média de 1 min) acima do nº de núcleos, o run é guardado em
`<raiz>_descartados_cpu/` e refeito com a mesma semente, depois de esperar a carga baixar (até 2 min).
Máximo de 1 refação (padrão do run_simulation; `coleta_v3.refazer` = 0 desliga); a última tentativa fica e leva `refeito_cpu.json`.
O monitor mostra quantos runs foram refeitos por máquina. Custo: na mint35, se a própria simulação
estourar a CPU, cada run pode rodar duas vezes — acompanhar a coluna `refeitos`.

### 8.4 Processos órfãos (31/12, 16h15)
A mint35 tinha a CPU estourada em 86% das janelas com 1 simulação de 5 hosts. Causa: processos órfãos
(pai = 1) de simulações derrubadas nos reinícios — servidores da sonda e ITGSend vivos há 28–60 min,
girando CPU sem rede. O escalonador agora encerra esses órfãos (pai = 1, mais de 2 min, comando de
simulação: sonda, ITGSend/ITGRecv, hping3, ab, snort) antes de lançar cada cenário; os processos de uma
simulação viva nunca têm pai 1. Runs medidos com órfãos ficam identificáveis pela carga gravada por janela.

### 8.5 Montagem em lote do OVS (opcional, desligada)
Achado da comunidade: no Mininet ≥ 2.2.1, `OVSSwitch(batch=True)` agrupa os comandos `ovs-vsctl` (cada
um relê o banco inteiro do OVS, ficando mais lento com mais switches/portas); na API de baixo nível, que é
a nossa, o padrão é `batch=False`. Opção `ovs_batch: true` no step_timing (padrão desligado = como sempre).
Antes de ligar: `scripts/testar_ovs_batch.py` monta a rede de 3 cenários nos dois modos (instância w9, sem
episódio) e compara portas, regras OpenFlow e filas/banda (tc) — só liga se a rede sair idêntica — e
mostra o tempo de cada etapa nos dois modos.

### 8.6 O gargalo é o processamento entre janelas (31/12, 16h30)
Teste A/B da montagem: rede em lote idêntica, mas montar+desmontar a rede leva só ~24 s (lote: ~22 s) —
ganho ~1,5% do run; fica para a ampliação. Nos cenários grandes (> 40 hosts, a maioria) um run leva
~7–11 min, e ~9 min disso é o episódio: ~85 s de PROCESSAMENTO por janela de 2,5 s (leitura dos pcaps com
scapy, cálculos de latência/jitter do pcap que não entram na observação — só no ground truth —, Snort,
contagem do ataque). Consequências: (1) tempo de coleta muito maior que o estimado; (2) **metodologia**:
o intervalo entre decisões é ~10 s em topologias pequenas e ~90 s nas grandes (o ataque segue correndo),
contra o desenho de 2,5 + ≤ 5 s (`processing_budget_s`). Cada janela agora grava o tempo de cada parte do
processamento (`resources.processamento`); `tempo_runs.py` resume. Próximo passo: acelerar com resultado
numérico idêntico (ler o pcap uma vez com leitor rápido, Snort em paralelo), validado em pcaps gravados.

### 8.7 Processamento rápido + 10 s por passo (proposta, 31/12 17h)
`coord_seg_sla/net/smart_network/pcap_rapido.py`: percorre o pcapng em Python puro lendo só o cabeçalho de
cada pacote; o scapy só disseca os pacotes de clientes medidos (o flood não), com o mesmo carimbo
(EDecimal/tsresol), a mesma origem de tempo (menor carimbo de todos os pacotes), a mesma ordem e a mesma
calculadora do SMART; a contagem do ataque sai na mesma passada e o Snort roda em paralelo. Formato fora do
caso simples → caminho antigo. Em teste sintético: idêntico (inclusive com a calculadora real do SMART) e
~100× mais rápido (100 mil pacotes de flood: 22,7 s → 0,2 s).
`configs/step_timing_rapido.yaml` = 'trafego' + `processing: rapido` + ritmo fixo de 10 s por passo
(2,5 s de captura + 7,5 s), igual para topologias pequenas e grandes — hoje o passo varia de ~10 s a ~90 s.
Muda o tempo real de ataque entre janelas nas topologias grandes (de ~85 s para ~7,5 s): decisão do autor.
**Validação antes de usar:** (1) igualdade numérica em capturas reais (`guardar_pcaps_validacao` +
`scripts/validar_processamento.py`); (2) mini-piloto de gêmeos `rapido` nos cenários do piloto, contra a
`trafego` já medida, com critérios FIXADOS AGORA (modo "não piorar" do `relatorio_piloto.py --nova rapido`):
C1 ruído 00 ≤ 1,2×, C1b ruído A0 ≤ 1,2×, C2 depois ≤ 1,2×, C3 antes/durante ≤ 1,2×, C4 sinal ≥ 0,7×,
C5 fidelidade, C6 ritmo de 10 s estourado em < 10% das janelas.

**Decisão do autor (31/12, 17h):** ritmo fixo de **5 s por passo** (2,5 s de captura + 2,5 s de folga), não
10 s; episódio mantém **6 janelas** (o plano de fases e os ids dos cenários não mudam).
`configs/step_timing_rapido.yaml` atualizado. Atenção ao C6: os 2,5 s de folga incluem fechar/abrir as
capturas (dumpcap, que demora mais com muitas interfaces), processar, decidir e aplicar a ação; se o ritmo
estourar em ≥ 10% das janelas nos cenários grandes, a folga sobe (p.ex. 3 s) — registrado aqui antes de ver.

### 8.8 Validade científica das mudanças de processamento (31/12, 17h30)
- **Leitura rápida e paralela das capturas:** é trocar a implementação de uma conta por outra que dá o MESMO
  resultado (cada varredura é função pura do arquivo; as duas capturas são lidas em dois processos). Não muda
  o que é medido. Evidência: igualdade valor a valor em capturas reais (`validar_processamento.py`, 6/6 janelas
  do 00 na BOOK; falta janela com ataque) e em testes sintéticos com a calculadora original do SMART.
- **O que muda o experimento é o intervalo entre janelas** (de ~10–90 s, dependente do tamanho da topologia e da
  carga da máquina, para 5 s fixos). Isso é mudança de protocolo, assumida e reportada: o período de controle
  passa a ser um parâmetro definido do MDP (observação a cada 5 s, janela de 2,5 s) em vez de um artefato da
  implementação correlacionado com o tamanho da rede — o que reduz um confundimento. O cumprimento do ritmo é
  medido em cada janela (`cadence_late_s`, critério C6) e o ataque continuar visível é verificado (C4).
- **Consequência:** o v3 com a `rapido` não é comparável ao v2 nem aos runs já feitos do v3 com a `trafego`;
  não se misturam. Critérios do mini-piloto fixados antes (8.7).

### 8.9 Validação da leitura rápida em capturas reais com ataque e pacote leve (31/12, 20h)
14/14 janelas iguais (00 e A0 de um cenário) em cada uma das três máquinas — BOOK 17×, mint35 32×, pc4 9× mais
rápido. Primeiras ~2 h de coleta com a `rapido`: 28,6 cenários/h (antes ~7/h); sinal do ataque ÷ ruído dos
gêmeos 1,36 (coleta antiga 0,76); mas o ritmo de 5 s estourou em 64–100% das janelas (processamento ~2–4 s por
janela nos cenários grandes, por dissecar ~9 mil pacotes TCP por janela com o scapy, + abrir/fechar captura).
Passo seguinte: `Quadro` — pacote leve que expõe só os campos que a calculadora do SMART e o `read_kpis` usam,
tirados dos bytes (quadros fora do caso simples continuam com o scapy); 9 mil pacotes TCP: 0,79 s → 0,011 s.
Validar de novo nas MESMAS capturas guardadas antes de usar; depois escolher o período pelo atraso medido (p90).

### 8.10 Pacote leve validado; coleta passa a 500 × 3 (31/12, 20h30)
Pacote leve: 14/14 janelas iguais nas capturas guardadas da BOOK (00 e A0), 537 s → 5 s (106×; ~0,4 s por janela).
Decisão do autor: coletar os 500 primeiros cenários com 3 ADs cada (em vez de 350 × 2). Fila ampliada para 500
(`extend`) e os 76 cenários já concluídos reabertos para a máquina que os fez (`queue_v2 reabrir`), que roda só o
3º AD. Ressalva registrada: os cenários feitos antes do pacote leve tiveram o ritmo de 5 s estourado em 64–100%
das janelas; os seguintes devem cumpri-lo melhor — o atraso de cada janela fica gravado (`cadence_late_s`) para
comparar/filtrar os dois regimes na análise.

### 8.11 O monitor não deve se apoiar na carga da CPU (31/12, 20h40)
A medida de instabilidade é a dos **gêmeos** (mesmo cenário, mesma semente, rodado duas vezes); a carga da CPU,
o atraso do ritmo e o tamanho da topologia são só **suspeitos de causa**. Mudanças no monitor: (1) o veredito
passa a usar a mediana de |ruído do A0| contra a do piloto (0,452) — com 15 pares, o dp era decidido por 1–2 pares
fora da curva (o dp continua no relatório); (2) cada par mostra a carga e o atraso dos dois A0; (3) "o que
acompanha o ruído": correlação de postos de |ruído A0| com carga, atraso e nº de hosts (n ≥ 8) — se a carga não
acompanhar o ruído, ela não é a explicação e a refação por CPU é só seguro; (4) `--desde` separa os gêmeos do
regime novo (pacote leve, a partir de 31/12 20h30) dos anteriores.

### 8.12 Captura contínua (31/12, 21h30)
Medido por janela nas topologias grandes (BOOK/pc4): abrir as capturas ~2 s, janela da sonda ~2,8 s (2,5 + ~0,3 s
de espera dos pedidos), **fechar as capturas ~2,7–3,4 s**, processar ~0,4 s (pacote leve) → ~1% das janelas no
ritmo de 5 s. Além do tempo, a captura de cada janela cobria MAIS que a janela (abertura interface a interface e
o fechamento com tráfego e ataque correndo) — quanto mais, conforme a rede e a máquina — e dela saem os alertas
do Snort (detecção usada pelas regras), a contagem do ataque e a vazão. A latência/SLA (da sonda) não era afetada.
`CapturaContinua` (capture.py): um dumpcap por captura no episódio inteiro, escrevendo num pipe (sem buffer de
arquivo); cada janela é recortada pelos carimbos em [t0, t1) — o mesmo intervalo da sonda (`janela_relogio`) —,
com os blocos originais byte a byte; espera um pacote ≥ t1 + 0,2 s (ordem entre interfaces). Opção
`capture_mode: continuous`, config `configs/step_timing_captura.yaml` (= rapido + captura contínua).
**Muda a medição da detecção** (alertas contados em 2,5 s, não em 2,5–8 s): piloto de gêmeos `captura` × `rapido`
nos cenários do piloto antes de usar, com os critérios "não piorar" (8.7). Espera-se menos alertas por janela.
Escalonador passa a encerrar também dumpcap órfão. No piloto, 86% das janelas no prazo = 6 de 7 por run: a atrasada deve ser a 1ª, que herdava da medida inicial o tempo de ligar as capturas e aquecer o tráfego; na captura contínua o ritmo passa a contar do início da janela da sonda (`janela_mono`) — ajuste só de tempo do 1º passo, aplicado depois do piloto.

### 8.13 Piloto captura × rapido (19 cenários) e teste do passo de 7,5 s (31/12, 22h30)
19 cenários: ruído 00 igual (0,255 × 0,261); "antes" do ataque por janela 0,027 × 0,144 (5× melhor); durante
0,057 × 0,046; depois 0,166 × 0,131; **ruído do A0 no episódio 0,578 × 0,298**; sinal 0,568 × 0,448; captura mais
ruidosa em 12/19 pares (p = 18%); ritmo 91% no prazo. Leitura: a captura contínua não piora a medição sem
ataque; o que cresce é a divergência entre gêmeos ao longo do ataque. A comparação mistura duas mudanças — o
modo de captura e o tamanho REAL do passo (rapido estourava: ~6–10 s; captura cumpre 5 s). Teste que separa:
`captura75` = captura com passo de 7,5 s (`configs/step_timing_captura75.yaml`), nos mesmos cenários.
**Regra fixada antes:** se a mediana de |ruído A0| da captura75 ficar ≤ 1,2× a da rapido e o teste do sinal
contra a rapido não for significativo (p ≥ 0,05) → a causa é o passo curto; fica a captura contínua e o período
é escolhido entre 5 s (mais rápido, mais ruído com ataque) e 7,5 s (mais estável, ~30% mais lento). Se a captura75
continuar ruidosa como a captura → a causa é a captura, e a rapido fica.

### 8.14 Resultado do teste do passo de 7,5 s (1/1, 0h50)
`captura75` × `rapido` (19 cenários): ruído do A0 no episódio 0,306 × 0,298 (1,03×); mais ruidosa em 9/19 pares
(p = 68%); ruído 00 0,244 × 0,261; antes 0,083 × 0,147; durante 0,079 × 0,042; depois 0,105 × 0,139; ritmo **100%**
no prazo. Pela regra fixada em 8.13: **a causa do ruído maior da `captura` (5 s) é o passo curto, não a captura**;
a captura contínua fica. Ressalva: mediana do sinal do ataque 0,235 na `captura75` × 0,443 na `rapido` (0,568 na
`captura` de 5 s), mas maior ou igual em só 9/19 cenários — o sinal de um cenário isolado é muito ruidoso (o mesmo
cenário varia ~1 entre configs); acompanhar a visibilidade do ataque nos gêmeos do v3 e no teste de aprendibilidade.
Falha encontrada: janela recortada sem nenhum pacote (os restos de fase podem ter milissegundos) derrubava o run
("Captura sem pacotes para medir", pc4); na captura contínua a janela vazia agora sai com os valores de "sem dado"
da calculadora (a latência vem da sonda), e um dumpcap morto vira erro explícito.

### 8.15 Config final da coleta v3 (1/1, 1h)
Decisão do autor: passo de **7,5 s** (captura75) e **ação aplicada assim que o agente decide** (`action_timing:
immediate`): antes, a espera do ritmo vinha ANTES da ação, então a ação entrava ~6,5 s depois da observação em
que se baseou e era medida logo em seguida (efeito ainda não assentado — réplica subindo, troca de porta).
Agora a ação reage à observação mais recente e tem ~4–5 s para fazer efeito antes da próxima janela (gravado em
`resources.action_lead_s`). Runs sem ação (00/A0) não mudam — a validação de ruído do piloto vale para eles;
o efeito nas ações aparece no teste de aprendibilidade do v3. `configs/step_timing_v3.yaml`.
Pendente (decisão do autor, lado do ataque): nos perfis de alvo único (SC/SV), o alvo é re-escolhido a cada passo
pela utilização — que hoje só conta o tráfego TCP da sonda (o legítimo é UDP) —, então o ataque pode pular de
alvo no meio da fase.

## 9b. Split da v3 e coleta só do treino (1/1, 2h45)
Sorteio simples com semente fixa (2027) dos 500 primeiros cenários de `configs/scenarios_v2.yaml`:
**350 treino / 50 validação / 100 teste** — `configs/split_v3.json` (impressões md5: treino `dbbe67da397c`,
validação `c98eef9ce4da`, teste `c7b0173c1373`). Por ser sorteio simples, a validação ficou com poucos POST (3) e
UDP (4). Decisão do autor: daqui em diante a fila só entrega cenários de **treino** (`queue_v2 restringir`); os de
validação e teste ainda não feitos ficam 'fora' (os já coletados permanecem). Pendências: a validação precisa de
trajetórias AD para a parada antecipada do treino (`queue_v2 liberar` + `restringir --chave val` quando o treino
acabar); o teste é avaliado por rollout do modelo (que roda o próprio 00/A0).
Primeiras 1,6 h da v3: 38 cenários, 23,5/h; gêmeos (n=13): mediana |ruído A0| 0,306 (piloto 0,452), ruído 00 0,324,
ritmo 0–2% estourado, sinal 0,750.

## 10. Revisão dos dados, treino e validação da v3 (1/1, 14h45 — fixado ANTES de ver os dados)

### 10.1 Revisão dos dados antes do treino (`scripts/validar_coleta.py`)
O treino só é disparado se todos passarem (o `scripts/treino_v3.sh` para no primeiro REPROVADO):

| Critério | Limite | Por quê |
|---|---|---|
| C1 completude | ≥ 98% dos 350 cenários de treino com 00 + A0 + AD r0..r2 | cenário sem A0 não tem retorno relativo |
| C2 duplicatas | 0 runs em duas máquinas | entraria duas vezes no treino |
| C3 split | treino/val/teste disjuntos; 0 runs fora do split | vazamento |
| C4 sonda | ≤ 2% das janelas sem nenhuma resposta | janela vazia vira dano máximo |
| C5 ritmo | ≤ 5% das janelas com > 50 ms de atraso | a janela mediria outro instante |
| C6 captura | ≤ 2% das janelas sem pacote | KPIs de rede vazios |
| C7 legível | 0 runs ilegíveis ou com recompensa NaN/inf | quebra o treino |
| C8 política | ≥ 99% dos AD com o modo da mixture gravado | prova que a coleta é a v3 |
| C9 ataque | mediana de ΣSLA(00) − ΣSLA(A0) no treino ≥ 0,306 (o ruído mediano dos gêmeos) | sem ataque visível não há o que aprender |

O teste de aprendibilidade (seção 9) roda só no treino e é **informativo**: um NÃO não invalida os
dados, mas diz que o DT provavelmente vai empatar com a mixture.

### 10.2 Treino (galactus)
`train_offline --mode dt --epochs 50 --patience 8 --split configs/split_v3.json --val-de-treino 0.1`:
só os cenários de treino vão para o galactus; a parada antecipada usa 10% dos cenários de TREINO
(semente 0). A validação do split (50) fica para o rollout e o teste (100) não é tocado. O treino
aborta se > 1% dos episódios não carregar. Salva `dt_v3/rtg.json` (p50/p75/p90/p95/máx do retorno
dos episódios de treino).

### 10.3 Validação (rollout nos 50 cenários de validação; `scripts/validacao_v3.sh`)
Por cenário, contra o mesmo 00/A0: `dt75`, `dt90`, `dt95` (o DT com RTG = p75/p90/p95) e a mixture ×3.
Cenários repartidos em `configs/val_v3_maquinas.json` (BOOK 20, pc4 17, mint35 13 — os menores).
Custo: 8 runs por cenário, 400 no total, ~3,5 h com as três máquinas.

**Regra de decisão (fixada antes):** comparação pareada de ΔSLA contra a mixture
(`scripts/comparar_pareado.py --base mixture`).
- Um `dt*` **supera** a mixture se o teste do sinal der p < 0,05 **e** o IC 95% bootstrap da diferença
  média não cruzar 0. Senão, é **empate** (não "quase supera").
- O RTG levado ao teste é o do `dt*` com a maior diferença média de ΔSLA contra a mixture na validação.
- O teste (100 cenários) roda **uma vez**, no fim, com o RTG escolhido, qualquer que seja o resultado.

### 10.4 Referência: resultados anteriores (dados v2, medição antiga, outros cenários — só orientação)
| Medida | Antes | v3 |
|---|---|---|
| DT da iteração 0 contra o A0 | retorno relativo ≈ 0 (λ_op = 0), ρ ≈ −0,09: **empate** | a medir |
| Validação pareada, 50 cenários de teste: `dt_best2`, `dt_iter2`, `dt_iter2_top3`, mixture | **empate** entre todas; nenhuma supera o A0 em SLA | a medir |
| dp do ΔSLA ao repetir o A0 (mesma semente) | 0,279 (val) / 0,305 (ciclo); ruído/efeito = 0,71 | — |
| dp do ruído A0 dos gêmeos (episódio) | config antiga no piloto 0,665; `trafego` no piloto 0,529 | 0,520 (n=13, 1/1 02h41) |
| mediana de \|ruído A0\| dos gêmeos | `trafego` no piloto 0,452 | **0,306** |
| custo mediano do ataque (00 − A0) nos gêmeos | — | 0,750 |

### 10.5 Três custos de ação (1/1, 15h55 — decidido ANTES de ver resultado da validação)
O λ_op = 0,15 é provisório (spec_ciclo_iterativo, seção 9.2) e, com a mixture agindo muito, a nota dos
episódios fica dominada pelo custo (p50 = −0,39): o DT tende a aprender "agir menos". O autor decidiu
treinar **um DT por λ_op** (0,15; 0,1; 0,05; 0) e validá-los lado a lado, contra o
mesmo 00/A0/mixture. Cada modelo roda com RTG = p90 e p95 dos seus retornos de treino; o bônus de
rollback segue o máximo que o λ_op permite, min(0,05; 0,5·λ_op). A validação que tinha começado com
um só modelo (dt75/dt90/dt95, λ_op = 0,15) foi parada no 1º cenário; o 00 e o A0 dele são reaproveitados.
A regra de 10.3 não muda: ΔSLA (que não depende do λ_op) contra a mixture decide qual modelo e RTG vão
ao teste; o custo de agir (ΔOP) e as ações por episódio são reportados ao lado.

**Comparações múltiplas (1/1, 16h02, antes dos resultados):** com 4 λ_op × 2 RTG = 8 variantes do DT contra
a mixture, a chance de alguma dar p < 0,05 só por acaso é ~1/3. Por isso a validação é **só seleção**:
escolhe o modelo e o RTG de maior diferença média de ΔSLA contra a mixture (regra de 10.3). A afirmação
"o DT supera a mixture" só é feita no **teste** (100 cenários, uma comparação, rodado uma vez). Na
validação, os p-valores são descritivos. Custo: 13 runs por cenário, ~650 runs, ~6 h.

### 10.6 Tirar ruído só com estatística: regras de soma das janelas (1/1, 17h — fixado ANTES de rodar)
O teste de aprendibilidade no treino deu FRACO: teto 19% (dp do ruído 0,480 contra 0,532 de y), R² das
ações 0,015 (acaso 0,013, p = 0,025), ganho da regra −0,003 (p = 0,54). No 1º cenário da validação, toda
a diferença entre runs veio de UMA janela ruim em cada run. Hipótese: o ruído vem em picos isolados e o
dano do ataque se concentra na fase 'durante'; uma soma robusta das janelas cortaria mais ruído que sinal.

`scripts/reduzir_ruido.py` compara, nos 350 cenários de treino e nos gêmeos, sem simular:
`atual` (soma), `sem_antes`, `teto` (cada janela limitada a −c, c = p95 de |termo| nos 00) e
`pesos_fase` (peso ∝ sinal/variância do ruído por fase). Os parâmetros de cada metade dos cenários são
estimados na outra metade. **Aceite:** ruído ≤ 0,80 × atual com o IC 95% da razão abaixo de 1, SNR ≥
1,20 × atual e teto maior. Regra aceita muda a definição da nota: só entra depois de retreinar e
validar de novo, e é reportada como decisão tomada com os dados de treino (não com a validação).
Refazer só os runs "ruidosos" foi descartado: escolher pelo resultado enviesa os dados.

### 10.7 A semente de tráfego: o A0 de cada repetição (1/1, 17h20)
`scripts/efeito_por_janela.py` mostrou que só a rep 0 do AD tem a mesma semente de tráfego do A0
(collector: `realization = derive_seed(seed, repetição)`); as reps 1–2 eram comparadas com o A0 da
rep 0, de outro tráfego. Na janela 'antes' (sem ataque), o "excesso" sobre o ruído dos gêmeos cai de
0,265 (reps 1–2) para 0,097 (rep 0): a maior parte era a diferença de semente, não efeito das ações.
Na rep 0, o excesso sobe na 2ª janela do ataque (0,15) e na 1ª depois (0,17): a defesa mexe no SLA
depois de ver o ataque; a média de AD − A0 continua ~0 em todas as janelas.
Consequência: 2/3 dos rótulos de treino (reps 1–2) carregam a diferença de tráfego, e o teto de 19%
da aprendibilidade estava inflado. Correção (o autor decidiu): coletar o A0 das reps 1 e 2 dos 350
cenários de treino (`run_simulation --a0-reps 3`; 700 runs), mantendo as 3 sementes. O 00 não precisa
(só calibra os limites, iguais nas 3 reps). O dataset (`paired`) e a aprendibilidade já usam o A0 da
mesma rep quando ele existe.

**Correção (1/1, 17h25):** a aprendibilidade só com a rep 0 (350 AD, todos com o A0 da mesma semente)
deu teto **0,20** (dp do ruído 0,480; dp de y 0,535) — igual aos 0,19 com todas as reps. A diferença de
semente pesa por janela, mas quase se cancela na soma do episódio (o termo de tendência compara janelas
vizinhas); o teto NÃO estava inflado. Veredito NÃO (R² 0,015, acaso 0,018, p = 0,17; ganho da regra
−0,08, p = 0,81), com 1/3 dos dados — a mesma conclusão de antes, com menos poder. Por isso a coleta do
A0 das reps 1–2 (700 runs) deixa de ser prioridade: o código fica pronto e desligado (`coleta_v3.a0reps`
ausente = 1). STRESS volta a aparecer como o ataque em que a defesa parece funcionar (port_hopping
+0,27 [IC +0,04, +0,49]; antes, rollback +0,56) — hipótese, dado o número de comparações.

## 11. As ações são fracas? Defesas reforçadas e experimento do melhor caso (branch `feat/v3-defesas-reforcadas`, 1/1, 17h40)

Leitura do código das ações (v2/v3):
- **port_hopping** troca a porta INTERNA do servidor; a borda reescreve `VIP:80` para a porta nova para
  TODO o tráfego, inclusive o do atacante (todos os ataques miram `VIP:80` ou o VIP). Não despista:
  na prática é um "reinício do serviço" (mata e sobe os servidores; derruba conexões presas do ataque e
  da sonda). A validação parcial (`l015p95` só com port_hopping + rollback, o melhor até aqui) sugere
  que esse reinício dá algum alívio contra ataques de conexão.
- **bw_decrease/bw_increase**: 3% da banda base por ação, no enlace inteiro (legítimo + ataque), teto na
  base — ≤ 15% em ~5 decisões.
- **replica_***: balanceamento só do TCP/80; UDP e ICMP vão para a 1ª réplica.
- **redirect**: só os clientes legítimos mudam de caminho (o atacante tem rota fixa); os caminhos
  terminam no mesmo switch de borda.
- Correção de hipótese anterior: os servidores rodam com `tcp_syncookies=0` e backlog 64 (o SYN não
  está sendo barrado pelo kernel).

Defesas reforçadas, configuráveis (chave `defesas:` da config; sem ela, tudo como antes — os dados já
coletados seguem válidos): `port_hopping: remapear` (a porta pública muda; só os clientes do grupo passam,
o resto do TCP/80 é descartado — pressuposto padrão do port hopping: o atacante não conhece a porta nova.
Limite de realismo: sem tempo de redescoberta pelo atacante, tende a ser forte demais contra ataques de
aplicação; não afeta UDP/ICMP), `bw_passo` (0,25 em `step_timing_v3_defesas.yaml`), `bw_teto` (1,0) e
`replicas_todo_ip` (UDP/ICMP também balanceados).

**Experimento do melhor caso** (`scripts/melhor_caso.py`, `melhor_caso.sh`): cenários de TREINO com o
ataque visível (custo ≥ 0,61, critério só de 00/A0), até 3 por tipo de ataque; por cenário 00, A0 e um
oráculo por tipo de ação (espera ver o ataque e aplica UMA ação na vítima real, sem mexer no sorteio do
ataque), nas configs `atual` e `forte`; tudo na rep 0 (mesma semente). Saída: ΔSLA de cada ação contra
o A0, em múltiplos do ruído (0,48), por tipo de ataque, e forte × atual pareado. Leitura fixada antes:
uma ação "defende" se a média de ΔSLA contra o A0 passar de 0,5× o ruído (0,24) com IC 95% acima de 0.
Se nenhuma ação `atual` passar e alguma `forte` passar, a fraqueza é das ações (e a recoleta com as
defesas reforçadas se justifica); se nenhuma das duas passar, o limite é outro (tempo de reação, medição).

**Primeira leitura do melhor caso (20 de 21 cenários, 1/1 19h30):** o oráculo agiu em só **8/20**
cenários, igual para todas as ações: nos outros 12 a fase 'durante' tem uma janela só, e a defesa
reativa vê o ataque quando ele já acabou. Em ~60% dos cenários nenhuma defesa reativa (nem perfeita,
nem o DT) age durante o ataque — limite estrutural do desenho do episódio (duração do ataque e fases:
decisão do autor). Com os 12 diluindo as médias: `forte_bw` −0,62 [−0,97, −0,26] (cortar 25% de um
enlace compartilhado derruba o legítimo junto — tirar do reforço); `forte_ph` +0,22 (+0,6 em POST/TCP/
STRESS) é o único promissor; `forte_rd` < `atual_rd` (−0,26) sem o redirect ter mudado — suspeita sobre
`replicas_todo_ip`, a conferir nos cenários em que nenhum dos dois agiu. A análise passou a separar os
cenários em que o oráculo agiu e a medir o ruído nos runs em que ele não agiu (são o A0 de novo).

**Decisão (1/1, 19h40):** o port hopping que remapeia entra na branch principal
(`feat/v2-extracao-features-acoes`, merge de `feat/v3-defesas-reforcadas`). `configs/step_timing_v3_defesas.yaml`
passa a ligar SÓ ele; banda (passo 25%) sai por atrapalhar, réplicas para UDP/ICMP ficam desligadas até
conferir a suspeita. Atenção: o melhor caso de 1/1 rodou a `forte` antiga (as três mudanças); um
melhor caso novo com esta config não é comparável linha a linha com aquele. Tudo é opcional: sem a chave
`defesas:`, as ações são as de sempre e os dados v3 seguem válidos.

### 11.1 Tempo: por que a defesa reativa não alcança o ataque (1/1, 19h40)
`phase_plan` define as fases em segundos de captura (janelas de 2,5 s): nos 350 cenários de treino a
fase 'durante' tem **1 janela em 159 (45%), 2 em 120 (34%), 3 em 71 (20%)**. Cada janela dura 7,5 s
no relógio (2,5 s medidos + 5 s de folga), então o ataque dura 7,5–22,5 s. A defesa reativa só decide
depois de ver a 1ª janela do ataque: com 1 janela, não há o que defender. Além disso só 2,5 s de cada
7,5 s são medidos (a sonda roda o tempo todo, mas o SLA só olha a janela). Duração do ataque e fases são
decisão do autor.

## 12. Proposta v4: formulação e validação em etapas (1/1, 19h55 — critérios fixados ANTES de rodar)

**Diagnóstico que motiva (seções 10–11):** a mixture empata com o A0 com qualquer duração de ataque
(média AD − A0 = −0,01 / +0,05 / +0,02 com 1 / 2 / 3 janelas de ataque); o oráculo reativo não alcança o
ataque em 45% dos cenários (1 janela); onde alcança, o port hopping que remapeia deu +0,61 e o redirect
+0,30 (n = 8, ICs cruzando 0); o deslocamento fracionário do início do ataque cria janelas curtas
(ex.: 0,67 s) e pode eliminar o slot antes do ataque.

**Mudanças propostas:**
- **C1 Defesa:** `defesas.port_hopping: remapear` (já no código; só ela — banda 25% e réplicas UDP/ICMP fora).
- **C2 Tempo:** fases em janelas inteiras; deslocamento do início do ataque em janelas inteiras; no mínimo
  1 janela cheia antes e 1 depois do ataque (decisão do autor); ataque de 3 a 6 janelas (a confirmar).
- **C3 Medição (opcional, braço de piloto):** janela de SLA de ~5 s começando ~2 s depois da ação, em vez
  de 2,5 s (mais amostras, pulando o transiente). Não testado; o passo curto de 5 s piorou o ruído antes.

**Etapa 1 — melhor caso com poder (~1,5 h), a defesa funciona quando há tempo?**
30 cenários de TREINO com ≥ 2 janelas de ataque e custo do ataque ≥ 0,61 (critério só de 00/A0),
estratificados por tipo de ataque. Por cenário: 00, A0 e o oráculo com `atual_ph`, `forte_ph` (só C1) e
`atual_rd`, na rep 0, **ordem dos runs sorteada** por cenário.
*Passa* se alguma ação tiver ΔSLA médio contra o A0 ≥ 0,24 (0,5× o ruído) com IC 95% > 0.
*Se nenhuma passar:* parar — com tempo e alvo certos as ações não defendem; o problema é o catálogo
de ações, não o tempo, e a recoleta não se justifica.

**Etapa 2 — piloto de tempo (~2–3 h), o tempo novo mede bem?**
20 cenários de treino com as fases de C2. Por cenário: 00, A0, A0 gêmeo (mesma semente) e o oráculo
`forte_ph`; braços C2 (medição atual de 2,5 s) e, se o autor quiser, C2+C3.
*Passa* se: (a) o ruído POR JANELA dos gêmeos não piorar em relação à v3 (dp 0,13–0,19 por janela; os
episódios ficam mais longos, então a comparação é por janela); (b) o oráculo agir em ≥ 90% dos
cenários; (c) o custo mediano do ataque ficar ≥ 2× o ruído do episódio; (d) o efeito do `forte_ph`
não cair em relação à etapa 1. Entre os braços que passarem, fica o de menor ruído por janela.

**Etapa 3 — coleta v4 (~25–30 h), só se 1 e 2 passarem.**
Config escolhida, 500 cenários × (00, A0, 3 AD mixture), split refeito se os ids mudarem.
*Antes de treinar:* revisão (`validar_coleta`) aprovada e aprendibilidade no treino com veredito
APRENDÍVEL ou FRACO (se NÃO, não treinar: reportar). Depois, treino com os λ_op da seção 10.5,
validação (seleção) e teste (100, uma vez). A v3 fica como linha de base.

**Etapa 1 implementada (1/1, 20h05):** `melhor_caso.py escolher --min-durante 2 --total 30 --saida
configs/melhor_caso2_ids.json` e `melhor_caso.sh --etapa1` (runs `atual_ph,forte_ph,atual_rd`, ordem do A0 e
dos runs sorteada por cenário, saída `runs_mc2/`). A config `forte` é a nova (só o port hopping que remapeia).
Decisões do autor para a etapa 2: depois do ataque ≥ 2 janelas; ataque de 3 a 6 janelas; o braço C3 entra.

**Etapa 2 implementada (1/1, 20h25):** `fases_em_janelas` (scenarios.py; chave de mesmo nome na config de
tempo): duração do ataque sorteada por CENÁRIO em [3, 6] janelas, início por REPETIÇÃO com 1–2 janelas
cheias antes, depois = 2 + (2 − antes) ≥ 2; episódio de 7–10 janelas, todas inteiras. Configs
`step_timing_v4_c2.yaml` (medição 2,5 s + folga 5 s) e `step_timing_v4_c3.yaml` (medição 5 s + folga 2,5 s),
ambas com o port hopping que remapeia. `scripts/piloto_tempo.py` / `piloto_tempo.sh`: por cenário e braço,
00, A0, A0 gêmeo e oráculo `forte_ph`, ordem sorteada. Definição fixada agora para o critério (c): o
"ruído do episódio" é a mediana de |A0 gêmeo − A0| (como no C9 da revisão). Critério (e) acrescentado
antes de rodar: ≤ 5% das janelas com o ritmo atrasado (a folga da c3 é menor).

**Revisão do plano (1/1, 21h15, decisão do autor):** o piloto de tempo completo (etapa 2, ~2 h) sai — a C2
não muda a medição (2,5 s + 5 s de folga), então o ruído por janela e o ritmo devem ser os da v3, e o
oráculo age por construção (ataque ≥ 3 janelas); os gêmeos e o monitor da coleta vigiam o ruído desde
as primeiras horas. No lugar, um **teste rápido de funcionamento** (`scripts/teste_v4.py`, ≤ 30 min: 1
cenário por máquina, 00/A0/oráculo `forte_ph`). A C3 fica fora. **Ataque de 3 a 4 janelas**
(`configs/step_timing_v4.yaml`: 1–2 antes, 3–4 de ataque, ≥ 2 depois = 7–8 janelas; a v3 já rodava 7 por
causa do deslocamento fracionário, então o custo de tempo por run fica perto do da v3). A coleta v4 só
começa se a etapa 1 passar e o teste rápido der FUNCIONA.

### 12.1 Resultado da etapa 1 (1/1, 21h50): NÃO PASSOU — a coleta v4 não foi disparada
30 cenários de treino com ≥ 2 janelas de ataque (22 com 2, 8 com 3); o oráculo agiu em 30/30.
ΔSLA contra o A0 (mesmo cenário e semente): `forte_ph` **+0,179 [−0,039, +0,397]** (0,37× o ruído; vence
22/30), `atual_ph` −0,087 [−0,216, +0,042], `atual_rd` −0,178 [−0,497, +0,142]. Critério (≥ 0,24 com IC > 0):
nenhuma ação passa. O port hopping que remapeia é melhor que o atual (+0,266 [+0,038, +0,495]) e ajuda em
TCP (+0,81) e POST (+0,49), mas o efeito da MELHOR defesa possível (detecção perfeita, alvo certo, tempo)
é ~0,4× o ruído por episódio — pequeno demais para justificar a coleta v4 como estava planejada. O
+0,30 do redirect no 1º melhor caso (n = 8) não se repetiu.

**A carga da CPU não explica o dano** (`scripts/carga_por_ataque.py`): A0 − 00 na mesma janela, fases
'durante'/'depois', aumento mediano de load1/CPUs entre −0,013 e +0,014 em todos os tipos de ataque;
carga máxima mediana do A0 0,19–0,28; ρ(aumento, custo) = +0,15. O dano dos ataques é de rede/servidor,
não da CPU compartilhada do emulador (dentro do que o load1, média de 1 min, enxerga). Por que o
`forte_ph` não ajuda contra SYN/STRESS fica em aberto (n = 4 por tipo; congestionamento antes da borda é
hipótese, não verificada).

**Próximos passos (recomendação):** terminar a validação da v3 (resultado principal: DT × mixture com as
ações atuais); tratar os diagnósticos (ruído/teto, ataque curto, ações fracas) como resultado; catálogo de
defesas mais forte como trabalho futuro, com o melhor caso como portão antes de qualquer coleta nova.

## 13. Catálogo completo da v4: defesa contra ataques volumétricos (1/1, 22h30 — fixado ANTES de rodar)

UDP e ICMP usam o IP real do atacante (só o SYN sorteia a origem) e o Snort tem regras por origem para os
dois (`ddos.rules`, `track by_src`). Duas ações novas (decisão do autor: as duas), só com
`defesas.filtro_origem`:
- **filtrar_origem (A):** descarta, no switch de ENTRADA de cada origem que o Snort marcou mandando tráfego
  para o VIP do grupo (na janela que acabou), o tráfego dela para esse VIP. Risco real: um cliente marcado
  por engano é bloqueado.
- **limitar_origem (B):** limita a taxa de saída dessas origens na porta de acesso (`tbf`,
  `limite_origem_mbps`, 1 Mbit/s; a sonda usa ~4 kbit/s).
Cada origem é tratada uma vez (filtro ou limite); rollback desfaz. As duas ficam no FIM do vocabulário
(`learning/actions.py`); `load_model` carrega os modelos da v3 com as linhas novas zeradas.
**Pendente para o treino da v4:** `feasible_actions` (catálogo offline) ainda não reconstrói essas
ações — os recursos gravados precisam passar a dizer quando havia origem marcada.

**Melhor caso v4** (`melhor_caso.sh --v4`; também é o teste de funcionamento do tempo novo): 35
cenários de treino com o ataque visível (custo ≥ 0,61 na v3, só 00/A0), 5 por tipo de ataque; por cenário,
com `configs/step_timing_v4.yaml` (ataque de 3–4 janelas): 00, A0 e oráculos `v4_ph`, `v4_fo`, `v4_lo`,
ordem sorteada, rep 0. **Critério:** o ORÁCULO COMBINADO — port hopping nos ataques por conexão e SYN
(TCP, HTTP, POST, STRESS, SYN), filtro nos volumétricos (UDP, ICMP) — com ΔSLA médio contra o A0 ≥ 0,24
e IC 95% > 0 em todos os cenários juntos. Passa → coleta v4. Não passa → fechar com a v3 e os diagnósticos.

### 13.1 Limpeza e C3 (1/1, 22h45, decisão do autor)
**Entra na v4:** a medição de 5 s por janela com 2,5 s de folga (C3; `configs/step_timing_v4.yaml`:
`capture_window_s: 5.0`, `processing_budget_s: 2.5`; o passo continua 7,5 s). Não foi testada antes; o
melhor caso v4 ganhou um gêmeo do A0 por cenário (`--gemeo`) para medir o ruído por janela (v3: 0,157) e
o ritmo (≤ 5% de janelas atrasadas) junto com as defesas.
**Removido do código (fica no histórico do git):** passo/teto de banda configuráveis (`bw_passo`,
`bw_teto`), réplicas para UDP/ICMP (`replicas_todo_ip`), A0 por repetição (`--a0-reps`), as regras de soma
robusta (`reduzir_ruido.py`), o piloto de tempo (`piloto_tempo.py/.sh`, configs `step_timing_v4_c2/c3`), o
teste rápido (`teste_v4.py`, substituído pelo melhor caso v4) e a config `step_timing_v3_defesas.yaml`.
`melhor_caso.sh` passou a rodar só o melhor caso v4; a análise continua lendo os runs `forte_*` antigos.
**Fica:** port hopping que remapeia, fases em janelas inteiras, filtrar/limitar origem (todos opcionais
por config) e as ferramentas de diagnóstico (validar_coleta, aprendibilidade, custo_ataque,
efeito_por_janela, carga_por_ataque, melhor_caso + oráculo).

## 14. Coleta v4 preparada (1/1, 23h — só dispara se o melhor caso v4 passar)
- **Split** `configs/split_v4.json`: os MESMOS 350/50/100 da v3 (decisão do autor, 22h56: treino completo).
- **Reps:** 5 AD (mixture) por cenário (decisão do autor; mais combinações de ações por cenário).
- **Paralelismo:** BOOK 3, pc4 2, mint35 1 simulações (o processamento ficou 17–106× mais rápido desde que
  2 estouravam a CPU; com 1 simulação as máquinas ficam em ~20–30% de CPU).
- **Regra fixada antes:** nas primeiras ~2 h, por máquina, se a mediana de |ruído A0| dos gêmeos passar de
  1,15 × 0,306 = 0,352 ou o ritmo passar de 5% das janelas atrasadas, a máquina volta para 1 simulação
  (`echo 1 > coleta_v4.slots` e reiniciar a sessão). `scripts/ver_coleta_v4.sh` mostra o veredito por máquina
  (`monitor_coleta juntar --regra-v4`). Os 4 primeiros cenários de cada máquina têm gêmeos, para o veredito
  sair cedo.
- **Disparo:** `scripts/coleta_v4.sh` (fila `queue_v4` na mint35, saída `runs_v4/`).
- **Pendente antes de TREINAR na v4:** `feasible_actions` reconstruir filtrar/limitar origem a partir dos
  recursos gravados (hoje o catálogo offline não as conhece).
- **Encadeamento (1/1, 23h):** `scripts/depois_de.sh` espera a sessão tmux `val` (validação da v3) e o
  `rollout_dt` terminarem em cada máquina e então dispara `melhor_caso.sh` (melhor caso v4) nela. A coleta v4
  NÃO é encadeada: depende do resultado do melhor caso.

- **Encadeamento completo (decisão do autor, 1/1 23h10):** em cada máquina, validação da v3 → melhor caso v4
  → coleta v4, sem esperar a análise (para não deixar as máquinas ociosas de madrugada). O melhor caso
  continua valendo como portão: se disser NÃO PASSA, a coleta v4 é parada e seus dados não são usados.
- **Regra de paralelismo automática:** `scripts/vigia_v4.py` (iniciado pelo `coleta_v4.sh`, log em
  `vigia_v4.log`) confere a regra a cada 20 min nas primeiras 3 h; se estourar, escreve 1 em `coleta_v4.slots`
  e o escalonador (`schedule --slots-arquivo`, relido a cada vaga) para de lançar até sobrar 1 simulação —
  sem matar o que já está rodando.

## 15. port_remap separado e mixture com as respostas novas (1/1, 23h20 — antes da coleta v4 começar)
Na validação da v3 (25 cenários), o DT líder (`l015p95`, +0,25 [+0,05, +0,46] de ΔSLA sobre a mixture; 6/6
modelos com λ_op > 0 positivos, 4 com IC > 0) só usa port_hopping + rollback — o port hopping que REINICIA
o serviço. A v4 trocaria essa ação pelo remapeamento; decisão do autor: manter as duas.
- **port_hopping** volta a ser sempre o de sempre (reinicia); **port_remap** é ação própria (`defesas.port_remap`;
  a porta pública muda e só os clientes do grupo passam). `step_timing_v4.yaml` liga `port_remap` e
  `filtro_origem`. Vocabulário: `port_remap` no fim (13 ações).
- **Mixture:** no modo "rules", a resposta a um alerta é sorteada entre as disponíveis para o grupo
  (port_hopping, port_remap, filtrar_origem, limitar_origem), para os dados da v4 terem exemplos de todas.
  Com a config da v3 só existe o port_hopping e nada muda (sem sorteio: mesmo comportamento e mesma
  sequência aleatória). A mixture da v4 fica um pouco diferente da da v3 — comparação entre versões é pelo DT.
- **Melhor caso v4:** runs `v4_ph` (reinicia), `v4_pr` (remapeia), `v4_fo`, `v4_lo`. O oráculo combinado fixado
  na §13 ("port hopping que remapeia" nos ataques por conexão e SYN) passa a ser o `v4_pr`; o `v4_ph` é extra.

## 16. Reinício realista do port_hopping (1/1, 23h35 — decisão do autor, entra no melhor caso v4 e na coleta v4)
O port_hopping reinicia o serviço (é o que o DT líder da v3 aprendeu a usar), mas no emulador o servidor novo
subia ANTES de o velho cair: reiniciar não custava nada. Com `defesas.reinicio_s` (v4: 4 s), o reinício
derruba os servidores, aponta a borda para a porta nova e só sobe os novos `reinicio_s` depois (sem travar o
passo): o serviço fica fora do ar e o custo aparece no SLA medido, sem peso arbitrário. Vale também para o
rollback de um port_hopping. Por que 4 s: na v4 a janela de 5 s começa ~2 s depois da ação; uma pausa menor
que isso quase não apareceria na medição. Sem a chave (v3), tudo como antes.
A análise de custo por tipo de ação na recompensa (retreinar a v3 com o reinício custando mais) fica como
alternativa offline, sem coleta.

## 17. Resultado do melhor caso v4 e coleta v4 recomeçada (2/1, 09h40)

**Melhor caso v4** (20 dos 35 cenários: mint35 8 + pc4 12; a BOOK não rodou a parte dela, então faltam
~15 cenários, a maioria de topologia grande — limitação registrada). Config C3 (5 s + 2,5 s).

| Oráculo (todos os cenários) | ΔSLA vs A0 | vence |
|---|---|---|
| port_remap | +0,788 [+0,356; +1,219] | 14/20 |
| limitar_origem | +0,404 [−0,007; +0,814] | 13/20 |
| port_hopping (reinício de 4 s) | +0,069 [−0,142; +0,279] | 12/20 |
| filtrar_origem | −0,281 [−0,776; +0,213] | 8/20 |
| **combinado** (port_remap nos por conexão/SYN, filtro nos volumétricos) | **+0,738 [+0,284; +1,192]** | 15/20 → **PASSA** (≥ 0,24 com IC > 0) |

Por tipo (n = 2–4 por célula): port_remap ganha em todos os ataques por conexão (+0,66 a +2,36); contra os
volumétricos o melhor é limitar_origem (ICMP +1,15, UDP +0,54). No SYN o filtro dá −1,80: as origens são
falsas, então as únicas marcadas que existem na rede são clientes legítimos — custo real do bloqueio.

**Bug encontrado e corrigido (bf9ad22f):** as origens já filtradas ficavam numa lista única da rede; filtrar
o atacante no 1º grupo tirava o filtro das opções do 2º (o limite, que age no host, não sofria). Agora o
filtro vale por (grupo, origem) e o limite por origem; o rollback do filtro tira só os próprios descartes.
Explica o filtro ≈ 0 nos volumétricos. Os runs da coleta v4 já feitos usaram o código com o bug.

**Ritmo: 11,9% de janelas atrasadas** (critério: ≤ 5%) — mint35 3,9%, pc4 18,8% (mesmo sem defesa, 13,8%).
`scripts/atrasos_ritmo.py`: na pc4, atrasos comuns de 0,4–1,7 s (folga curta) e, num cenário grande
(9f49e9abcd5d089c: STRESS, 53 hosts, 6 grupos), 7–14 s em TODOS os runs, nas janelas de ataque: carga de 8 a
17 numa máquina de 8 núcleos; sonda 7,1 s (em vez de 5), recorte da captura 6 s, Snort 5,8 s (166 mil
pacotes). É falta de CPU, não código lento (captura contínua e processamento rápido já estavam ligados).
O recorte da captura é exato, então o SLA da janela continua certo; o atraso estica o episódio.

**Decisões do autor (2/1 09h40):**
* **Tempo da v3 na v4:** captura 2,5 s + folga 5 s (passo 7,5 s, como a v3; ritmo de 0,88% na coleta v3).
  Alternativa descartada por tempo: 5 s + 4,5 s (passo 9,5 s). Ressalvas: (1) o melhor caso que passou foi
  medido com 5 s de captura; (2) com a ação imediata, a pausa de 4 s do port_hopping cai quase toda no
  intervalo entre janelas (fora da medição), como na v3. Fases, duração e potência do ataque: sem mudança
  (o ataque continua com 3–4 passos de 7,5 s).
* **Porte por máquina:** a pc4 e a mint35 só pegam cenários pequenos (`strata.size = small`, 221 dos 500);
  a BOOK pega qualquer um, os maiores primeiro (279 grandes). `queue_v2 init` grava o porte;
  `schedule --tamanho small`.
* A coleta v4 recomeça do zero (fila `queue_v4` recriada; os runs da C3 ficam em `runs_v4_c3_descartado`).
  Regra do vigia e critérios de `validar_coleta.py` sem mudança.

**Ação antes da janela (2/1 09h48, decisão do autor):** com o tempo da v3 e a ação imediata, a pausa de 4 s
do port_hopping caía quase toda entre as janelas (≤ 0,5 s dentro da medição), e o reinício voltaria a sair de
graça. `action_timing: window` (o modo antigo, código já testado): a ação entra logo antes da janela. O reinício
derruba a janela seguinte inteira — exagera (na realidade ~53% do passo), mas na direção certa. As demais ações
(port_remap, filtro, limite, redirect, banda: regras de rede, valem em ms) quase não mudam. Alternativa
descartada por tempo: sonda ligada no passo inteiro (medição exata, mas muda o SLA em relação à v3).

## 18. A v4 é a coleta definitiva? Conferência no meio da coleta (2/1, 13h — critérios fixados ANTES de rodar)

**Por que:** às 12h59 (60 cenários, 17 pares de gêmeos) a mediana de |ruído A0| subiu para 0,499 e a regra do vigia
baixou a BOOK (0,723) e a pc4 (0,516) para 1 simulação. Mas a comparação do vigia com a v3 (0,306) não é justa:
(1) a BOOK agora só pega cenários GRANDES, e o ruído cresce com o tamanho da rede (ρ = +0,48 com o nº de hosts);
(2) o ataque da v4 dura 3–4 janelas (v3: 1–3), então o ruído do episódio soma mais janelas. O 00 e o A0 não têm
ações, então as mudanças das ações não entram nessa conta. A regra do vigia já agiu e não muda.

**Teste** (`scripts/comparar_v3_v4.py`, gêmeos da v3 e da v4 das três máquinas):
* **R1** ruído POR JANELA do A0, por porte (small/large): v4 ≤ 1,2 × v3, em cada porte com ≥ 5 pares dos dois lados;
* **R2** sinal do ataque ÷ ruído do episódio (medianas): v4 ≥ v3, no geral;
* **R3** as ações novas estão nos dados: port_remap, filtrar_origem e limitar_origem, cada uma em ≥ 5% dos AD da v4.

**Leitura fixada antes:** tudo passa → a v4 segue como coleta definitiva (os portões finais continuam: `validar_coleta`
aprovado e aprendibilidade ≠ NÃO). R1 falha → a medição piorou de verdade no mesmo porte: investigar a máquina/
paralelismo antes de seguir. R2 falha → o ataque mais longo não deixou o ataque mais visível que na v3. R3 falha →
a mixture quase não usa as ações novas: o DT não teria exemplos (corrigir a mixture antes de coletar mais).
Sem dado suficiente em R1 → repetir com mais gêmeos.

### 18.1 Resultado e hipótese (2/1, 13h10 — teste fixado ANTES de coletar os dados dele)
`comparar_v3_v4`: **R1 FALHA nos grandes** (ruído por janela do A0 1,64× a v3; pequenos 1,10× PASSA), R2 PASSA no
geral (4,0× × 2,9×; pequenos 10,1× × 4,9×, grandes 0,8× × 2,1×), R3 PASSA (cada ação nova em ~40% dos AD).
Detalhe dos 8 pares grandes da v4: todos na BOOK, 74–75 hosts; o ruído sobe também no **00** (sem ataque e sem
ação: por janela 0,17 × 0,075 nos grandes da v3 na BOOK) e na fase 'antes'. O que isso descarta:
* **ataque mais longo e ações novas:** o 00 não tem nenhum dos dois;
* **paralelismo:** os grandes da v3 na BOOK rodaram com 2 simulações e ruído baixo; na v4 o ruído continua com 1
  (poucos pares);
* **config:** entre v3 e v4, para um 00 só mudam `action_timing`, `fases_em_janelas` e `defesas`, que não agem sem ação.
O que sobra: **todos os gêmeos da v3 rodaram de madrugada** (BOOK 01h–07h; o único grande da v3 de dia na BOOK,
12h12, também teve o 00 ruidoso: 0,248) e **todos os da v4 de dia**, na BOOK em uso (o lado Windows — navegador,
energia, temperatura — não aparece na carga do WSL).

**Teste (H_dia):** gêmeos dos cenários grandes na BOOK terminados entre 23h e 7h, com a BOOK parada, na tomada e em
desempenho máximo. Para ter pares suficientes numa noite, a BOOK passa a 30% de gêmeos (`coleta_v4.gemeos`; a escolha
continua sorteada pelo id, antes do resultado). **Critério:** com ≥ 5 pares noturnos, ruído por janela do A0 dos
grandes ≤ 1,2× a v3 (0,103) → a causa é o uso de dia: a v4 fica confirmada, e os cenários grandes feitos de dia na
BOOK (identificados pelo horário, não pelo resultado) são refeitos à noite no fim da coleta. Se a noite continuar
> 1,2× → a causa é da v4 nos grandes: parar os grandes e testar a config da v3 × v4 em 00 gêmeos antes de seguir.

### 18.2 Devolver os grandes feitos de dia já esta noite (2/1, 13h20, decisão do autor)
Em vez de esperar o resultado de H_dia, os cenários GRANDES que a BOOK rodou de dia (7h–23h de 2/1) voltam para a
fila hoje à noite (`scripts/devolver_por_horario.py`) e são refeitos com a BOOK parada. Escolha por condição
(máquina + porte + horário), nunca pelo resultado: os que "pareciam ruins" não são escolhidos à parte (§10.6).
Nada é apagado: as pastas vão para `runs_v4_devolvidos_dia/` (os gêmeos de dia servem para comparar dia × noite
nos MESMOS cenários). Se H_dia for confirmada, os refeitos entram no treino e os de dia ficam de fora. Se for
refutada, o problema é da v4 nos grandes, e os grandes param de qualquer jeito (§18.1) — devolver cedo não piora
esse caso. Para a BOOK do dia seguinte: enquanto H_dia não for decidida, ela só roda os grandes à noite.
Registro do Windows (`typeperf`: CPU total, desempenho do processador, RAM livre, a cada 30 s) para cruzar com o
horário dos gêmeos: é a medida da condição, não só o horário.

### 18.3 Janela sem uso e instabilidade do 00 em todos os cenários (2/1, 13h25)
O autor ficou fora entre ~11h45 e ~13h15 (BOOK sem uso). Só 1 par de gêmeos grande caiu nessa janela (12h24): o 00
continuou ruidoso (0,157 por janela contra ~0,075 na v3), o que enfraquece "uso pelo autor" como causa — mas é 1 par.
Medida com mais poder (`scripts/instabilidade_00.py`): em TODO run 00 (sem ataque e sem ação), a média de
|SLA(t) − SLA(t−1)| entre janelas vizinhas — uma por cenário, centenas na v3 e na v4, com máquina, porte e hora.
Leitura fixada antes: se os grandes da v4 na BOOK durante a janela sem uso ficarem ≤ 1,2× os grandes da v3 na BOOK e os
em uso acima disso → o uso explica; se os dois ficarem acima → não é o uso (ver hora do dia / estado do notebook);
se os da v4 na BOOK ficarem ≈ v3 em qualquer horário → a instabilidade é só dos gêmeos (poucos pares) e R1 deve ser
refeito com mais pares.

### 18.4 Resultado da instabilidade do 00 (2/1, 13h20): o uso da BOOK NÃO é a causa
Média de |SLA(t) − SLA(t−1)| nos runs 00 (mediana entre cenários):

| | v3 | v4 |
|---|---|---|
| BOOK, grandes | 0,064 (n=108) | 0,076 (n=24) — 1,19× |
| BOOK, grandes, 7h–12h | 0,063 (n=46) | 0,072 (n=17) |
| BOOK, grandes, 12h–18h | 0,088 (n=12) | 0,079 (n=7) |
| BOOK v4, grandes, sem uso (11h45–13h15) × em uso | — | 0,079 (n=9) × 0,072 (n=15) |
| pc4, pequenos | 0,124 (n=14) | 0,132 (n=22) |
| mint35, pequenos | 0,122 (n=125) | 0,081 (n=24) |

Leitura (fixada em §18.3): a v4 na BOOK fica ≈ v3 no mesmo horário, e sem uso ≈ em uso → **não é o uso** e a
medição limpa da v4 nos grandes não piorou; o R1 que falhou veio de 8 pares de gêmeos e deve ser refeito com mais
pares. Observação à parte: na v3, a tarde (12h–18h, fim da coleta) foi mais instável nas duas máquinas (BOOK 0,088 ×
0,060 de madrugada; pc4 0,163 × 0,112) — horário ou horas seguidas de coleta; acompanhar.
**Decisões:** (1) a devolução dos grandes de dia (§18.2) fica CANCELADA — a condição não está associada a medição
pior; os 24 cenários ficam. (2) A BOOK segue com 30% de gêmeos esta noite só para o R1 ter pares suficientes; volta
a 5% depois. (3) R1 refeito amanhã cedo com todos os pares (`comparar_v3_v4`), mesma regra.

### 18.5 Parcial das 13h20–14h50 (2/1)
Gêmeos novos (4, todos grandes na BOOK): ruído por janela do A0 1,20× a v3 (no limite; n = 4), **00 por janela 0,071 ×
0,087 na v3 (melhor)**, sinal ÷ ruído 6,1× × 2,1× nos grandes da v3. O ruído extra está nas janelas DURANTE o ataque
(0,153 × 0,099) e concentrado no STRESS (o par ruidoso: |ruído A0| 0,92, sinal 0,79) — variabilidade do próprio
ataque, não da medição (o 00 está limpo); ataque fica como está (decisão do autor). Instabilidade do 00 desde 13h20:
BOOK grandes 0,079 × 0,064 (v3 à tarde: 0,088), mint35 0,100 × 0,122, **pc4 0,175 × 0,124** — o mesmo efeito da tarde
que a pc4 teve na v3 (0,163 × 0,112 de madrugada). Leitura: nada indica a v4 pior que a v3 nas mesmas condições; a
medição piora à tarde nas duas versões (suspeita: calor). O horário de cada run fica gravado (pode entrar como
covariável na análise). R1 oficial amanhã, com os pares da noite.

### 18.6 Energia da pc4 alterada no meio da coleta (2/1, ~14h58)
O autor mudou o plano de energia da pc4 (Windows): estado mínimo do processador na tomada 90% e gráficos em
desempenho máximo. É mudança de CONDIÇÃO com hora marcada: os runs da pc4 antes e depois de ~14h58 podem ser
comparados (`instabilidade_00 --desde`), e a hora de cada run fica gravada. Nenhum run é escolhido pelo resultado.

### 18.7 As ações pioram o SLA na coleta v4 (2/1, 16h30)
`efeito_acoes_v4` (124 cenários, 619 AD): dentro do cenário, com a ação durante o ataque − sem resposta:
port_hopping −0,35 [−0,54; −0,16], filtrar_origem −0,47 [−0,69; −0,27], port_remap −0,09 [−0,26; +0,09],
limitar_origem −0,04, combinado −0,03 — o oráculo dava +0,79 / +0,74. Aprendibilidade (tabela por ataque × ação
dominante), MESMOS cenários: na v3 a mixture fica ≈ 0 ou positiva (SYN replica_increase +0,15; UDP replica +0,56;
STRESS port_hopping +0,27); na v4 quase tudo negativo, até ações sem bloqueio (SYN replica_increase −1,24, rollback
−1,28; UDP replica −0,53). Suspeitas: (a) filtro em falso positivo; (b) reinício de 4 s; (c) ação logo antes da
janela (transição medida). `scripts/transiente_acoes.py` separa: Δ dos runs sem filtro e sem port_hopping, e o
perfil janela a janela (t, t+1, t+2) depois de cada ação, na rep 0.

### 18.8 Resultado: a medição está sã; o custo vem do filtro e do reinício (2/1, 16h45)
`transiente_acoes` (124 cenários, 620 AD). TESTE 1 — Δ do episódio: runs sem filtrar_origem e sem port_hopping
**−0,047 [−0,148; +0,052] (n=171) ≈ 0, como a v3**; com filtrar_origem −0,609 (n=268); com port_hopping −0,496
(n=303). TESTE 2 — perfil janela a janela (rep 0): só o port_hopping tem a janela da entrada bem pior (t −0,24 ×
t+1 −0,09: a pausa de 4 s, como desenhado); filtrar_origem fica negativo e PERSISTENTE (−0,18/−0,14/−0,13: bloqueio
de clientes legítimos marcados pelo Snort); as demais ações não mostram transição medida (port_remap −0,06/−0,09/−0,01;
limitar_origem +0,01/+0,04/+0,03; réplica +0,01/−0,07/−0,07). Leitura (§18.7): (c) descartada — o momento da ação
não pune as ações em geral; o prejuízo é de (a) filtro em falso positivo e (b) reinício, custos reais. A mixture usa
um dos dois em 72% dos runs AD. Aprendibilidade nos mesmos 124 cenários: v3 R² +0,013, ganho −0,12 (p 0,90), FRACO;
v4 R² +0,050 (p 0,02), ganho +0,08 (p 0,29), FRACO. **Nos dados, nenhuma ação ajuda de forma confiável** — o DT
aprenderia a evitar o filtro e o reinício, mas não teria exemplos de defesa que melhora o SLA (o oráculo mostrou que
existem: port_remap +0,79 nas vítimas certas, no começo do ataque).

### 18.9 Média ruim ou falta de bons exemplos? (2/1, 16h55 — leitura fixada antes)
`scripts/bons_exemplos.py`: distribuição de Δ dos AD por grupo (com port_remap / limitar_origem durante o ataque, com
e sem filtro/reinício no run) contra duas réguas do acaso: o ruído dos gêmeos do A0 (± diferença, mesma semente) e os
runs sem nenhuma resposta ao alerta. Leitura: fração de runs com Δ > +1,0 claramente maior que a das réguas → há bons
exemplos (o DT, condicionado num retorno alto, tem o que imitar; o especialista vira reforço, não necessidade); igual
ou menor → os "bons" são sorte e faltam exemplos (o especialista é necessário). Ressalva: reps ≥ 1 têm semente de
tráfego diferente do A0, então o ruído dos gêmeos subestima o acaso para elas; a régua "sem resposta" inclui isso.

### 18.10 Resultado: faltam bons exemplos (2/1, 16h51)
Fração de runs com Δ > +1,0: acaso (gêmeos) 7,4%; sem resposta 3,0%; port_remap sem filtro nem reinício 6,0% (Δ > +0,5:
26% × 22% do acaso; mediana +0,12 × −0,15 dos sem resposta); limitar sem filtro nem reinício 5,3%; todos os AD 4,3%.
Nenhum grupo passa do acaso nos ganhos grandes. Os 12 melhores runs não têm padrão de ação, e 4 deles são do mesmo
cenário (3d590390, ICMP, reps 1–4): um A0 de azar faz todos os AD daquele cenário parecerem ganho — o Δ usa um A0 só.
Leitura (§18.9): **faltam exemplos de defesa boa nos dados**; port_remap e limitar sem filtro/reinício ficam um pouco
acima dos sem resposta (Δ mediano +0,12 e 0,00 × −0,15), mas dentro do ruído. O especialista passa a ser necessário.

### 18.11 Por ação, não por run: a ação ajuda quando cai na vítima durante o ataque? (2/1, 17h — leitura antes)
`scripts/efeito_por_acao.py`: rep 0 (mesma semente do A0), cada ação aplicada vira um caso; efeito = média de
D(t..t+2) − D(t−1), com D = SLA_AD − SLA_A0 por janela; alvo na vítima da janela (verdade gravada) × fora; régua do
acaso = a mesma conta nos gêmeos. Leitura: algum tipo de ação NA VÍTIMA com efeito médio > 0 (IC acima de 0) e fração
de casos > +0,3 bem acima do acaso → existem ações boas nos dados, no lugar certo (o DT pode aprender a mirar; o
especialista vira reforço); senão, faltam (o especialista é necessário).

### 18.12 Resultado por ação (2/1, 16h56)
Efeito por janela (rep 0; acaso dos gêmeos: 8,7% dos casos > +0,3). **Fora do ataque, agir atrapalha:** todas −0,127
[−0,169; −0,087] (port_hopping −0,25, filtrar −0,24, redirect −0,11). **Durante o ataque, ≈ neutro no geral** (na
vítima +0,015; fora +0,035), mas com mais ganhos grandes que o acaso (13–15% × 8,7%). **replica_increase na vítima
durante o ataque ajuda: +0,121 [+0,053; +0,188], 21,7% > +0,3** (STRESS +0,174 [+0,031; +0,294]; POST +0,149 [+0,044;
+0,260]). port_remap na vítima +0,010 (n=24) e limitar_origem na vítima +0,008 (n=19): inconclusivos e longe do oráculo
(que agia na 1ª janela do ataque, com o estado limpo). Leitura: há o que aprender — quando NÃO agir, o que não usar
(filtro, reinício) e uma defesa que funciona (réplica na vítima); faltam exemplos da alavanca mais forte do oráculo
(port_remap/limitar na vítima no começo do ataque).
