# Deploy distribuído da coleta

Três máquinas rodando fatias disjuntas do banco; este PC agrega os resultados.
O escalonador lê a RAM de cada máquina e se auto-dimensiona, então máquinas com
menos memória simplesmente rodam menos workers.

## 1. Em cada máquina (uma vez)

Linux Mint 21.3 / Ubuntu 22.04. Instale tudo com o bootstrap:

```
git clone https://github.com/GetVarg/sec_efficient ~/coord-seg-sla
bash ~/coord-seg-sla/scripts/bootstrap.sh
```

Isso instala Mininet, Snort 3, D-ITG, dumpcap, hping3, `ab`, clona o repo e cria
a `.venv`. A build do Snort é a parte que pode exigir ajuste manual na primeira
vez. Valide com `.venv/bin/python -m pytest -m 'not vm' -q`.

Para o agregador puxar por SSH, cada auxiliar precisa de `sshd` ativo e
alcançável: `sudo apt-get install -y openssh-server`. Copie sua chave com
`ssh-copy-id pedro@<ip-da-auxiliar>` a partir deste PC.

## 2. Disparar a coleta (cada máquina sua fatia)

`--of` é o total de máquinas; `--shard` é o índice de cada uma (0..of-1).
Rode dentro de um `tmux` pra sobreviver à desconexão:

```
cd ~/coord-seg-sla && git pull
tmux new -d -s gen "sudo .venv/bin/python -m scripts.schedule \
  --shard <K> --of 3 --cfg /usr/local/etc/snort/snort.lua --output runs"
```

- Este PC:    `--shard 0 --of 3`
- Auxiliar 1: `--shard 1 --of 3`
- Auxiliar 2: `--shard 2 --of 3`

Acompanhe com `tmux attach -t gen`.

## 3. Agregar (neste PC, em paralelo)

```
bash ~/coord-seg-sla/scripts/aggregate.sh pedro@<ip-aux1> pedro@<ip-aux2>
```

Puxa os `runs/` das auxiliares a cada 2 min para `runs/<ip>/`. Os nomes de run
são únicos por cenário (graças ao `--shard`), então não há colisão.

## 4. Retomar após uma queda

Qualquer máquina que caia: basta **relançar o mesmo comando do passo 2**. O
coletor pula os runs que já têm `pronto` (em qualquer worker), então ela retoma
de onde parou, sem refazer nem perder caso.

## 5. Juntar o dataset (no fim)

```
.venv/bin/python -m scripts.merge_dataset \
  runs runs/<ip-aux1> runs/<ip-aux2> \
  --scenarios configs/scenarios.yaml --output dataset
```
