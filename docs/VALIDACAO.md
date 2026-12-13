# Validação local da Fase 1 defensiva

## Ambiente

Os testes usaram Ubuntu 24.04.3 em WSL2, kernel 6.6.87.2, Python 3.12.3, Mininet 2.3.0, Open vSwitch 3.3.9, tshark 4.2.2, D-ITG 2.8.1 e Snort 3.13.3.0. Os resultados caracterizam esta máquina. A reprodução em Ubuntu 20.04 e Mininet 2.2.2 permanece pendente.

## Rede e detector

A suíte completa passou em 14 testes no Ubuntu. No Windows, nove testes portáveis passaram. Dois testes requerem o executável Linux do Snort, e os três testes de VM foram excluídos nessa execução. O teste de privacidade importou duas vezes as mesmas capturas com rótulos de origem diferentes e comparou todos os campos da observação.

Os workers 0 e 1 atenderam simultaneamente clientes em redes distintas. O teste confirmou latência positiva em todos os clientes e repetiu a medição no worker 0 após encerrar o 1. A expansão distribuiu novas requisições entre pelo menos duas réplicas. A redução voltou a uma réplica. O serviço também respondeu após a troca da porta interna e o redirecionamento do grupo. O Snort identificou oito eventos ICMP de 192.0.2.1 na fixture de 48 pacotes.

## Calibração

O dataset de verificação contém quatro cenários 0D com a política `rules_a`, quatro passos por cenário e zero cenários ausentes. O merge conferiu os quatro hashes. Durante uma coleta simultânea aos testes de rede, o controle de tráfego do Mininet emitiu um aviso de leitura interrompida. A versão final confere a classe HTB no kernel nos dois sentidos do enlace. O cenário afetado foi repetido com essa conferência e o manifesto final incorpora a nova medição. As execuções servem à validação da integração.

Cenário de 15 clientes e quatro grupos, semente 200000, worker 0. A estabilidade compara a variação da latência média do grupo com um quarto de sua folga de SLA. Uma folga inicial esgotada reprova a janela. Para a acomodação, a sonda HTTP exige pelo menos duas diferenças consecutivas dentro da tolerância e continuidade até o fim da medição. A coluna de processamento traz o maior tempo observado, entre três janelas de linha de base, para ler os PCAPs, executar o Snort e montar a observação.

| Janela (s) | Estabilidade | Detecção no primeiro passo | Acomodação das oito ações | Processamento máximo (s) |
| ---: | --- | --- | --- | ---: |
| 5 | Reprovada | Sem capturas rotuladas dos sete tipos | Reprovada | 2,95 |
| 10 | Reprovada | Sem capturas rotuladas dos sete tipos | Reprovada | 7,29 |
| 15 | Reprovada | Sem capturas rotuladas dos sete tipos | Reprovada | 10,10 |
| 20 | Reprovada | Sem capturas rotuladas dos sete tipos | Reprovada | 16,36 |

Nenhuma janela satisfez os quatro critérios. O valor de 5 s em configuração é provisório. Os valores de acomodação iguais ao limite da janela representam observações censuradas. A duração real da resposta pode exceder esse limite. A gravação local preserva as [medições por ação e janela](calibracao.json) e a [tabela em CSV](calibracao.csv).
