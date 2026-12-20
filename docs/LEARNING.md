# Modelo offline para intervenções de gerenciamento

A seção 4.3 define quais observações são admissíveis. As equações 41–76 da seção 4.4 definem a ordem de decisão, o processamento espacial–temporal–espacial e a política condicional. Esta implementação inicial consome trajetórias prontas e produz representações por entidade e logits por intervenção. Ela não pressupõe uma definição final da recompensa.

## Contrato entre dados e modelo

| Questão | Decisão e consequência experimental |
| --- | --- |
| Instante da decisão | O coletor salva a medição feita após a ação da linha. Para prever a ação da linha seguinte, usamos a observação, os recursos e a ação da linha atual. Uma run de seis passos fornece cinco alvos. O primeiro exigiria a observação de reset. |
| Grupos e enlaces | A chave ordinal identifica a mesma entidade ao longo do episódio. Não é atributo numérico. A topologia e os caminhos medidos determinam as relações bipartidas. No fabric atual, qualquer grupo pode ser redirecionado para qualquer enlace. A relação inativa continua presente. Outras topologias exigem uma máscara adicional de conectividade física. |
| Desempenho | O vetor do grupo distingue estatísticas entre hosts de estatísticas entre transações. Contagem zero e percentil indisponível têm significados distintos. Uma linha antiga sem o bloco de percentis conserva a ausência desses atributos. |
| Margens | O sinal é limite menos medição. Dividimos por cada limite positivo e só usamos epsilon quando ele é zero. O valor inicial de 1e-8 é configurável no construtor de atributos. A margem gravada pode refletir o fallback do coletor quando faltam transações. |
| Capacidade do enlace | Multiplicamos throughput médio do grupo pelo número de hosts e somamos apenas os grupos roteados pelo enlace. Convertendo Mbit/s para bit/s, derivamos utilização e capacidade residual. Utilização pode exceder um e não sofre clipping. São estimativas de telemetria de clientes. |
| Controle 00 | A calibração retrospectiva do próprio 00 usa janelas futuras. O carregador rejeita essa variante quando o manifesto indica essa calibração. Seus dados continuam úteis para análise de referência. |
| Exemplos elegíveis | A0 usa inação por desenho experimental. Misturá-lo indiscriminadamente com AD ensina a frequência imposta pelo protocolo. Para o primeiro experimento de política, usar AD e reportar distribuição dos alvos e desempenho por tipo de ação. |
| Partição | Separar por cenário antes de ajustar normalização ou selecionar hiperparâmetros. Repetições e variantes do mesmo cenário pertencem à mesma partição. Se a alegação for generalização a novas topologias, também conferir sobreposição de topologias. |

## Arquitetura implementada

São 42 atributos por grupo e sete por enlace antes das máscaras de ausência. As projeções são independentes. Duas rodadas de mensagens permitem que grupos se comuniquem através de um enlace. O Transformer causal opera ao longo do tempo separadamente para cada entidade, com pesos compartilhados. O histórico codifica o tipo da intervenção anterior e o papel local de origem ou destino. Duas rodadas posteriores propagam a história entre vizinhos. A arquitetura usa uma trajetória de tamanho variável por chamada, dispensando padding. Para minibatches densos seria necessário implementar e testar máscaras de entidade, tempo e perda.

A representação de aresta inicial usa dois projetores conforme a associação esteja ativa ou disponível. A largura padrão é 64, com quatro cabeças e duas camadas temporais. São escolhas iniciais para validação. A arquitetura não estabelece, por si só, que uma intervenção melhora o SLA.

## Uso

Instale as dependências de aprendizado com `python -m pip install -r requirements-learning.txt`. Os workers de coleta podem continuar usando as dependências básicas.

```python
import torch
from coord_seg_sla.learning.model import ManagementTransformer, load_episode

frames, previous_actions, targets = load_episode(folder_ad_pronto)
model = ManagementTransformer()
# Ajustar uma vez, sobre frames de todos os cenários de treino.
model.group_scale.fit(torch.cat([f.groups for f in training_frames]))
model.link_scale.fit(torch.cat([f.links for f in training_frames]))
embeddings = model(frames, previous_actions)
loss = model.imitation_loss(embeddings, feasible_actions, targets)
loss.backward()
```

`feasible_actions[t]` deve conter todas as alternativas disponíveis **antes** da decisão, representadas por (índice de tipo, origem, destino). `action_indices` converte o formato do coletor; o vocabulário está em `KINDS`. A inação e o rollback têm origem e destino nulos. O carregador não inventa candidatos ausentes do CSV. Antes de treinar uma política completa, reconstruir e validar esse conjunto contra as regras da versão da coleta, inclusive profundidade do rollback, ou gravar o catálogo no instante da decisão.

Sem retorno fornecido, a perda treina imitação causal. Para o Decision Transformer, o argumento `returns` recebe um escalar por alvo. Quando a recompensa for definida, o retorno offline deve somar as recompensas a partir da **linha alvo**, normalizar com estatísticas de treino e usar um retorno desejado na inferência. A recompensa gravada atualmente não é assumida como objetivo científico. Entropia cruzada baixa mede reprodução das ações registradas. A comparação de SLA, custo e segurança exige avaliação independente.

Para testar causalidade por prefixo, permutação de entidades com remapeamento de ações, ausência versus zero e retropropagação: `python -m pytest -q tests/test_learning.py`.
