# Monitoramento

Prometheus, Grafana e Alertmanager observando o Django, o front, o Ollama e os
dois Postgres, mais o **teste de stress de cada VM** com 512 MB de memória, a
recomendação de recursos e os alertas de cada máquina.

**Sumário**

- [Resultados do teste de stress](#resultados-do-teste-de-stress)
  - [Resposta curta](#resposta-curta)
  - [Por que o monitoramento numa VM própria](#por-que-o-monitoramento-numa-vm-própria)
  - [Como foi testado](#como-foi-testado)
  - [Resultados por VM](#resultados-por-vm)
  - [Alertas por máquina](#alertas-por-máquina)
  - [Ligação com o que o cliente pediu](#ligação-com-o-que-o-cliente-pediu)
  - [Estimativa: back com 300 usuários simultâneos](#estimativa-back-com-300-usuários-simultâneos)
  - [Limitações do teste](#limitações-do-teste)
- [Monitoramento local: como subir](#monitoramento-local-como-subir)

---

# Resultados do teste de stress

Teste feito em 27/11/2026 com o laboratório de [`stress/`](stress/). Cada VM
do AkaVision foi recriada num container com os mesmos processos da VM real,
**limitado a 512 MB de RAM (sem swap) e 1 vCPU**, e recebeu carga crescente
(k6) até quebrar.

- Dados medidos: [`stress/resultados/`](stress/resultados/) (CPU e memória a
  cada segundo em `recursos.csv`, saída do k6, eventos de falta de memória).
- Relatório com gráficos: [`stress/relatorio.html`](stress/relatorio.html)
  (baixe e abra no navegador).

## Resposta curta

| VM | O que roda | Situação com 512 MB | Do que mais precisa | Quebrou com | Recomendação |
| --- | --- | --- | --- | --- | --- |
| 🟢 **front** | nginx + build do Vue | Sobra memória | **CPU** | ~300 usuários (~550 req/s), sem erros | **512 MB / 1 vCPU** |
| 🟡 **back** | gunicorn 3x4 + Postgres rag + Postgres credenciais | No limite | **CPU**, depois memória | ~26 usuários (~42 req/s) | **1 GB / 2 vCPU** e baixar o `shared_buffers` |
| 🔴 **ia** | Ollama (bge-m3 + llama3.2) | **Não funciona** | **Memória** para funcionar, **CPU** para ser rápida | 1ª pergunta (falta de memória) | **6 GB / 2+ vCPU** |
| 🟢 **monitor** | Prometheus + Alertmanager + Grafana + blackbox | Atende a equipe | **Memória** | ~80 painéis abertos ao mesmo tempo | **512 MB a 1 GB** |

### Memória no pico (limite: 512 MB)

| VM | Parada | Pico | Uso do limite |
| --- | ---: | ---: | --- |
| front | 13 MB | 25 MB | `█░░░░░░░░░░░░░░░░░░░` 5% |
| back | 270 MB | 339 MB | `█████████████░░░░░░░` 66% (+~150 MB do Ubuntu na VM ≈ 95%) |
| ia | 18 MB | 512 MB | `████████████████████` **100%: processo morto 121 vezes** |
| monitor | 157 MB | 485 MB | `███████████████████░` 95% |

### Desempenho sob carga

| VM | Latência p95 (teste todo, até a carga máxima) | Erros | Mortes por falta de memória | Alertas que dispararam |
| --- | ---: | ---: | ---: | --- |
| front | 1,6 s (600 usuários) | 0% | 0 | — |
| back | 3,8 s (120 usuários) | 0,18% | 0 | `ApiForaDoAr`, `ApiLenta`, `ApiMuitoLenta` |
| ia | — | **100%** | **121** | — |
| monitor | 21,7 s (200 painéis) | 0,05% | 0 | — |

## Por que o monitoramento numa VM própria

A pergunta é se faz sentido colocar Prometheus, Alertmanager e Grafana numa
quarta VM em vez de dentro de uma das três que já existem. O teste responde
com números:

1. **O monitor precisa sobreviver à falha que ele avisa.** No teste do back a
   sonda da VM de monitoramento disparou `ApiForaDoAr` (crítico) enquanto o
   back estava com a CPU em 100%. Se o Prometheus estivesse na mesma VM, ele
   estaria disputando a mesma CPU travada e a mesma memória: o alerta
   atrasaria ou não sairia, justamente quando é mais necessário.
2. **Nenhuma VM existente tem sobra.** O monitoramento usa 157 MB parado e
   até ~485 MB sob uso pesado.
   - No **back** (já com 338 MB de pico + Ubuntu) isso estoura os 512 MB e o
     sistema escolheria entre matar o Postgres ou o gunicorn.
   - Na **IA** cada MB a menos é modelo que não carrega (a IA já não cabe em
     3 GB).
   - O **front** tem memória sobrando (25 MB), mas é a única VM exposta à
     rede (porta 80). Colocar o Grafana e o Prometheus nela aumenta a
     superfície de ataque, e uma sobrecarga de acessos ao site (CPU 100% com
     ~300 usuários) derrubaria o monitoramento junto.
3. **Visão de fora.** A sonda (blackbox) testa os serviços pela rede, como o
   usuário. Numa VM separada, uma falha de rede ou de firewall aparece; na
   mesma VM, o teste por `localhost` passaria mesmo com o site inacessível.
4. **Ciclos de vida separados.** O deploy automático reinicia o back a cada
   push no `develop`; o histórico do Prometheus (15 dias) cresce no disco da
   VM dele, não no disco dos PDFs.
5. **Segurança.** Uma só máquina (10.10.10.8) é autorizada no firewall (ufw)
   a ler as portas de métricas (9100, 9187, 8000/metrics) de cada VM. As VMs
   da aplicação não abrem porta nova para a rede.

**Custo e como ele é coberto:** é mais uma VM para manter (512 MB a 1 GB) e
um novo ponto de falha. Para o "quem vigia o vigia" existe o alerta
`Watchdog`, que fica sempre disparado e deve ir para um heartbeat externo:
se ele parar de chegar, a VM de monitoramento caiu.

**Alternativa barata, se não houver memória para a 4ª VM:** juntar o
monitoramento ao front (a VM com mais sobra de RAM), mantendo Grafana e
Prometheus só na rede interna. Funciona, mas perde os pontos 1 e 5.

## Como foi testado

```
 k6 (carga) ──► vm-front   10.10.10.6  nginx + build do Vue             512 MB / 1 vCPU
            ──► vm-back    10.10.10.5  gunicorn + 2 Postgres            512 MB / 1 vCPU
            ──► vm-ia      10.10.10.7  Ollama (bge-m3, llama3.2)        512 MB / 1 vCPU
            ──► vm-monitor 10.10.10.8  Prometheus+Alertmanager+Grafana  512 MB / 1 vCPU
```

- Cada VM é **um container com todos os processos dela**: os processos
  dividem os mesmos 512 MB, como na VM. As imagens usam os arquivos reais do
  deploy (`deploy/gunicorn.conf.py`, parâmetros do
  `deploy/docker-compose.prod.yml`, mesmo `nginx` e mesmo build do front).
- Os IPs são os mesmos da Rede NAT `akavision-net`.
- As quatro VMs ficaram ligadas o tempo todo e a vm-monitor coletou todas,
  avaliando os alertas de verdade durante os testes.
- Para cada VM: reinício, 60 s parada (linha de base), carga em degraus e 30 s
  de resfriamento. CPU e memória gravadas a cada ~1 s (`docker stats`) e
  eventos de falta de memória (`docker events`).

| VM | Carga aplicada |
| --- | --- |
| front | página inteira (HTML+JS+CSS com gzip): 25 → 100 → 300 → 600 usuários |
| back | telas comuns logado: 10 → 30 → 60 → 120 usuários; depois login: 1 → 3 → 6 → 10 por segundo |
| ia | embedding (bge-m3): 1 → 2 → 4 simultâneos; resposta (llama3.2): 1 → 3 → 6 simultâneas |
| monitor | painéis do Grafana abertos (refresh 15 s, 12 consultas de 1 h): 5 → 20 → 50 → 100 → 200 |

Para repetir o teste, veja [`stress/README.md`](stress/README.md).

## Resultados por VM

### 🟢 front: gargalo é a CPU

| Medida | Valor |
| --- | --- |
| Memória parada / pico | 12,5 MB / 24,8 MB (4,8% de 512 MB) |
| CPU | 13% com 25 usuários, 50% com 100, 100% a partir de ~300 |
| Vazão máxima | ~550 req/s (135 mil requisições, 0 erro) |
| Latência p95 | 5 ms até 100 usuários; 600 ms com 300; 2,1 s com 600 |

A memória quase não se mexe: o nginx serve arquivos prontos. O limite é a
CPU (compressão gzip e conexões). Mesmo com 600 usuários não houve erro, só
fila. **512 MB é mais do que suficiente.**

### 🟡 back: gargalo é a CPU, com memória apertada

| Medida | Valor |
| --- | --- |
| Memória parada / pico / depois | 270 MB / 338 MB (66%) / 309 MB |
| CPU | 94% já com 10 usuários; 100% a partir de 30 |
| Vazão máxima (telas comuns) | ~45 req/s com 10 usuários; travou em ~40 req/s |
| Latência p95 (telas comuns) | 33 ms com 10 usuários; 800 ms com 30; 2,9 s com 60; 3,8 s com 120 |
| Login | ~0,25 s de CPU cada (PBKDF2); 3/s usa 75% da CPU; 6/s → p95 de 11 s a 53 s |
| Erros | 0,18% (21 logins e 3 telas passaram de 60 s) |
| Alertas que dispararam | `ApiForaDoAr` (crítico: a sonda de 5 s não teve resposta), `ApiLenta` e `ApiMuitoLenta` |

- A **CPU** quebra primeiro: o ponto de ruptura (p95 > 500 ms) foi com ~26
  usuários navegando ao mesmo tempo. No cenário do trabalho (40 analistas,
  pico de ~30 req/min) isso atende, mas sem folga para rajadas.
- O **login é a rota mais cara**: o hash da senha é lento de propósito
  (segurança contra força bruta). Uma rajada de logins no começo do
  expediente (ex.: 40 pessoas entrando no mesmo minuto) já enfileira.
- A **memória** não estourou no container, mas o container não tem o Ubuntu.
  Numa VM real somam-se ~150 MB do sistema (systemd, sshd, Docker, runner do
  GitHub): ~490 MB de 512 MB. E o `deploy/docker-compose.prod.yml` configura
  o Postgres rag com `shared_buffers=512MB`, **maior que a VM inteira**: com
  uma base de vetores maior, o Postgres vai crescer até o sistema matá-lo.
- **Recomendação:** 1 GB e 2 vCPU; com 512 MB, baixar `shared_buffers` para
  128 MB e o gunicorn para 2 workers.

### 🔴 ia: gargalo é a memória (não funciona com 512 MB)

| Medida | Valor |
| --- | --- |
| Resultado com 512 MB | **100% de erro** (121 de 121): `llama-server process has terminated: signal: killed` |
| Falta de memória (OOM) | o sistema matou o processo do modelo a cada tentativa |
| Memória | sobe até 512 MB (100%) ao carregar o modelo e cai de novo |

O Ollama precisa colocar o modelo **inteiro** na RAM. O teste de
dimensionamento (`stress/dimensionar_ia.py`) recriou a VM com mais memória:

**Memória decide se a IA funciona**

| RAM | Busca (bge-m3) | Resposta (llama3.2) | Pico de memória | Resultado |
| --- | :---: | :---: | ---: | --- |
| 512 MB | ❌ | ❌ | 512 MB | processo morto |
| 1 GB | ❌ | ❌ | 939 MB | processo morto |
| 1,5 GB | ✅ | ❌ | 1,5 GB | processo morto |
| 2 GB | ✅ | ❌ | 2,0 GB | processo morto |
| 3 GB | ✅ | ❌ | 3,0 GB | processo morto (o bge-m3 continua carregado) |
| **4 GB** | ✅ | ✅ | **3,5 GB** | **funciona** |

**CPU decide a velocidade** (com 4 GB, modelo já carregado), comparada à meta
do cliente (D15: resposta em menos de 10 s):

| vCPU | Tempo da resposta | Tokens/s | Embedding | Meta D15 |
| --- | --- | ---: | ---: | :---: |
| 1 | `████████████████` 16,4 s | 2,2 | 1,9 s | ❌ |
| 2 | `███████` 6,9 s | 5,5 | 0,9 s | ✅ |
| 4 | `███` 3,3 s | 13,4 | 0,8 s | ✅ |

**Por que 6 GB na VM real.** No container o mínimo foi 4 GB, porque cada
pergunta usa os dois modelos e eles ficam carregados juntos. Na VM somam-se:

| Parte | Memória |
| --- | --- |
| Pico medido (bge-m3 + llama3.2 juntos) | ~3,55 GB |
| Contexto real: o teste usou `num_ctx` 2048, o `responder.py` usa 4096 (~110 KB por token no llama3.2) | +~0,22 GB (estimado) |
| Ubuntu Server + node-exporter (o container não tem) | +~0,2 a 0,3 GB |
| **Total esperado** | **~4,0 a 4,1 GB** |

- Uma VM de 4 GB ficaria no limite e cairia em perguntas com trechos longos.
  Com **6 GB** sobra ~1,9 GB para picos e para o alerta de memória avisar
  antes de quebrar; 5 GB é o mínimo, com pouca folga.
- Mais memória não deixa a IA mais rápida: isso é a CPU. Com 1 vCPU (16,4 s)
  a meta D15 não é cumprida; com 2 vCPU (6,9 s) é; com 4 vCPU (3,3 s) sobra
  folga para perguntas simultâneas. Por isso a IA precisa de **6 GB e pelo
  menos 2 vCPU** (o ideal é 4).
- Com 1 vCPU, 6 perguntas simultâneas levariam ~100 s cada (fila).
- Se não houver 6 GB: `OLLAMA_MAX_LOADED_MODELS=1` (um modelo por vez,
  ~2,5 GB, mas +7 a 13 s por pergunta para recarregar) ou `llama3.2:1b`
  (~1,3 GB a menos, respostas piores).

### 🟢 monitor: gargalo é a memória

| Medida | Valor |
| --- | --- |
| Memória parada / pico / depois | 157 MB / 485 MB (95%) / 353 MB |
| CPU | 35% a 75% até 50 painéis; 100% a partir de ~90 |
| Latência p95 das consultas | ~85 ms até 50 painéis; 7,4 s com 90; 29 s com 200 |
| Erros | 0,05% (4 de 7.962) |

Com o uso real (a equipe com o painel aberto, menos de 10 pessoas) a VM fica
em ~200 MB e responde em menos de 100 ms. O limite aparece com ~80 painéis
abertos ao mesmo tempo: a memória chegou a 95% e não voltou toda (353 MB
depois), porque o Grafana e o Prometheus guardam cache. Por isso o alerta
mais sensível desta VM é de memória.

## Alertas por máquina

Regra usada: **cada VM tem alerta no recurso que acabou primeiro no teste**,
com o limite tirado do próprio teste. Arquivo:
[`prometheus/alertas-vms.yml`](prometheus/alertas-vms.yml) (28 regras,
validadas com `promtool`). Cada VM roda um node-exporter e o Prometheus da VM
de monitoramento coloca o rótulo `vm`
([`prometheus/prometheus-vms.yml`](prometheus/prometheus-vms.yml)).

**Todas as VMs**

| Alerta | Condição | Severidade |
| --- | --- | --- |
| VmForaDoAr | node-exporter sem resposta por 1 min | 🔴 crítico |
| VmMatouProcessoPorFaltaDeMemoria | o sistema matou processo por falta de memória nos últimos 10 min | 🔴 crítico |
| VmComPressaoDeMemoria | processos esperando memória > 10% do tempo por 5 min | 🟡 atenção |
| VmUsandoSwap | swap > 50% por 10 min | 🟡 atenção |
| VmDiscoQuaseCheio / VmDiscoCritico | disco > 80% / > 90% | 🟡 atenção / 🔴 crítico |

**Por VM, no recurso que satura primeiro**

| VM | Alerta | Condição | Severidade | De onde veio o limite |
| --- | --- | --- | --- | --- |
| front | FrontCpuAlta | CPU > 80% por 5 min | 🟡 atenção | CPU chegou a 100% com ~300 usuários |
| front | FrontMuitasConexoes | > 250 conexões no nginx por 5 min | 🟡 atenção | p95 > 500 ms a partir de ~300 |
| front | FrontMemoriaAnormal | memória > 70% por 10 min | 🟡 atenção | o nginx nunca passou de 5%: isso é anomalia |
| front | FrontLento | página > 1 s por 5 min | 🟡 atenção | meta das rotas comuns |
| back | BackCpuAlta | CPU > 85% por 5 min | 🟡 atenção | CPU 100% a partir de ~26 usuários |
| back | BackLoginLento | p95 do login > 2 s por 5 min | 🟡 atenção | 6 logins/s → 11 s |
| back | BackFilaDeCpu | load5 > 2x vCPUs por 5 min | 🔴 crítico | fila de requisições |
| back | BackMemoriaAlta / Critica | memória > 80% / > 92% | 🟡 / 🔴 | pico de 66% sem o SO; com o SO ~95% |
| ia | IaVmComMenosDe6GB | RAM total < 6 GB | 🟡 atenção | abaixo do recomendado: perguntas longas podem derrubar a IA |
| ia | IaVmSemMemoriaParaOModelo | RAM total < 4,5 GB | 🔴 crítico | modelos + contexto + SO (~4,1 GB) não cabem |
| ia | IaMemoriaNoLimite | memória livre < 8% por 2 min | 🔴 crítico | aviso antes da falta de memória que derrubou a IA no teste |
| ia | IaCpuSaturadaMuitoTempo | CPU > 95% por 15 min | 🟡 atenção | 100% durante a resposta é normal; 15 min é fila |
| monitor | MonitorMemoriaAlta | memória > 85% por 5 min | 🟡 atenção | chegou a 95% com ~80 painéis |
| monitor | MonitorConsultasLentas | p95 das consultas > 2 s por 5 min | 🟡 atenção | passou de 2 s com ~80 painéis |
| monitor | PrometheusFalhaNasRegras / AlertmanagerNaoEntrega | qualquer falha em 10 min | 🔴 crítico | alerta que não sai é pior que alerta falso |
| monitor | Watchdog | sempre disparado | 💓 heartbeat | quem vigia o vigia |

**Alertas da aplicação** ([`prometheus/alertas.yml`](prometheus/alertas.yml)):
API e IA fora do ar, latência, erros 5xx, IA lenta, falhas de login e
exportação de dados pessoais. Os limites de `IaLenta` e `IaMuitoLenta` seguem
a meta do cliente: p95 da resposta da IA **> 10 s** (atenção, D15) e
**> 30 s** (crítico, 3x a meta). `ApiForaDoAr`, `ApiLenta` e `ApiMuitoLenta`
dispararam de verdade durante o stress do back.

## Ligação com o que o cliente pediu

| Requisito do cliente | O que o teste mostrou | Alerta que vigia |
| --- | --- | --- |
| D1 / US-01: IA rodando localmente, sem API externa | Com 512 MB a IA não funciona; precisa de 6 GB | `IaVmComMenosDe6GB`, `IaVmSemMemoriaParaOModelo`, `OllamaForaDoAr` |
| D15: busca por termo em menos de 2 s | O back cumpre até ~26 usuários simultâneos com 1 vCPU | `ApiMuitoLenta` (p95 > 2 s), `BackLoginLento` |
| D15: resposta da IA em menos de 10 s | 1 vCPU: 16,4 s (não cumpre); 2 vCPU: 6,9 s; 4 vCPU: 3,3 s | `IaLenta` (p95 > 10 s), `IaMuitoLenta` (> 30 s) |
| US-28: alerta de login anormal e download em massa | — | `MuitasFalhasDeLogin`, `PossivelForcaBruta`, `MuitasExportacoesDeDadosPessoais` |
| D9 / D11 / LGPD: dados protegidos | O monitor isolado deixa as portas de métricas fora da internet | firewall só libera o IP do monitor |

O teste de stress mostra quanto de máquina cada meta exige; os alertas avisam
no momento em que alguma deixar de ser cumprida.

## Estimativa: back com 300 usuários simultâneos

Não foi testado; é uma conta feita com os números medidos no back com 1 vCPU.

**Base medida:** ~40 req/s por vCPU nas telas comuns (~25 ms de CPU cada);
login com ~0,25 s de CPU; ~270 MB parado com 3 workers e 2 Postgres. Para
sobrar folga, cada vCPU deve trabalhar a no máximo 70%: **~28 req/s por vCPU**.

| Cenário | Comportamento | Carga | CPU necessária |
| --- | --- | --- | --- |
| A. Realista | 300 logados, um clique a cada ~20 s, ~4 chamadas por clique | ~60 req/s, mais 300 logins em 2 min (~0,6 vCPU) | ~3 vCPU, **4 vCPU** com folga |
| B. Pior caso | 300 usuários como no k6: 1 requisição/s sem parar | ~300 req/s | **~11 vCPU**: 3 VMs de 4 vCPU |

| Componente | Hoje (40 analistas) | 300, cenário A | 300, pior caso |
| --- | --- | --- | --- |
| back (Django) | 1 GB / 2 vCPU | **4 GB / 4 vCPU** | 3 VMs de 2 GB / 4 vCPU, com o nginx do front repartindo a carga |
| banco (Postgres) | junto do back | **VM própria, 4 GB / 2 vCPU**, `shared_buffers` ~1 GB | VM própria, 8 GB / 4 vCPU, com PgBouncer (3 × 36 conexões passa do limite de 100) |
| gunicorn | 3 workers × 4 threads | 9 workers × 4 threads (2 × vCPU + 1) | 9 × 4 em cada VM |

- **Memória do back:** 9 workers × ~70 MB ≈ 650 MB, mais ~300 MB do Ubuntu e
  do resto, dá 4 GB com folga. O Postgres sai para uma VM própria porque, com
  300 usuários, precisa de ~1 GB de cache e no teste disputava a CPU com o
  Django.
- **Nessa escala o gargalo passa a ser a IA.** Com 4 vCPU ela dá uma resposta
  a cada ~3,3 s (~18 por minuto). Se cada pessoa fizer 1 pergunta a cada
  10 min, são ~30 por minuto: a fila cresce e a meta D15 (< 10 s) é
  descumprida. Cada pergunta também prende uma thread do gunicorn enquanto
  espera; com 12 threads, 12 perguntas simultâneas travam as telas comuns.
  Para 300 usuários a IA precisaria de **GPU** (ou várias VMs de IA), e a
  pergunta teria que ir para uma **fila assíncrona** no back.
- **Limite da estimativa:** a conta supõe que a capacidade cresce em linha
  reta com as CPUs; na prática cresce um pouco menos. Para confirmar, basta
  rodar o mesmo k6 com 300 usuários e pausa de ~20 s entre cliques.

## Limitações do teste

- **Container não é VM.** Sem kernel e sem os ~150 MB do Ubuntu; os números
  de memória são otimistas, por isso as recomendações somam o SO.
- O gerador de carga roda no mesmo PC (12 núcleos); o limite de 1 vCPU por
  VM é aplicado pelo Docker (cgroups).
- Sem node-exporter dentro dos containers (ele leria o PC inteiro), os
  alertas de infraestrutura por VM foram validados com `promtool`, não
  disparados no laboratório. Os de aplicação dispararam de verdade.
- A rota da pergunta (`/api/perguntas/`) não entrou no stress do back: ela
  depende da IA, que foi medida diretamente no Ollama.
- Os eventos `die` em `marcos.json` são o reinício da VM antes de cada teste,
  não quedas.

---

# Monitoramento local: como subir

Prometheus, Grafana e Alertmanager rodando em Docker na máquina de
desenvolvimento, observando o Django, o front (Vite), o Ollama e os dois
Postgres.

```
               ┌──────────── Docker ────────────────────────────────┐
Django :8000 ◄─┤ Prometheus :9090 ── regras ──► Alertmanager :9093  │
Vite   :5173 ◄─┤   ▲  ▲  ▲                                           │
Ollama :11434◄─┤   │  │  └ blackbox (sondas "está no ar?")           │
               │   │  └── node-exporter (CPU, RAM, disco)            │
Postgres ◄─────┤   └───── postgres-exporter (rag e credenciais)      │
               │ Grafana :3000 ── lê Prometheus e Alertmanager       │
               └─────────────────────────────────────────────────────┘
```

## Subir

Pré-requisitos: Docker Desktop aberto e `pip install -r requirements.txt`
(traz o `django-prometheus`).

1. No `.env` do backend, libere o host que o Prometheus usa para chegar no
   Django:

   ```
   ALLOWED_HOSTS=localhost,127.0.0.1,host.docker.internal
   ```

2. Suba os bancos, o backend, o front e o Ollama como de costume.
3. Suba o monitoramento:

   ```bash
   docker compose -f monitoring/docker-compose.monitoring.yml up -d
   ```

| O quê | Endereço |
| --- | --- |
| Painel do Grafana | http://localhost:3000 (abre sem login; `admin`/`admin` para editar) |
| Prometheus (alvos, consultas, regras) | http://localhost:9090/targets |
| Alertmanager | http://localhost:9093 |
| Métricas do Django | http://localhost:8000/metrics |

Para parar: `docker compose -f monitoring/docker-compose.monitoring.yml down`
(acrescente `-v` para apagar o histórico).

## O que é medido

| Camada | Métricas | Origem |
| --- | --- | --- |
| Disponibilidade | API, Ollama e front respondendo; bancos no ar | blackbox, postgres-exporter |
| API (RED) | requisições/min, % de 5xx, latência p95 por rota | `django-prometheus` |
| IA | tempo de cada chamada ao Ollama (embed/chat), chamadas em andamento, sucesso/erro/timeout | `core_api/utils/metricas.py` |
| Segurança e LGPD | falhas de login, acessos negados, exportações de dados pessoais | `django-prometheus` por rota |
| Infraestrutura | CPU, memória, disco, conexões e tamanho dos bancos | node-exporter, postgres-exporter |

Nenhuma métrica tem usuário, e-mail ou texto da pergunta como rótulo (LGPD).
A rota `/metrics` fica fora de `/api/`, então o nginx da VM não a publica.

## Alertas e cenário

As regras estão em `prometheus/alertas.yml`, com os limites do cenário
hipotético (40 analistas, ~400 perguntas/dia, pico de ~30 req/min e 6
perguntas simultâneas, IA em CPU):

| SLO | Meta |
| --- | --- |
| Disponibilidade da API | 99,5% em horário comercial |
| Latência p95 das rotas comuns | < 500 ms |
| p95 da resposta da IA | < 10 s (decisão D15 do cliente) |
| Erros 5xx | < 1% |

Por padrão os alertas aparecem no Alertmanager e no painel. Para receber no
Discord/Telegram/e-mail, configure um receiver em `alertmanager/alertmanager.yml`.

## Simular carga

```bash
python monitoring/simular_carga.py normal              # navegação comum
python monitoring/simular_carga.py login-falho -t 40   # dispara MuitasFalhasDeLogin
python monitoring/simular_carga.py perguntas -n 6 -t 12  # 6 perguntas simultâneas à IA
```

Usa o usuário de `python manage.py seed_usuarios_demo` (ou `AKV_EMAIL` e
`AKV_SENHA`).

## Limitações do ambiente local

- No Windows, o node-exporter mede a máquina Linux do Docker Desktop (WSL).
  O disco `/mnt/host/c` é o C: do Windows.
- O cAdvisor (recursos por container) não funciona com o image store do
  containerd do Docker Desktop, então ficou de fora. Na VM Ubuntu ele funciona.
- Com o gunicorn de várias workers (VM), o `prometheus_client` precisa do modo
  multiprocesso (`PROMETHEUS_MULTIPROC_DIR`). O `runserver` local é um
  processo só e não precisa disso.
- O Ollama não tem `/metrics`: ele é medido por fora (sonda) e pelo Django
  (tempo de cada chamada).
