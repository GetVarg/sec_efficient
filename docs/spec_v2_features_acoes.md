# Especificação: generalização da extração de atributos e ações para o dataset v2

**Projeto:** coord-seg-sla (DT offline para contramedidas SLA-aware)
**Data:** 25/12/2026 · **Status:** proposta para revisão (a modelagem é decisão do autor)
**Commit dos dados:** `6bf942e` · **Dados:** `~/dataset_final` (407 cenários, schema de cenário 2, manifest schema 3)

---

## 0. Resumo e decisões já tomadas

O treino do DT está **bloqueado** porque o pipeline de aprendizado (extração de atributos + decodificação de ações) só foi implementado para o **v1** (topologia degenerada: um enlace por grupo), enquanto o dataset é **v2** (topologia geral multi-enlace). O próprio `frame_from_record` recusa cenários v2 com `NotImplementedError`.

Duas decisões do autor registradas nesta rodada:
1. **Decodificação de ação:** espelhar o dado **exatamente como foi gerado** (o destino de `redirect` é o índice da rota candidata, sem reinterpretar).
2. **Documentar tudo** antes de codar — este documento.

A representação-alvo **já está especificada** na Seção 3 do relatório técnico (grafo bipartido grupo↔enlace, 42 e 7 atributos, arestas ativa/alternativa). O que falta é **implementá-la para o v2**; não há escolha de modelagem em aberto além dos poucos pontos da Seção 8.

---

## 1. Diagnóstico (por que o treino parou)

Ao rodar `train_offline.py` nos dados reais, **todos os episódios AD são descartados**. A cadeia de causas, do sintoma à raiz:

1. `paired()`/`build_episode` descartavam 2 das 3 repetições AD (pareamento pela repetição). — **corrigido e validado** (Seção 2.1).
2. `action_indices` decodifica `redirect:<n>` fazendo `names.index('<n>')` (espera nome de classe), mas o dado grava índice numérico → `'1' is not in list`.
3. A trava `0 <= source < 2*len(classes)` assume **#enlaces == #classes**; topologias reais têm mais enlaces (ex.: 15 enlaces, 4 classes) → `bw_*` em enlaces de índice alto são rejeitados.
4. **Raiz:** `frame_from_record` (features.py) levanta explicitamente
   `NotImplementedError("Cenário do dataset v2 (schema 2): a extração de atributos ainda é a do v1 (um enlace por grupo). Generalize features/actions antes de treinar no v2.")`

Ou seja, 2-3 são sintomas da mesma lacuna de 4: a extração v2 não existe. Os testes passam (97) porque usam topologias de brinquedo onde #enlaces == #classes e `redirect` usa nome de classe.

---

## 2. Correções já validadas (independentes da extração v2)

### 2.1 Pareamento com as 3 repetições AD — FEITO
`paired()` passa a parear cada repetição AD ao A0 da mesma **calibração** do cenário (`_cal_key` = id + classes), e `build_episode` relaxa o portão para a mesma calibração. Como há um único A0 por cenário, as 3 reps AD entram.
- Script idempotente: `aplicar_pares_todos_reps.py`.
- Validação: `pytest -m "not vm"` = **97 passed**; teste direto 1 A0 + 3 AD → 3 episódios, 0 descartados.

### 2.2 Decodificação de ação fiel ao dado — PROPOSTA (substitui o `action_indices` atual)
Decisão do autor: espelhar o dado. O catálogo gravado (`valid_actions`) usa triplas `[kind, src, dst]` com:
- `src` = **índice da entidade no frame já direto** (grupos `0..n_groups-1`, enlaces `n_groups..n_groups+n_links-1`);
- `redirect` → `dst` = **índice da rota candidata** do grupo (ex.: `['redirect', 1, 2]` = grupo 1, rota opção 2);
- ações globais (`NOTHING`, `rollback`) → `src = dst = None`.

Novo `action_indices` (sem `names.index`, sem offset `len(names)+`, sem a trava `2*len`):
```python
def action_indices(action, names):
    """Decodifica a ação exatamente como gravada: src e dst são índices inteiros
    já no espaço do frame (grupos, depois enlaces); redirect dst é o índice da
    rota candidata do grupo. Ações globais têm src/dst None."""
    kind, _, destination = action["action_type"].partition(":")
    source = action["entity_index"]
    target = int(destination) if kind == "redirect" and destination != "" else None
    return KINDS.index(kind), source, target
```
**Observação a registrar (consequência de ser fiel ao dado):** sob esta decodificação, `redirect` tem `dst` = índice de rota (0..k), que é pequeno; em `score_actions` isso indexa `entities[dst]` na **região dos grupos** do frame, não um enlace. Isso é consistente entre a ação gravada e o catálogo gravado (ambos passam pelo mesmo `action_indices`), então o treino funciona; mas é uma escolha de representação a confirmar (Seção 8.2).

---

## 3. Estrutura real do dado v2 (observada)

Exemplo real (cenário `d5629020…`, família leaf-core): **4 grupos de serviço, 15 enlaces, 9 switches**.

### 3.1 Observação (`observation` no steps.csv)
- `entity_type`: `["HOST_GROUP"]*4 + ["LINK"]*15` → **19 entidades**.
- `kpi`: 19 linhas × 29 campos. **As linhas de grupo vêm preenchidas; as de enlace vêm praticamente zeradas (placeholder)** → os atributos de enlace **não** saem do kpi do enlace.
- `sla`: 19 linhas (limite/margens).
- `attack_detected`: 19 valores.
- `sla_percentiles`: por classe (`s101..s104`).

### 3.2 Recursos (`resources`)
- `paths[grupo]` = **índice da rota ativa** entre as rotas candidatas do grupo (ex.: `{'s101':1,'s102':0,...}`).
- `bandwidth_mbps[enlace]` = banda por enlace, chaveada pelo **nome do enlace** (`a0-c1`, …, `c3-e0`).
- `replicas[grupo]`, `ports[grupo]`, `phase`, `effective`, `processing_over_budget`.

### 3.3 Cenário (`scenario.network`)
- `links`: lista dos 15 enlaces, cada um `{name, a, b, bw}`, **em ordem fixa** (define o índice global do enlace).
- `groups[g]`: `{access, edge, paths: [[switches...], ...], load_pps, load_size}` — `paths` é a **lista de rotas candidatas** do grupo (sequências de switches).
- `switches`: papéis (access/core/edge).

### 3.4 Catálogo gravado (`valid_actions`) — a verdade-terra
Lista de `[kind, src, dst]`. Exemplo (passo com `redirect:1` do grupo 0):
```
['NOTHING', None, None]
['port_hopping', 0, None] ['replica_increase', 0, None] ['replica_expand', 0, None] ['redirect', 0, 1]
['port_hopping', 1, None] ... ['redirect', 1, 1] ['redirect', 1, 2]
...
['bw_decrease', 4, None] ... ['bw_decrease', 18, None]
```
Confirma: `src` é índice de entidade no frame (grupos 0-3, enlaces 4-18); `redirect dst` é índice de rota candidata.

---

## 4. Representação-alvo (Seção 3 do relatório) e mapeamento das fontes

Cada janela vira um **grafo bipartido**: vértices de **grupo** (42 campos) e de **enlace** (7 campos); arestas grupo↔enlace com a rota atual "ativa" e as demais "alternativas".

### 4.1 Vetor de grupo (42 campos) — reusar a lógica v1
Fonte: a linha `kpi` do grupo + `sla` + `classes` + `replicas`/pool. O código v1 já monta exatamente estes 42 campos; só muda que `n_groups` vem do `entity_type`, não de `len(classes)` (são iguais hoje, mas não se deve assumir). Blocos (ver GROUP_FIELDS): tamanho (1), desempenho dos hosts (12), transações HTTP (10), perda (1), classe SLA one-hot (3), limites (3), margens (3), margens relativas (3), segurança alerta+fração (2), carga/utilização (1), recursos réplicas (3).

### 4.2 Vetor de enlace (7 campos) — RECALCULAR da incidência (não vem do kpi)
Como a linha kpi do enlace é placeholder, os 7 campos saem de `bandwidth_mbps` + incidência de rota + vazão dos grupos, generalizando o cálculo v1 para os enlaces reais. Campo a campo (ordem de `LINK_FIELDS`):

| # | Campo | Fórmula / fonte v2 |
|---|---|---|
| 1 | `bandwidth_bps` (capacidade) | `bandwidth_mbps[nome_do_enlace] * 1e6` |
| 2 | `max_bps` | `10e6` (constante de projeto, enlace de trânsito 10 Mbit/s) |
| 3 | `throughput_bps` (vazão estimada) | soma das taxas dos grupos cuja **rota ativa** passa por este enlace |
| 4 | `utilization` | `throughput / capacity` |
| 5 | `residual_bps` | `max(0, capacity - throughput)` |
| 6 | `groups` (nº grupos na rota) | nº de grupos cuja rota ativa usa este enlace |
| 7 | `hosts` (nº hosts na rota) | soma dos hosts desses grupos |

Taxa por grupo (como no v1): `hosts_do_grupo * throughput_medido_do_grupo` (campo de vazão do kpi do grupo). **A definir** se a taxa usa o throughput medido (kpi) ou o `load_pps` do cenário (Seção 8.1).

### 4.3 Arestas ativa/alternativa
Para cada grupo `g`:
- rota ativa = `network.groups[g].paths[ resources["paths"][g] ]` → sequência de switches → conjunto de **enlaces globais** que ela percorre → arestas `(g, enlace)` marcadas **ativas**;
- as outras rotas candidatas de `g` → seus enlaces → arestas **alternativas**.

Mapear "sequência de switches → enlaces globais": casar pares consecutivos `(sw_i, sw_{i+1})` com `network.links` (por `{a,b}`), obtendo o índice global do enlace. A matriz de arestas passa a ser `n_groups × n_links`.

---

## 5. Decodificação de ação (decisão: fiel ao dado) — ver Seção 2.2
Resumo: `src` e `dst` passam **direto** como inteiros do frame; `redirect dst` = índice de rota; sem `names.index`, sem offset, sem trava de range. A validade do índice é garantida pelo frame de 19 entidades e pelo catálogo gravado (`actions[-1] in options`).

---

## 6. Plano de implementação

### 6.1 `coord_seg_sla/learning/features.py` — `frame_from_record`
1. Remover o `raise NotImplementedError` para schema≠1.
2. `n_groups = entity_type.count("HOST_GROUP")`, `n_links = entity_type.count("LINK")`; validar `entity_type == ["HOST_GROUP"]*n_groups + ["LINK"]*n_links` e `all(mask)`.
3. Loop de grupo (0..n_groups-1): montar os 42 campos como no v1 (usa `obs["kpi"][i]`, `sla`, `classes[name]`, `replicas`).
4. Construir a incidência grupo↔enlace a partir das rotas candidatas (Seção 4.3): `edges` de forma `n_groups × n_links`, marcando rota ativa; guardar também as alternativas (para as camadas espaciais ativa/alternativa).
5. Loop de enlace (0..n_links-1): montar os 7 campos (Seção 4.2) usando `bandwidth_mbps[links[j].name]`, os grupos cuja rota ativa usa `j`, e as taxas por grupo.
6. Retornar `Frame(groups, links, edges)` com `n_groups` e `n_links` reais.

### 6.2 `coord_seg_sla/learning/actions.py` — `action_indices`
Substituir pela versão fiel da Seção 2.2. O `feasible_actions` (reconstrução offline do catálogo) **só é usado no caminho schema-2**; como os dados reais são **schema-3** (catálogo gravado em `valid_actions`), ele não entra no treino atual — manter como está e marcá-lo como "apenas legado v1" no docstring.

### 6.3 `coord_seg_sla/learning/dataset.py` — `paired`
Já corrigido (Seção 2.1).

---

## 7. Plano de validação (antes de treinar de verdade)
Rodar nos dados reais schema-3 (os runs commitados servem de prova; mesmo formato):
1. `build_split` sobre os cenários → **episódios montam, 0 descartados**.
2. Para cada decisão: `target in catalogo` (sem "intervenção fora do catálogo").
3. `fit_scales` + **um passo de treino** (BC e DT) roda sem erro de índice.
4. `pytest -m "not vm"` continua **verde** (97) — os testes v1 não podem quebrar.
5. Checagem de sanidade: distribuição das ações decodificadas bate com a do relatório (Seção 6.6).

Só depois: treino completo (`--mode dt`/`--mode bc`, `--fractions 0.90 0.10 0.0`), com o teste externo já reservado (`reservar_teste.py`).

---

## 8. Decisões (resolvidas nesta rodada)

**8.1 Taxa por grupo no vetor de enlace.** → **Throughput medido** (campo do kpi do grupo, como no v1), fiel ao que o coletor observou. Implementado: `rates[g] = counts[name] * kpi[10]`.

**8.2 `redirect dst` em `score_actions`.** → **Fiel ao dado** (decisão do autor): `dst` = índice da rota candidata, como gravado. Consequência registrada: esse índice é pequeno e, no `score_actions`, indexa a região de grupos do frame. Não quebra o treino; é a interpretação do embedding de destino. Pode ser refinado no futuro sem mudar o dado.

**8.3 Arestas.** → **Bipartido completo** (confirmado pelo `GraphLayer`, que usa `~active` para as alternativas). A `active_edges` guarda só a máscara da rota ativa; as alternativas são o complemento. Resolve o ponto a favor do que o relatório (Seção 3) já descrevia.

**8.4 Hosts por grupo.** → Confirmado nos dados: `host["default_path_switch"]` **é o nome do grupo** (ex.: `s101`), então `Counter(default_path_switch)` dá hosts por grupo, igual ao v1.

---

## 11. Status de implementação e validação (FEITO)

Implementado e **validado ponta-a-ponta nos dados v2 reais** (schema de cenário 2, manifest schema 3):

- `frame_from_record` → `_frame_v2` (features.py); `action_indices` fiel (actions.py); `paired`/`build_episode` com as 3 reps (dataset.py).
- `build_split` nos runs AD reais: **episódios montam, 0 descartados** (todos os alvos caem no catálogo gravado).
- **BC e DT treinam** na CPU; a loss cai (DT: treino 3.32→3.24, val 3.10→3.04 em 2 épocas).
- `pytest -m "not vm"`: **99 passed** (os 97 do v1 + 2 testes v2 novos: frame multi-enlace e decode fiel). Nenhum teste v1 quebrou.
- Mapeamento rota→enlaces e hosts→grupo conferidos em cenário real (ex.: `s101` rota#1 `[a0,c1,e0]` → enlaces `[0,12]`; enlaces compartilhados entre grupos).

**Onde está:** branch `feat/v2-extracao-features-acoes` (a partir do commit dos dados `6bf942e`) no GitHub, com o código, os testes e este documento em `docs/`.

**Scripts de aplicação** (para repositórios de trabalho já em `6bf942e`, p.ex. no cluster): `aplicar_pares_todos_reps.py` (dataset.py) e `aplicar_extracao_v2.py` (actions.py + features.py). Ambos idempotentes e validados.

---

## 9. Arquivos e símbolos afetados
- `coord_seg_sla/learning/features.py`: `frame_from_record` (principal), `GROUP_FIELDS`, `LINK_FIELDS` (sem mudança de layout).
- `coord_seg_sla/learning/actions.py`: `action_indices` (reescrito, fiel ao dado); `feasible_actions` marcado como legado v1.
- `coord_seg_sla/learning/dataset.py`: `paired` (já corrigido).
- Testes: acrescentar casos v2 (topologia multi-enlace) a `tests/test_training.py`, mantendo os v1.

---

## 10. Checklist de execução
- [ ] Confirmar as decisões da Seção 8.
- [ ] Implementar `frame_from_record` v2 (Seção 6.1).
- [ ] Reescrever `action_indices` (Seção 6.2).
- [ ] Validar ponta-a-ponta (Seção 7) nos dados reais.
- [ ] `pytest -m "not vm"` verde + casos v2 novos.
- [ ] Treinar iteração 0 (BC + DT) e acompanhar loss treino/val.
