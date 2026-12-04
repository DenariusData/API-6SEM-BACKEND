# Deploy na VM

O sistema roda numa VM Ubuntu Server na rede local. A cada push no `develop`
(inclusive o merge de um PR), o GitHub Actions atualiza a VM sozinho.

## Como fica a VM

```
navegador ──► nginx :80 ──┬─ /api/... ──► gunicorn 127.0.0.1:8000 (Django)
                          │                 ├─► Postgres rag          127.0.0.1:5434 (Docker, pgvector)
                          │                 ├─► Postgres credenciais  127.0.0.1:5433 (Docker)
                          │                 └─► Ollama                127.0.0.1:11434 (bge-m3, llama3.2)
                          └─ resto ─────► /var/www/akavision (build do front)
```

- Só as portas 22 (SSH) e 80 (site) ficam abertas na rede (ufw). Bancos,
  backend e Ollama escutam só em `127.0.0.1`.
- Código em `/opt/akavision/backend` e `/opt/akavision/frontend`, do usuário
  `deploy`, que também roda o backend e o runner do GitHub Actions.
- O `.env` com as senhas é gerado na VM pelo `instalar-vm.sh` e nunca vai
  para o git.

## Arquivos

| Arquivo | Para quê |
| --- | --- |
| `instalar-vm.sh` | instalação inicial de cada VM (papel `tudo`, `front`, `back` ou `ia`): usuário, código, `.env`, bancos, migrations, serviço, front, nginx, Ollama e firewall |
| `preparar-clone.sh` | prepara um clone da VM original para virar a VM do front ou da IA |
| `docker-compose.prod.yml` | os dois Postgres, com senha do `.env` e porta só local |
| `gunicorn.conf.py` | servidor de aplicação: 3 workers x 4 threads, timeout de 620 s para a IA; endereço em `GUNICORN_BIND` |
| `akavision-backend.service` | serviço systemd do gunicorn (sobe com a VM, reinicia se cair) |
| `nginx-akavision.conf` | site na porta 80: front estático e `/api/` para o gunicorn (local ou na VM do back) |
| `../.github/workflows/deploy.yml` | deploy automático do backend a cada push no `develop` |

## Instalação

Na VM, com git, nginx, Docker, Node 22 e Ollama (`bge-m3` e `llama3.2`) já
instalados:

```bash
curl -fsSL https://raw.githubusercontent.com/DenariusData/API-6SEM-BACKEND/develop/deploy/instalar-vm.sh -o ~/instalar-vm.sh
sudo systemd-run --unit=instalar-akavision --collect --setenv=HOME=/root bash /home/$USER/instalar-vm.sh
journalctl -u instalar-akavision -f
```

Sem argumento, o script instala tudo numa VM só (papel `tudo`). Para
separar em três VMs, ver "Três VMs: front, back e IA" abaixo.

Depois, registrar o runner self-hosted da organização na VM, como usuário
`deploy` e com a label `akavision` (deploy do back) e `akavision-front`
(deploy do front). Numa VM só, um runner com as duas labels.

## Deploy automático

`deploy.yml` (backend): `git reset` para o commit do push, `uv pip install`,
migrations nos dois bancos, `systemctl restart akavision-backend` e espera a
API responder 401 em `/api/auth/me/`.

O usuário `deploy` só tem permissão de `sudo` para reiniciar o backend. Uma
mudança em `akavision-backend.service` ou em `nginx-akavision.conf` não é
aplicada pelo deploy automático: rode de novo o `instalar-vm.sh`.

## Três VMs: front, back e IA

Cada parte numa VM própria, na mesma rede. O navegador só fala com o front;
o banco e a IA não ficam expostos na rede.

```
navegador ──► VM front :80 (nginx) ──┬─ resto ──► /var/www/akavision (build do front)
                                     └─ /api/ ──► VM back :8000 (gunicorn, Django)
                                                    ├─► Postgres rag e credenciais  127.0.0.1 (Docker)
                                                    └─► VM ia :11434 (Ollama: bge-m3, llama3.2)
```

| VM | Papel | Portas abertas (ufw) | Runner do GitHub |
| --- | --- | --- | --- |
| `akavision-front` | nginx com o build do front | 22, 80 | `akavision-front` (deploy do front) |
| `akavision` | Django e os dois bancos | 22, 8000 só para o IP do front | `akavision` (deploy do back) |
| `akavision-ia` | só o Ollama | 22, 11434 só para o IP do back | nenhum: os modelos quase não mudam |

- O Ollama não tem senha e o gunicorn não tem HTTPS: por isso cada porta só
  aceita a VM que precisa dela.
- O back aceita o Ollama em outra VM só por IP da rede interna (AKA-103,
  D1: sem chamada externa).
- **As três VMs precisam de IP fixo**: se um IP mudar, a ligação entre
  elas quebra. Por isso elas ficam numa Rede NAT própria do VirtualBox
  (`akavision-net`), com o IP de cada uma fixado pelo MAC no DHCP do
  VirtualBox. Não depende do roteador da casa e vai junto com as VMs para
  outro PC (é só recriar a rede com os comandos abaixo).

### Rede NAT `akavision-net` (VirtualBox)

| VM | MAC | IP fixo | SSH a partir do PC |
| --- | --- | --- | --- |
| `akavision` (back) | 08:00:27:9c:29:f8 | 10.10.10.5 | `ssh -p 2205 vboxuser@127.0.0.1` |
| `akavision-front` | 08:00:27:e2:54:2c | 10.10.10.6 | `ssh -p 2206 vboxuser@127.0.0.1` |
| `akavision-ia` | 08:00:27:a6:20:f4 | 10.10.10.7 | `ssh -p 2207 vboxuser@127.0.0.1` |

O site abre pelo IP do PC que roda as VMs (`http://<IP do PC>`): a porta 80
do PC é redirecionada para o front. Só o front e o SSH ficam acessíveis de
fora; o back e a IA só são alcançados de dentro da rede.

Criar a rede (no PC, PowerShell; troque os MACs se as VMs forem outras):

```powershell
$vb = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
& $vb natnetwork add --netname akavision-net --network 10.10.10.0/24 --enable --dhcp on
& $vb natnetwork modify --netname akavision-net --port-forward-4 "site:tcp:[]:80:[10.10.10.6]:80"
& $vb natnetwork modify --netname akavision-net --port-forward-4 "ssh-back:tcp:[]:2205:[10.10.10.5]:22"
& $vb natnetwork modify --netname akavision-net --port-forward-4 "ssh-front:tcp:[]:2206:[10.10.10.6]:22"
& $vb natnetwork modify --netname akavision-net --port-forward-4 "ssh-ia:tcp:[]:2207:[10.10.10.7]:22"
& $vb dhcpserver add --network=akavision-net --server-ip=10.10.10.3 --netmask=255.255.255.0 --lower-ip=10.10.10.100 --upper-ip=10.10.10.200 --enable
& $vb dhcpserver modify --network=akavision-net --set-opt=3 10.10.10.1 --set-opt=6 10.10.10.1
& $vb dhcpserver modify --network=akavision-net --mac-address=08:00:27:9c:29:f8 --fixed-address=10.10.10.5
& $vb dhcpserver modify --network=akavision-net --mac-address=08:00:27:e2:54:2c --fixed-address=10.10.10.6
& $vb dhcpserver modify --network=akavision-net --mac-address=08:00:27:a6:20:f4 --fixed-address=10.10.10.7
# Cada VM desligada: placa de rede 1 na Rede NAT
& $vb modifyvm akavision --nic1 natnetwork --nat-network1 akavision-net
```

### Montando a partir da VM única (clones do VirtualBox)

A VM original (`akavision`) vira o back: os bancos e os PDFs continuam nela.
Front e IA são clones dela, que já trazem o Ubuntu, o Node e os modelos do
Ollama.

1. No VirtualBox, com a original desligada, clonar duas vezes (clone
   completo, MAC novo) e ligar cada clone primeiro na rede **host-only**,
   sem internet: assim ele não disputa IP com a original nem pega os deploys
   com o runner que veio copiado.
2. Em cada clone, rodar o `preparar-clone.sh` (nome novo, machine-id e chaves
   SSH novos, runner e dados do back copiados apagados). O `--mac` é a trava
   que impede rodar na original:

   ```bash
   sudo bash preparar-clone.sh --nome akavision-ia --papel ia --mac <MAC do clone>
   ```

   A VM desliga no fim. Ligar a placa de rede na Rede NAT `akavision-net`
   (acima) e ligar a VM.
3. Rodar o `instalar-vm.sh` com o papel de cada VM:

   ```bash
   # VM da IA
   sudo systemd-run --unit=instalar-akavision --collect --setenv=HOME=/root \
     bash instalar-vm.sh ia --ip-back 10.10.10.5
   # VM do front
   sudo systemd-run --unit=instalar-akavision --collect --setenv=HOME=/root \
     bash instalar-vm.sh front --ip-back 10.10.10.5
   # VM do back (a original); --url-site é o endereço que o navegador usa
   sudo systemd-run --unit=instalar-akavision --collect --setenv=HOME=/root \
     bash instalar-vm.sh back --ip-front 10.10.10.6 --ip-ia 10.10.10.7 \
     --url-site http://<IP do PC>
   journalctl -u instalar-akavision -f
   ```

   No back, o script ajusta no `.env` só os endereços (`ALLOWED_HOSTS`,
   `FRONTEND_URL`, `OLLAMA_URL`, `GUNICORN_BIND`); as senhas não mudam.
   O nginx do front chama o back com o Host `10.10.10.5:8000`, então o
   back aceita o site aberto por qualquer endereço (IP do PC ou do front).
4. Registrar o runner da VM do front, como usuário `deploy` e com a label
   `akavision-front` (mesmo passo a passo do runner original). O deploy do
   front só roda depois disso.

O `testar_bge_m3_local.py` continua exigindo `localhost`: ele mede a CPU e
a RAM da máquina onde roda, então deve ser rodado na própria VM da IA.

## Verificação de integridade dos arquivos (AKA-78)

Na VM do back, agende o comando que confere o hash dos PDFs e avisa o
administrador por e-mail se muitos arquivos mudarem ou sumirem de uma vez
(possível ransomware). `crontab -e` com o usuário do serviço:

```
0 * * * * cd /opt/akavision/backend && .venv/bin/python manage.py verificar_integridade_arquivos >> /var/log/akavision-integridade.log 2>&1
```

Ajuste o caminho para onde o back está instalado. Para o e-mail sair de
verdade, configure `EMAIL_BACKEND` e as variáveis `EMAIL_*` no `.env`.

## Backup e restauração sem trazer de volta quem foi excluído (AKA-119)

Quem pediu a exclusão da conta (LGPD art. 18, VI) não pode voltar com um
backup antigo. A regra fica no próprio banco, sem arquivo fora dele:

- Cada exclusão grava o uuid (só ele e a data) na tabela `exclusao_titular`
  do banco de credenciais, na mesma transação que apaga o usuário. O banco
  recusa `UPDATE` e `DELETE` nessa tabela.
- Um **trigger** em `usuario` barra a volta de qualquer uuid dessa tabela
  (`pg_restore --data-only`, `INSERT` direto, ORM).
- A **função** `aplicar_exclusoes_credenciais()` apaga de `usuario` quem estiver
  na tabela. Ela cobre a restauração completa (`--clean`), em que o `pg_dump`
  só recria o trigger depois de carregar os dados.
- O log de auditoria (ação `EXCLUIDO`, no banco de negócio) guarda o mesmo uuid.
  O comando `reaplicar_exclusoes` junta a tabela e o log e refaz também a
  limpeza do banco de negócio.
- Se alguém voltar mesmo assim, o **login** dele apaga a conta de novo e é
  recusado.

### Backup

Backup normal do PostgreSQL, dos dois bancos (nada de especial):

```bash
docker exec credenciais-postgres pg_dump -U credenciais -Fc -f /tmp/credenciais.dump credenciais
docker exec rag-postgres pg_dump -U rag -Fc -f /tmp/rag.dump rag
docker cp credenciais-postgres:/tmp/credenciais.dump ./credenciais-$(date +%F).dump
docker cp rag-postgres:/tmp/rag.dump ./rag-$(date +%F).dump
```

### Restaurar o banco de credenciais (sobre um banco que já existe)

A tabela `exclusao_titular` **não pode voltar a um estado antigo**, por isso o
`pg_restore` pula essa tabela por uma lista (`-L`). Pare o backend antes e só
libere depois do último passo:

```bash
docker cp ./credenciais-AAAA-MM-DD.dump credenciais-postgres:/tmp/credenciais.dump
docker exec credenciais-postgres sh -c "pg_restore -l /tmp/credenciais.dump | grep -v exclusao_titular > /tmp/lista.txt"
docker exec credenciais-postgres pg_restore -U credenciais -d credenciais --clean --if-exists -L /tmp/lista.txt /tmp/credenciais.dump
docker exec credenciais-postgres psql -U credenciais -d credenciais -c "SELECT aplicar_exclusoes_credenciais();"
```

O `SELECT` mostra quantos titulares voltaram com o backup e foram apagados de
novo. Rodar de novo devolve 0.

### Restaurar o banco de negócio

Restaure o `rag.dump` com `pg_restore --clean --if-exists` e depois refaça a
limpeza dos dados dos titulares excluídos (perguntas à IA, permissões, dados do
perfil):

```bash
cd /opt/akavision/backend
sudo -u deploy .venv/bin/python manage.py reaplicar_exclusoes --simular   # mostra quantos voltaram
sudo -u deploy .venv/bin/python manage.py reaplicar_exclusoes             # apaga de novo
```

Cada titular apagado de novo vai para o log de auditoria. Rodar duas vezes não
muda nada.

### Backup próprio do registro de exclusões

O registro de exclusões vive dentro do banco. Se o **servidor inteiro** for
perdido (disco, VM), ele se perde junto, e um backup completo mais antigo traria
de volta quem excluiu a conta depois dele. Por isso o registro tem um arquivo
próprio: pequeno, só com uuid e data (sem dado pessoal), gerado com **mais
frequência que o backup dos usuários** e guardado **fora do servidor do banco**.

```bash
cd /opt/akavision/backend
sudo -u deploy .venv/bin/python manage.py exportar_exclusoes --arquivo /caminho/seguro/exclusoes-$(date +%F).csv
```

Para rodar todo dia, às 2h, no cron da VM (ajuste o destino para uma pasta que
seja copiada para fora da VM):

```bash
0 2 * * * cd /opt/akavision/backend && .venv/bin/python manage.py exportar_exclusoes --arquivo /caminho/seguro/exclusoes-$(date +\%F).csv >> /var/log/akavision-exclusoes.log 2>&1
```

Se ninguém agendar e guardar esse arquivo fora da VM, o comando existe mas não
protege nada.

**Quando o banco inteiro foi perdido**, restaure os usuários, carregue o arquivo
de exclusões mais recente e aplique:

```bash
# 1. restaure o dump dos usuários (banco novo: sem o -L)
# 2. carregue o registro (só acrescenta, nunca remove nem altera)
sudo -u deploy .venv/bin/python manage.py importar_exclusoes --arquivo /caminho/seguro/exclusoes-AAAA-MM-DD.csv
# 3. apague de novo quem voltou com o backup e refaça a limpeza do banco de negócio
sudo -u deploy .venv/bin/python manage.py reaplicar_exclusoes
```

Limite: quem excluiu a conta **depois** do último arquivo exportado ainda pode
voltar. Por isso a frequência do arquivo define a janela de risco: diário deixa
até 24 horas descobertas.

### Restaurar num banco novo e vazio

Em um servidor novo não há tabela a proteger: restaure o dump inteiro, sem o
`-L`. A tabela `exclusao_titular` volta com o backup, e o trigger e a função já
valem. Em seguida rode o `reaplicar_exclusoes`, que completa a lista com o log.

Limite: se os **dois** bancos forem restaurados sem o `-L`, a tabela e o log
voltam ao mesmo ponto antigo e perdem as exclusões mais recentes. Sempre pule a
tabela ao restaurar sobre um banco que já existe.

Quem quiser voltar a usar o sistema depois de excluído faz um cadastro novo,
com outro id: nada da conta antiga é recuperado.

## Prova de consentimento dos termos (AKA-109)

Cada versão de termo tem um hash SHA-256, e cada resposta do usuário guarda o
hash do termo e do conjunto em vigor. O banco recusa alterar ou apagar uma
resposta e alterar o conteúdo de um termo. O deploy já cobre a parte de
instalação: o `migrate` do banco `default` cria as colunas, preenche os hashes
dos termos e das respostas que já existem e cria os triggers (migrations
`core_api/0019` e `0020`).

Conferir que nada foi alterado, na VM do back:

```bash
cd /opt/akavision/backend
sudo -u deploy .venv/bin/python manage.py verificar_termos
```

Imprime `Íntegro: N termos e M respostas conferidos` ou lista cada diferença e
sai com erro. Pode ir no cron, junto com a verificação de integridade dos
arquivos:

```bash
30 3 * * * cd /opt/akavision/backend && .venv/bin/python manage.py verificar_termos >> /var/log/akavision-termos.log 2>&1
```

O comprovante de um usuário (o que ele respondeu, quando e diante de qual hash)
sai pelo administrador em `GET /api/termos/comprovante/?usuario_id=<uuid>`.

O usuário do banco que a aplicação usa **não deve ser dono das tabelas**: o dono
poderia desligar os triggers. O `TRUNCATE` não é bloqueado pelo trigger.

## Comandos úteis na VM

```bash
sudo systemctl status akavision-backend   # backend
journalctl -u akavision-backend -f        # log do backend
sudo systemctl status nginx ollama docker
docker ps                                 # bancos
```
