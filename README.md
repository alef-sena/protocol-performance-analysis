# Avaliação de desempenho de protocolos de comunicação

Ferramenta experimental para comparar HTTP, WebSocket, gRPC e MQTT em trocas controladas entre um cliente gerador de carga e um serviço. O projeto é parte de um TCC; seus resultados caracterizam estas implementações e este ambiente, não são um benchmark industrial nem uma previsão de desempenho em produção.

## Escopo e modelo medido

Os serviços e clientes são executados em containers Docker separados, conectados por uma rede virtual no mesmo host físico. O ambiente simula a separação entre serviços, mas não reproduz uma implantação em máquinas ou redes distribuídas reais.

- **HTTP:** modelo request/response com JSON. O cliente usa keep-alive para reutilizar conexões; cada operação continua sendo uma requisição e resposta.
- **WebSocket:** conexão persistente e mensagens JSON bidirecionais.
- **gRPC:** chamadas unárias por canal HTTP/2 persistente, com Protobuf.
- **MQTT:** solicitação/resposta por tópicos via broker Mosquitto. Aplicação e broker fazem parte do stack avaliado.

A medição de latência começa na operação do cliente e termina após receber, desserializar e validar a resposta. O gerador de carga é instrumento de teste, não integra a medição principal de recursos do servidor.

## Requisitos

- Node.js e npm compatíveis com as dependências do `package.json`. A bateria atual foi executada com Node.js 24.2.0.
- Docker Engine/Desktop com Docker Compose v2 em execução.
- Python 3 com `pandas` e `matplotlib` para executar a análise.
- Espaço em disco para os dados brutos; a bateria atual ocupa aproximadamente 1,3 GB em `data/raw`.

Instale as dependências antes da primeira execução:

```bash
npm install
python3 -m pip install pandas matplotlib
```

## Executar e analisar

```bash
npm run execute:all
```

O orquestrador constrói as imagens, sobe um stack por vez, verifica prontidão, executa o warm-up, coleta os dados da execução e chama a análise ao final. Para reprocessar os dados brutos sem executar novos testes:

```bash
npm run analyze
```

Para validar a compilação TypeScript:

```bash
npm run build
```

## Configuração do experimento

Edite `config/workload.json` para definir cada cenário. O formato é:

```json
{ "requests": 10000, "payloadKB": 1, "concurrency": 1 }
```

O diretório de cada cenário usa o padrão `<requests>req-<payloadKB>kb-<concurrency>conc`.

`config/test-settings.json` controla repetições, limpeza, build, espera após startup, warm-up, ordem dos protocolos, seed e timeout. A configuração atual é:

- quatro cenários: 10.000 operações com payload de 1 KB ou 100 KB e concorrência 1; 100.000 operações com payload de 1 KB ou 100 KB e concorrência 100;
- 10 repetições por cenário e protocolo;
- 1.000 operações de warm-up por execução, fora da janela medida;
- espera de 2.000 ms após startup e 1.000 ms após warm-up;
- ordem de protocolos aleatória e reproduzível pela seed `20261022`;
- timeout de 5.000 ms por operação.

Os quatro cenários cruzam dois tamanhos de payload (1 KB e 100 KB) com dois perfis de carga: 10.000 operações/concorrência 1 e 100.000 operações/concorrência 100. O total de operações e a concorrência mudam juntos entre esses perfis, então a bateria não permite atribuir diferenças somente ao efeito da concorrência. Com quatro protocolos e dez repetições, são 160 execuções medidas e 8.800.000 operações, além de 160.000 operações de warm-up.

> **Atenção:** `cleanupBeforeRun` está habilitado. `npm run execute:all` apagará `data/raw` e `data/processed` antes de iniciar. Preserve ou copie os dados existentes antes de executar outra bateria. Defina como `false` apenas se quiser manter os diretórios; confira depois se não está misturando execuções de configurações diferentes.

## Carga e interpretação

Os clientes usam concorrência fixa contínua: cada worker inicia uma nova operação quando termina a anterior. É um modelo fechado que limita o número de operações simultâneas, não uma taxa fixa de chegadas. Os quatro protocolos mantêm conexões/canais persistentes conforme seu modelo de operação. A comparação mede o custo dos stacks implementados para a mesma troca lógica; não isola overhead de framing, bytes reais de rede ou custo de serialização.

O analisador calcula latência média, p50, p95, p99, throughput, sucesso/falha, ocupação média e pico de operações em voo e IC95% entre runs. As médias de CPU e memória são ponderadas pela duração dos intervalos válidos de coleta. As execuções independentes são a unidade estatística; as operações individuais dentro de uma run não são tratadas como repetições independentes. Compare protocolos dentro do mesmo cenário, sem combinar cargas diferentes em uma média global para declarar um vencedor.

## Dados gerados

```text
data/
├── raw/
│   ├── experiment-metadata.json
│   └── <cenário>/run-<N>/<protocolo>/
│       ├── request-results.json
│       └── resource-usage.json
└── processed/
    ├── runs/<cenário>/run-<N>/<protocolo>/
    ├── aggregates/<cenário>/
    └── comparisons/
        ├── comparison-summary.json
        ├── global-protocol-summary.json
        ├── global/protocol-comparison-report.md
        ├── global/
        ├── scenarios/<cenário>/
        └── runs/<cenário>/run-<N>/
```

`experiment-metadata.json` registra a seed, ordem executada, parâmetros de warm-up e modo de coleta. As comparações por cenário ficam em `data/processed/comparisons/scenarios/`; o relatório global fica em `data/processed/comparisons/global/protocol-comparison-report.md`.

## Estado dos resultados atuais

A bateria oficial disponível contém 10 runs para cada combinação cenário/protocolo. O relatório processado registra 100% de sucesso em 8,8 milhões de operações. A melhor latência média observada variou por cenário: WebSocket em C1 e C3, HTTP em C2 e MQTT em C4. MQTT teve o maior throughput médio em C3 e C4. Isso não estabelece um vencedor universal.

CPU e memória estão disponíveis nesta bateria: os 160 arquivos `resource-usage.json` contêm 10.905 observações brutas, das quais 10.174 intervalos completos dentro da janela medida foram usados nos resumos. A coleta é irregular, com 2 a 400 intervalos válidos por execução e intervalos observados de 1 a 533 ms. Trate CPU e memória como métricas descritivas; a cobertura variável limita comparações fortes, sobretudo em execuções curtas.

O documento principal do TCC está em [`docs/TCC2 Álef Sena Araújo Franca.docx`](<docs/TCC2 Álef Sena Araújo Franca.docx>). A apresentação de defesa e o roteiro estão em [`docs/Apresentacao_TCC_Avaliacao_Desempenho.pptx`](docs/Apresentacao_TCC_Avaliacao_Desempenho.pptx) e [`docs/Roteiro_Apresentacao_TCC_20-25min.md`](docs/Roteiro_Apresentacao_TCC_20-25min.md).

## Estrutura do projeto

```text
analysis/analyze_metrics.py       processamento, agregações e gráficos
config/workload.json              cenários de carga
config/test-settings.json         repetições e parâmetros de execução
docker-compose.yaml               serviços e redes Docker
docker/<protocolo>/               imagens e configuração dos containers
protocols/<protocolo>/            clientes e servidores
scripts/orchestrator.ts           build, prontidão, warm-up, coleta e execução
data/raw/                        resultados brutos por execução
data/processed/                  relatórios, agregações e gráficos
docs/                             documentos do TCC
```

## Delimitações conhecidas

- MQTT e RabbitMQ não são equivalentes; RabbitMQ não faz parte da bateria atual.
- O teste usa uma troca controlada cliente–serviço, não um publicador com múltiplos consumidores.
- Não foram medidos overhead real de rede, custo isolado de serialização/desserialização, robustez sob falhas ou escalabilidade horizontal.
- O host único e a rede virtual Docker limitam a validade externa dos resultados.
- A amostragem de CPU e memória é irregular; essas métricas são descritivas e devem ser interpretadas considerando a cobertura de cada execução.
