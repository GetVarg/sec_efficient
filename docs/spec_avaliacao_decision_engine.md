# Especificação: avaliação com o DT como decision engine (rollout online)

**Projeto:** coord-seg-sla · **Data:** 25/12/2026 · **Status:** núcleo de inferência pronto e validado; laço de rollout no ambiente a plugar (precisa de Mininet).

Complementa `spec_v2_features_acoes.md`. Cobre o passo que o relatório técnico lista
em 7.4 ("Políticas rodam em SmartEnv sobre cenários retidos") e em 7.6 como pendente
("Harness de avaliação no ambiente").

---

## 1. Objetivo
Rodar a política aprendida (DT) como **motor de decisão** no `SmartEnv`, com o ataque
ativo, sobre os **cenários de teste reservados** (não coletados), e avaliar contra os
baselines (A0, regras, aleatório, BC): retorno relativo ao A0, ρ (contenção do dano de
SLA), C_mag/C_dur, dano em grupos não atacados, taxa de intervenção e custo.

## 2. Núcleo de inferência — `coord_seg_sla/learning/decision_engine.py` (PRONTO)
- `load_model(path, device)` — reconstrói o `ManagementTransformer` e carrega o
  `state_dict` salvo por `train_offline` (inclui as escalas ajustadas).
- `DTPolicy(model, scenario, target_return, conditioned=True)`:
  - mantém o histórico de `frames` e das ações escolhidas;
  - `choose(observation, resources, options)` monta o frame da janela atual, pontua o
    catálogo viável (`options`, as mesmas tuplas do treino via `action_indices`) com o
    DT condicionado ao RTG, e escolhe por **argmax**. Retorna uma `Action`.
  - `conditioned=False` reproduz o **BC** (sem o token de retorno).
- **Validado** (sem Mininet): carregando um modelo treinado e reproduzindo um run real
  schema-3, a política escolhe ações **válidas do catálogo** em todos os passos, de forma
  determinística, e o RTG é um parâmetro de condicionamento.

## 3. Integração no ambiente (a plugar — roda numa máquina com Mininet)
O `SmartEnv` já expõe `valid_actions()`, `apply()`, `step()`. O laço de rollout, por
cenário de teste, deve:
1. criar o ambiente do cenário com **ataque ativo** (como no AD);
2. instanciar `pol = DTPolicy(model, scenario, target_return=R)`;
3. a cada decisão: `acao = pol.choose(obs, resources, env.valid_actions())`; `env.step(acao)`;
4. gravar o run (mesmo formato dos AD) para a avaliação offline.

**Ponto de interface:** a `Policy` base recebe só `observation` no `choose`; a `DTPolicy`
precisa também de `resources` (para montar o frame). O laço de rollout tem o estado do
ambiente, então deve passar `resources` junto — é a única extensão de interface.

**Onde roda:** numa máquina com Mininet/OVS (p.ex. a BOOK ou a mint35), **não** no galactus
(que é o nó de treino/GPU). O `model.pt` treinado é copiado para lá. A inferência do DT em
CPU é barata (uma pontuação de catálogo por passo).

## 4. Decisão em aberto (a cravar)
**Retorno-alvo (RTG) na execução.** O relatório (7.4) propõe um **percentil dos retornos
do treino**, varrendo alguns na validação. `target_return` é esse parâmetro em `DTPolicy`.
Sugestão: computar os percentis dos retornos de treino (p50, p75, p90, máximo) a partir
do `dataset_final` e varrer na validação, escolhendo o que maximiza ρ/retorno relativo
sem degradar os grupos não atacados.

## 5. Avaliação (após os rollouts)
Para cada cenário de teste, com os runs do DT e dos baselines:
- **retorno relativo ao A0** (seção 5.4 do relatório) e **ρ** (contenção) — métricas
  principais;
- C_mag, C_dur (magnitude/duração), dano em grupos não atacados, taxa de intervenção;
- **bootstrap pareado por cenário** (10.000 reamostragens, IC 95%) comparando DT vs
  regras/aleatório/BC — como em 7.4.

## 6. Ciclo iterativo (relatório 7.3)
Iteração 0 = treinar BC+DT no coletado (FEITO). Depois: rodar o DT nos cenários de
**treino** e gravar novas trajetórias; avaliar nos 50 de **validação**; reunir e
**retreinar do zero**; repetir até 3 iterações, levando ao teste o de melhor retorno na
validação. O mesmo `DTPolicy` serve tanto para gerar dados (nos cenários de treino)
quanto para avaliar (nos de validação/teste).

## 7. Status
- [x] `decision_engine.py` (DTPolicy + load_model) — pronto e validado.
- [x] Teste de fumaça da inferência.
- [ ] Laço de rollout no `SmartEnv` (máquina com Mininet) — passar `resources` ao `choose`.
- [ ] Varredura do RTG na validação.
- [ ] Agregação das métricas + bootstrap pareado.
