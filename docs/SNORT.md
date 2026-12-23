# Detector offline

A versão de referência em 13 de dezembro de 2026 é o Snort 3.13.3.0 com LibDAQ 3.0.29. O teste usa o executável externo, a configuração base da instalação e o logger `alert_json`. Consulte as [versões oficiais](https://github.com/snort3/snort3/releases/tag/3.13.3.0) e a [documentação do logger](https://docs.snort.org/start/alert_logging).

## Instalação a partir do código-fonte

Em um diretório temporário no Ubuntu, com compilador C/C++, CMake, autoconf, automake, libtool, flex, bison e os cabeçalhos de libpcap, libpcre2, LuaJIT, libdnet, OpenSSL, zlib, lzma, hwloc e UUID instalados, use as tags abaixo. Em Ubuntu 20.04, confira a versão mínima de CMake exigida pelo release. O ambiente utilizado para validar o projeto é 24.04.

```bash
git clone --depth 1 --branch v3.0.29 https://github.com/snort3/libdaq
(cd libdaq && ./bootstrap && ./configure && make -j4 && sudo make install)
sudo ldconfig
git clone --depth 1 --branch 3.13.3.0 https://github.com/snort3/snort3
cmake -S snort3 -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local
cmake --build build -j4
sudo cmake --install build
snort -V
```

## Validação do formato

No Ubuntu 24.04 com Snort 3.13.3.0, a fixture gerou oito objetos JSON associados a 192.0.2.1 pela regra 1:1000001:1.

```bash
snort -q -c /usr/local/etc/snort/snort.lua -r tests/data/icmp-limiar.pcap \
  -R coord_seg_sla/detection/rules/ddos.rules -A alert_json \
  --lua "alert_json = { file = false, fields = 'src_addr dst_addr rule timestamp' }"
python3 -m scripts.validate_snort tests/data/icmp-limiar.pcap --cfg /usr/local/etc/snort/snort.lua
```

A fixture contém 48 ecos ICMP com origem 192.0.2.1 em um PCAP sintético gravado em disco. O parser exige um objeto JSON por linha, com os quatro campos configurados. Erros de processo e de parsing interrompem a execução. A atribuição base usa o IP de origem. O ambiente em grafo também atribui alertas pelo VIP de destino. Os limites provisórios por origem e por segundo são 40 ecos ICMP, 100 datagramas UDP, 50 SYN e 30 requisições HTTP reconhecidas. O filtro gera eventos depois de ultrapassar o limite. Valide sensibilidade e falsos alarmes com capturas independentes antes de tirar conclusões sobre tipos de carga.

## Detecção de camada 7 sem http_inspect

As regras de GET (sid 1000004) e POST (sid 1000005) casam o método HTTP como
**conteúdo bruto** (`content:"GET "` / `content:"POST "` em TCP porta 80), em vez de
`http_method`. Isso dispensa o inspetor HTTP (`http_inspect`) e sua configuração de
binder/porta no `snort.lua`: basta a reassembly TCP padrão (`stream_tcp`), presente na
configuração base do Snort. Foi a mudança que fez o flood HTTP passar de falso-negativo
(`fn`) a detectado (`tp`). Validar rodando o Snort sobre um pcap de borda capturado
durante um A0 HTTP e conferir que a regra 1000004 dispara com `src` = IP do atacante.


## Caracterização por grupo e janela no ambiente em grafo

O detector é baseado nas assinaturas do Snort. Um alerta marca o grupo do cliente
de origem, quando conhecido, e o grupo do VIP de destino, quando conhecido. Se um
cliente de A gerar alerta para o VIP de B, ambos os grupos aparecem na observação.
Uma origem desconhecida também pode sinalizar B pelo VIP. Uma marca no primeiro
host do grupo representa o alerta dirigido ao serviço; a fração de hosts marcados
não estima a fração de clientes efetivamente atacados.

Cada linha de `steps.csv` contém as marcas em `observation.attack_detected`
(linhas `HOST_GROUP`, grupos em ordem alfabética) e os grupos verdadeiros em
`ground_truth.victim`. A atribuição do alerta independe desse rótulo. Manifestos
novos identificam a convenção com `detector: snort_src_client_or_dst_vip_v1`.

Execute `python -m scripts.detector_v2 runs_v2` na raiz do repositório. Para
runs históricas, o script reaplica a atribuição aos alertas brutos de cada
janela. Um arquivo vazio representa zero alertas. Uma janela sem o arquivo
necessário fica fora dos denominadores. A leitura considera apenas passos
publicados, sem a medição inicial de reset e sem contar as marcas derivadas dos
enlaces. A unidade da matriz de confusão é o par (grupo, janela). A cobertura
integral usa uma unidade diferente: janelas durante o ataque nas quais todos
os grupos verdadeiros foram detectados. Um FP em outro grupo não anula essa
cobertura.

A reconstrução mede a classificação nas trajetórias que foram coletadas. Em AD,
a política histórica recebeu a observação original; a reconstrução não estima
como essa política teria reagido ao novo detector.

No WSL da coleta, o replay offline da fixture com Snort 3.13.3.0 produziu
oito alertas da regra `1:1000001:1`, com destino `192.0.2.2`. Como verificação
em tráfego previamente coletado, na run `9cfeaec0ab22cb3f-AD-random-r0`
as janelas 2 e 3 continham alertas dirigidos aos VIPs de s101 e s102:
ambos os grupos constavam como vítimas em cada uma dessas duas janelas.

### Resultados em `runs_v2`

Reconstrução offline em 503 cenários, 1.507 runs publicadas e 9.042 janelas
com alertas brutos disponíveis. Foram avaliados 38.508 pares (grupo, janela).

| Condição do grupo | Marcado | Sem marca | Taxa de erro |
|---|---:|---:|---:|
| Sob ataque | 4.197 | 177 | FN / (TP + FN) = 4,05% |
| Sem ataque | 24.892 | 9.242 | FP / (FP + TN) = 72,92% |

Em 1.560 das 1.650 janelas da fase durante com vítimas (94,55%), todos os
grupos verdadeiros receberam marca. A taxa alta de FP limita a interpretação
de uma marca isolada como evidência de ataque ao grupo. As taxas combinam
origem e destino e não identificam qual assinatura ou qual atribuição explica
cada erro.
