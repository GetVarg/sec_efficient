# Vários workers

Cada worker reserva um índice local de 0 a 999. Um bloqueio de arquivo em `tmp/w<ID>/worker.lock` impede que dois coletores desta cópia do repositório usem o mesmo índice. Reserve índices distintos também entre checkouts que compartilham o OVS da máquina.

Os hosts usam namespaces do Mininet. Bridges, extremidades dos enlaces e hosts recebem prefixo `w<ID>_`. As tabelas `access`, `transit` e `clients` mapeiam os nomes lógicos. A porta reservada para uma eventual API compatível é 5000 + ID. O adaptador atual controla o OVS diretamente. A captura usa exclusivamente interfaces da instância.

Em dois terminais da mesma máquina, com o serviço OVS em execução:

```bash
sudo python3 -m scripts.run_collection --cfg /usr/local/etc/snort/snort.lua --instance 0 --worker-global-id 0 --num-workers-global 2
sudo python3 -m scripts.run_collection --cfg /usr/local/etc/snort/snort.lua --instance 1 --worker-global-id 1 --num-workers-global 2
```

Em duas máquinas, cada uma pode usar o índice local 0. O índice global determina a partição por módulo. Transporte as pastas completas para diretórios separados e passe os dois caminhos ao merge.

O fechamento normal encerra os subprocessos e chama `net.stop()` sobre a rede que os criou. Após interrupção abrupta, inspecione as bridges com `sudo ovs-vsctl list-br`. Para remover **apenas** uma bridge identificada de um worker já encerrado, use por exemplo `sudo ovs-vsctl --if-exists del-br w0_edge`. Repita para cada bridge residual daquele worker. O teste de simultaneidade mantém as duas redes ativas, mede os dois conjuntos de clientes em paralelo, encerra o worker 1 e mede novamente o worker 0.
