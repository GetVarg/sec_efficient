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

A fixture contém 48 ecos ICMP com origem 192.0.2.1 em um PCAP sintético gravado em disco. O parser exige um objeto JSON por linha, com os quatro campos configurados. Erros de processo e de parsing interrompem a execução. Atribuição ao host usa o IP de origem. Os limites provisórios por origem e por segundo são 40 ecos ICMP, 100 datagramas UDP, 50 SYN e 30 requisições HTTP reconhecidas. O filtro gera eventos depois de ultrapassar o limite. Valide sensibilidade e falsos alarmes com capturas independentes antes de tirar conclusões sobre tipos de carga.

## Detecção de camada 7 sem http_inspect

As regras de GET (sid 1000004) e POST (sid 1000005) casam o método HTTP como
**conteúdo bruto** (`content:"GET "` / `content:"POST "` em TCP porta 80), em vez de
`http_method`. Isso dispensa o inspetor HTTP (`http_inspect`) e sua configuração de
binder/porta no `snort.lua`: basta a reassembly TCP padrão (`stream_tcp`), presente na
configuração base do Snort. Foi a mudança que fez o flood HTTP passar de falso-negativo
(`fn`) a detectado (`tp`). Validar rodando o Snort sobre um pcap de borda capturado
durante um A0 HTTP e conferir que a regra 1000004 dispara com `src` = IP do atacante.
