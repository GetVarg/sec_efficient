# Deploy distribuído da coleta

Três máquinas rodando fatias disjuntas do banco; este PC agrega os resultados.
O escalonador lê a RAM de cada máquina e se auto-dimensiona, então máquinas com
menos memória simplesmente rodam menos workers.

## 1. Preparar e disparar cada máquina (um comando)

`run_node.sh` faz tudo numa tacada: clona/atualiza o repo, instala as
dependências (só na primeira vez) e dispara a fatia desta máquina em `tmux`.
O argumento é o índice da máquina; `of` (padrão 3) é o total.

Numa máquina nova, Linux Mint 21.3 / Ubuntu 22.04, clone a branch e dispare:

```
git clone -b ataques-completos https://github.com/GetVarg/sec_efficient ~/coord-seg-sla
bash ~/coord-seg-sla/scripts/run_node.sh <shard>
```

- Este PC:    `<shard>` = 0
- Auxiliar 1: `<shard>` = 1
- Auxiliar 2: `<shard>` = 2

Para outro total de máquinas, passe `of`: `... run_node.sh <shard> <of>`.

**Repo privado:** o `git clone` vai pedir usuário do GitHub e um *Personal Access
Token* (escopo `repo`) no lugar da senha. Os submódulos são públicos, não pedem
nada. O atalho `curl ... | bash` com a URL `raw.githubusercontent.com` **só
funciona se o repo for público** — num repo privado o raw responde um HTML de
404 e o `bash` quebra com "erro de sintaxe perto de `newline`".

A primeira execução builda o Snort 3 do fonte — a etapa frágil. Se falhar,
conserte e rode o **mesmo comando** de novo (ele pula o que já está pronto).
Valide com `.venv/bin/python -m pytest -m 'not vm' -q`. Acompanhe a geração com
`tmux attach -t gen`. Só preparar sem disparar: `NO_LAUNCH=1 bash ~/coord-seg-sla/scripts/run_node.sh <shard>`.

Para o agregador puxar por SSH, cada auxiliar precisa de `sshd`:
`sudo apt-get install -y openssh-server`, e copie a chave deste PC com
`ssh-copy-id pedro@<ip-da-auxiliar>`.

## 2. Agregar (neste PC, em paralelo)

```
bash ~/coord-seg-sla/scripts/aggregate.sh pedro@<ip-aux1> pedro@<ip-aux2>
```

Puxa os `runs/` das auxiliares a cada 2 min para `runs/<ip>/`. Os nomes de run
são únicos por cenário (graças ao `--shard`), então não há colisão.

## 3. Retomar após uma queda

Qualquer máquina que caia: basta **relançar o mesmo `run_node.sh <shard>`** do
passo 1. O coletor pula os runs que já têm `pronto` (em qualquer worker), então
ela retoma de onde parou, sem refazer nem perder caso.

## 4. Juntar o dataset (no fim)

```
.venv/bin/python -m scripts.merge_dataset \
  runs runs/<ip-aux1> runs/<ip-aux2> \
  --scenarios configs/scenarios.yaml --output dataset
```
