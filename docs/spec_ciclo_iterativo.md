# Especificação: ciclo iterativo de melhoria da política (geração → seleção → re-treino)

**Projeto:** coord-seg-sla · **Data:** 25/12/2026 · **Status:** etapa de seleção/empacotamento **pronta e validada** (offline, sem Mininet); etapa de geração reusa o `rollout_dt.py` (precisa de Mininet/ssh).

Complementa `spec_avaliacao_decision_engine.md`. Responde ao achado da iteração 0: o DT
**empata** com o A0 (retorno relativo ≈ 0 a λ_op=0; ρ ≈ −0,09) porque o treino offline
é dominado por trajetórias **piores que o A0** (mediana de retorno −0,38). Mais dados do
mesmo comportamento não sobem o teto por si só — o que sobe é a **qualidade** das
trajetórias. Este é o laço que injeta trajetórias boas de forma legítima, sem tocar no
ataque nem fabricar dado.

---

## 1. Motivação
Um modelo return-conditioned (DT) não supera o seu conjunto de treino: ele imita o que
viu. Se a maioria das demonstrações não contém o dano melhor que o A0, o melhor que o DT
aprende é empatar. O ciclo iterativo (parente do DAgger/filtered-BC) quebra isso:

1. **gera** novas trajetórias rodando a política atual (+ exploração) nos cenários de treino;
2. **seleciona** só as que **superaram o A0** (contenção positiva);
3. **soma** essas ao conjunto e **re-treina**.

A fração de trajetórias acima-do-A0 sobe a cada volta, e com ela o teto do que o DT
consegue reproduzir. Quando essa fração for suficiente, o filtered/weighted-BC passa a
fazer sentido (hoje não há casos bons o bastante).

**Fora de escopo (decisão do autor):** nada aqui ajusta o ataque. A geração usa o mesmo
ataque já coletado; o ciclo só muda **seleção de dados de defesa** e re-treino.

## 2. Etapa de GERAÇÃO — reusa `scripts/rollout_dt.py` (precisa de Mininet/ssh)
Rodar o DT como decision engine nos cenários de **treino** (não nos de teste), publicando
`00`/`A0`/`AD-dt` por cenário — exatamente o que o `rollout_dt.py` já faz; só muda a lista
de ids. O argumento `--test-ids` é só "a lista de ids a rodar", então aponta-se para os
ids de treino. Gere o arquivo a partir do split da iteração anterior:

```bash
# ids de treino no mesmo formato que o reservar_teste usa:
python3 -c "import json;s=json.load(open('dt_iter1/split.json'));json.dump({'test_ids':s['train']},open('train_ids.json','w'))"
```

Depois, como no rollout de teste (particionado entre BOOK/mint35, RTG = p90/p95 dos
retornos de treino, model.pt copiado para a máquina):

```bash
PYTHONPATH="$PWD" python scripts/rollout_dt.py --cfg /usr/local/etc/snort/snort.lua \
    --scenarios configs/scenarios_v2.yaml --model dt_iter1/model.pt \
    --test-ids train_ids.json --rtg 0.42 --output runs_dt_treino \
    --num-workers-global 2 --worker-global-id 0   # (1 na outra máquina)
```

Exploração opcional (para gerar variedade acima do que o argmax puro produz): repetir com
`--repetitions > 1` e/ou com RTGs diferentes. Esta é a **única** etapa que depende de ssh;
as demais são offline.

## 3. Etapa de SELEÇÃO/EMPACOTAMENTO — `scripts/selecionar_acima_a0.py` (PRONTO, validado)
Lê os runs gerados, pareia cada `AD-<nome>` ao `A0` da **mesma calibração** (mesmo cenário
e `classes`) e mantém só os que superam o A0, empacotando-os (com o A0 pareado) num
diretório-incremento **auto-contido** que o `train_offline` lê como mais uma raiz.

```bash
PYTHONPATH="$PWD" python scripts/selecionar_acima_a0.py runs_dt_treino --saida incremento_iter1
```

**Critério** (`--criterio`):
- `contencao` (padrão): mantém se `ρ = containment(política, A0) > limiar`. Mede a redução
  do dano de SLA frente a não fazer nada e **independe de λ_op** — imune ao custo
  operacional provisório. Cenários em que o A0 não sofreu dano (ρ indefinido) são
  descartados: não há o que conter. É o critério alinhado ao objetivo (contenção SLA-aware).
- `retorno`: mantém se `soma de relative_rewards(política, A0) > limiar`, a `--lam-op` fixo
  (padrão 0,0, focando no SLA). Use quando quiser selecionar pelo próprio retorno que o DT
  condiciona.

Outras opções: `--nome` (política a filtrar: `dt`, `bc`, …), `--limiar` (padrão 0,0,
estritamente acima do A0), `--copiar` (copia em vez de symlink — use se for mover o
incremento entre máquinas; o padrão symlink é rápido e não duplica dado).

**Saída:** `incremento/<run>/pronto` (symlink/cópia) para cada AD mantido e cada A0 pareado,
mais `incremento/selecao.json` com o detalhe por cenário (ρ, retorno, mantido/descartado).

**Pareamento/descoberta:** o incremento é descoberto pelo `discover()` padrão
(`**/pronto/manifest.json`, agrupando por `scenario.id`/`variant`), então entra no treino
sem nenhuma mudança no loader.

## 4. Etapa de RE-TREINO — `scripts/train_offline.py` (sem mudança)
O `train_offline` já aceita **várias raízes**. Some o incremento ao dataset existente,
reusando o **mesmo split** da iteração anterior (comparação justa: os cenários novos de
treino já estão no conjunto de treino do split; nada vaza para val/teste):

```bash
PYTHONPATH="$PWD" python scripts/train_offline.py ~/dataset_final incremento_iter1 \
    --mode dt --epochs 50 --patience 8 --split dt_iter1/split.json --output dt_iter2
```

As trajetórias boas do DT entram **somadas** às originais (nada é descartado): para cada
cenário de treino, `build_split` passa a ver os AD de mixture **e** os AD-dt mantidos.

## 5. Critério de parada e cuidados
- **Pare** quando o ganho entre iterações (ρ médio no teste, via `eval_rollout.py`) estabilizar.
- **Vazamento:** sempre reusar o `--split` da iteração anterior. Gerar só sobre `split['train']`.
- **Custo (λ_op):** o critério `contencao` evita embutir o λ_op provisório na seleção; se usar
  `retorno`, mantenha `--lam-op 0.0` até a calibração do custo (seção 9.2 do relatório).
- **Honestidade:** a seleção amplifica trajetórias que já existiam e superaram o A0 — não cria
  comportamento novo do nada; o ganho vem de reequilibrar o conjunto rumo às demonstrações boas.

## 6. Validação (offline, sem Mininet)
- `tests/test_selecao_acima_a0.py`: unidade de `avaliar_par` (contenção e retorno; descarte de
  AD pior e de A0 sem dano) e ponta-a-ponta de `selecionar` (empacota só o acima-do-A0, com o
  A0 junto; o incremento é descoberto e pareado pelo loader real).
- `pytest -m "not vm"` segue verde (103 passam, 2 pulados).
