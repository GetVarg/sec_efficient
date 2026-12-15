# Arquitetura experimental

O banco gera topologia, classes de SLA e duração das fases em segundos a partir da semente do cenário. A janela final de cada fase pode ser menor que o passo. O ID do cenário cobre sua configuração. A repetição altera a semente da política aleatória.

Cada repetição começa pelo controle 00. O manifesto registra as medianas de latência, jitter e perda por grupo e os limiares usados pelas quatro variantes. Latência e jitter recebem o mesmo multiplicador por grupo. A perda usa o valor absoluto da classe. O CSV do 00 já contém as margens recalculadas quando a coleta publica a pasta. Um passo acima do limiar pode ocorrer mesmo com fator maior que um, pois a referência é a mediana das janelas. Se o jitter mediano for zero, a margem continua sendo calculada em segundos e o relatório expressa o excesso sobre zero em unidades da resolução do limiar (10 ns).

### Diagnóstico L7 em capturas gravadas

As capturas de borda de `runs_diag` cobrem oito janelas STRESS com origem rotulada e 24 janelas sem ataque, de um único cenário. Nos intervalos de um segundo com GET, por origem, o pico benigno foi 5 e a mediana da origem rotulada foi 821,5 (pico 2570). O replay offline do Snort com cada limiar produziu os resultados abaixo. Uma janela positiva exige alerta L7 na origem rotulada. Uma janela benigna conta como FP se houver qualquer alerta L7.

| Count | Janelas de ataque detectadas | Janelas benignas com alerta |
| --- | ---: | ---: |
| 30, 12, 10, 8, 6 ou 5 | 3/8 | 0/24 |
| 4 | 3/8 | 24/24 |
| 1 | 4/8 | 24/24 |

Essa amostra sustenta preservar o count de GET em 30. A calibração de POST precisa de capturas com requisições POST. A validação de FP intermediário requer tráfego benigno mais diverso.

O adaptador importa os grupos dos switches padrão dos arquivos SMART. Um switch de acesso conecta cada grupo a caminhos de trânsito controláveis. Cada caminho tem um enlace com a borda OVS. Cada serviço tem seu IP virtual, um servidor inicial e um pool de reserva. Os clientes usam ARP estático. O balanceador seleciona a réplica por fluxo. A troca de porta muda o listener e traduz ida e volta. Há dois níveis de expansão (um ou dois servidores por ação). As capacidades de pods do RE-MTD dependiam de seu próprio simulador.

O D-ITG transporta um fluxo UDP legítimo por grupo. Sondas HTTP de clientes individuais medem respostas dos servidores e identificam as réplicas que responderam. O controle de banda atua nos dois sentidos do enlace. O redirecionamento altera o caminho de ida e de volta. `SmartEnv` aplica a ação e mede a janela seguinte. A recompensa soma os componentes do SMART para os clientes legítimos. O fim depende da duração do cenário.

O calculador de KPIs lê as capturas da borda e do acesso. O adaptador converte o relógio do Scapy para milissegundos relativos, unidade esperada pelas fórmulas do SMART. O Snort lê somente a borda para contar cada passagem uma vez. Por padrão, os PCAPs são descartados após processamento. Cada janela conserva o log JSON bruto do detector.

## Registro

Os grupos vêm primeiro, na ordem lexical do switch lógico. Os enlaces seguem a mesma ordem. As colunas 0–11 do KPI são mínimo, máximo, média e desvio populacional de latência em segundos, jitter em segundos e vazão em bit/s. As posições 12–14 guardam utilização, algum alerta e fração de hosts alertados. As últimas 12 colunas repetem as estatísticas após normalização individual com recorte em [0,1]. As faixas são comuns aos hosts. Para enlaces, a primeira coluna é a fração da capacidade máxima de 10 Mbit/s. O SLA do grupo traz o índice da classe em ordem lexical e as folgas dos dois KPIs em segundos. As linhas de enlace têm bloco SLA zerado. Os alertas de enlace acompanham o caminho atual.

O CSV mantém observação, ação aplicada, recompensa, recursos e avaliação em colunas distintas. A política recebe a observação anterior. Identidade, vítima e perfil rotulados ficam no bloco de avaliação. A política usa apenas ações disponíveis na rede. A duração no registro representa o tempo programado de amostragem. Processamento, criação de processos e captura acrescentam tempo de parede.

A coleta publica `pronto` por renomeação no mesmo sistema de arquivos. O manifesto inclui o hash SHA-256 do CSV. Interrupções abruptas podem deixar pastas `.pending-*`, ignoradas pelo merge. O merge rejeita hashes inconsistentes e IDs duplicados. Replicações para comparação causal precisam compartilhar hardware, cenário e repetição. A contenção de CPU, a versão do kernel e o escalonamento dos processos afetam a latência.

## Episódios pré-gravados

O relatório por classe usa o maior excesso entre seus grupos a cada janela. A duração da violação corresponde ao tempo com pelo menos um grupo em violação. Um grupo com duas violações simultâneas conta uma vez na duração.

O importador aceita uma ação por entidade ou a string original de banda, redirecionamento ou inação do SMART. Para a tradução de banda, `controlled_links` lista os pares de switches na ordem das linhas de enlace. Na ausência da lista, assume-se um enlace de cada switch de grupo até `s0`.

`python3 -m scripts.import_episode descricao.json --cfg /usr/local/etc/snort/snort.lua --output runs/importado` recebe a descrição de uma execução real. Os caminhos de captura são relativos à descrição. O cabeçalho contém `scenario` (id, seed e classes por switch), `groups` (hosts de cada switch), `endpoints` (par IP do host e VIP), `machine`, `worker`, `variant`, `policy`, `repetition`, `timing`, `commit` e `steps`. Em cada passo registre:

- `duration_s`, `edge_pcap`, `client_pcap`, `action` com índice de entidade e tipo.
- `resources` com `bandwidth_mbps`, `replicas` e `paths` por switch e o indicador `effective`. Os incrementos `bandwidth_added_mbps` e `path_added` permitem reproduzir a penalidade da recompensa.
- `ground_truth` com `attackers`, `attack_type`, `victim` (switch do grupo vítima), `attacker_path` (índices de entidade), `delivered_packets` por atacante e, quando conhecido, o perfil.

O relatório usa o maior excesso relativo entre as médias de latência e jitter. O TTR termina no início de uma janela de conformidade sustentada de W segundos. Atrasos de detecção têm resolução de um passo. Áreas entre variantes exigem janelas alinhadas. O relatório pareado usa a vítima de A0 como referência para a estratificação.
