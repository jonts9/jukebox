# Jukebox Familiar

Um jukebox caseiro feito com Raspberry Pi, QR codes físicos e um cliente
extra para Cardputer (M5Stack). A ideia central é simular a experiência de
"colocar uma mídia física no aparelho": apontar um QR code para a câmera
toca a música/playlist correspondente, e retirar o QR pausa a reprodução.

Este README serve como manual de reinstalação completo — cobre desde o
sistema operacional até a configuração final de cada componente.

## Arquitetura

```
┌──────────────────┐         HTTP          ┌───────────────────────┐
│  Raspberry Pi      │ ───────────────────> │   Raspberry Pi B+      │
│  Zero W              │                       │   (servidor/player)   │
│  (camera + QR)       │                       │                        │
└──────────────────┘                       │  - Flask + mpv (IPC)   │
                                              │  - /admin  (cadastro)  │
┌──────────────────┐         HTTP          │  - /controle (web UI)  │
│  Cardputer           │ ───────────────────> │  - monta /mnt/umbrel   │
│  (M5Stack)            │                       │    via CIFS (Umbrel)   │
│  via Launcher         │                       └───────────────────────┘
└──────────────────┘
```

- **Servidor (Raspberry Pi B+)**: roda o `servidor.py` (Flask), controla o
  `mpv` via socket IPC, expõe endpoints HTTP para tocar/pausar/navegar, e
  serve duas páginas web (`/admin` para cadastro de mídias e `/controle`
  para controle remoto, com slider de progresso e volume). Acessa os
  arquivos de música via CIFS, montados a partir de um servidor Umbrel/NAS.
- **Cliente câmera (Raspberry Pi Zero W)**: lê QR codes via câmera CSI e
  informa o servidor sobre qual QR está visível, simulando uma mídia física
  sendo inserida/removida. Também expõe uma página de preview da câmera
  (não tempo real) para ajudar no ajuste de foco/enquadramento.
- **Cliente Cardputer (opcional)**: dispositivo M5Stack Cardputer com tela e
  teclado físico, rodando como um app dentro do Launcher (bmorcelli), com
  menu de navegação, configuração de Wi-Fi/servidor pelo teclado, e
  controle completo (play/pause, anterior/próxima, volume, seleção de
  mídia, scroll horizontal do nome da faixa).

---

## 1. Servidor (Raspberry Pi B+)

Sistema operacional: Raspberry Pi OS (testado em Trixie/Bookworm).

### 1.1. Sistema base

```bash
sudo apt update
sudo apt upgrade -y
```

### 1.2. Montagem do compartilhamento de rede (CIFS/Umbrel)

O servidor precisa acessar os arquivos de música, armazenados num
Umbrel/NAS via Samba.

```bash
sudo apt install -y cifs-utils
sudo mkdir -p /mnt/umbrel
sudo nano /etc/cifs-credentials
```

Conteúdo do arquivo de credenciais:
```
username=SEU_USUARIO
password=SUA_SENHA
```

```bash
sudo chmod 600 /etc/cifs-credentials
```

Adiciona ao `/etc/fstab` — **usa o IP direto**, não o hostname `.local`,
para evitar dependência de resolução mDNS (pode falhar de forma
intermitente):

```bash
sudo nano /etc/fstab
```

Adiciona a linha (ajusta o IP e o nome do share conforme o seu Umbrel):
```
//IP_DO_UMBREL/storage /mnt/umbrel cifs credentials=/etc/cifs-credentials,vers=3.0,uid=1000,gid=1000,_netdev,nofail 0 0
```

```bash
sudo systemctl daemon-reload
sudo mount -a
ls /mnt/umbrel   # confirma que listou os arquivos normalmente
```

### 1.3. Dependências do servidor

```bash
sudo apt install -y python3-pip mpv ffmpeg
pip3 install flask --break-system-packages
```

### 1.4. Suporte a YouTube (yt-dlp)

A versão do `yt-dlp` do repositório APT costuma ficar desatualizada e
falhar em vídeos/lives recentes do YouTube. Instala via pip, que tende a
ser mais atual:

```bash
pip3 install -U yt-dlp --break-system-packages
```

**Importante**: garante que `~/.local/bin` está no `PATH`, senão o `mpv`
(rodando como serviço systemd) não encontra o `yt-dlp`:

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
which yt-dlp   # deve apontar para ~/.local/bin/yt-dlp
```

Esse PATH também precisa ser declarado explicitamente no arquivo de
serviço systemd (ver seção 1.6), já que serviços não carregam o
`.bashrc`.

### 1.5. Estrutura de arquivos do servidor

```bash
mkdir -p /home/pi/jukebox/sons
cd /home/pi/jukebox
```

Copia `servidor.py` e `gerar_beeps.py` para essa pasta, e gera os sons de
feedback (beeps de confirmação/erro):

```bash
python3 gerar_beeps.py
```

Cria o `lookup.json` inicial (pode começar vazio ou copiar de
`lookup.example.json`):

```bash
echo '{}' > /home/pi/jukebox/lookup.json
```

### 1.6. Rodar o servidor

Teste manual:
```bash
cd /home/pi/jukebox
python3 servidor.py
```

Acessa `http://IP_DO_BPLUS:5000/admin` para cadastrar mídias, ou
`http://IP_DO_BPLUS:5000/controle` para o controle remoto web.

### 1.7. Rodar como serviço (systemd)

```bash
sudo nano /etc/systemd/system/jukebox-servidor.service
```

```ini
[Unit]
Description=Jukebox - Servidor (player de midia)
After=network-online.target remote-fs.target
Wants=network-online.target
Requires=mnt-umbrel.mount

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/jukebox
Environment="PATH=/home/pi/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStart=/usr/bin/python3 /home/pi/jukebox/servidor.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

> Confirma o nome exato da unit de mount com
> `systemctl list-units --type=mount | grep umbrel` — se o ponto de
> montagem for diferente de `/mnt/umbrel`, o nome da unit muda.

```bash
sudo systemctl daemon-reload
sudo systemctl enable jukebox-servidor.service
sudo systemctl start jukebox-servidor.service
sudo systemctl status jukebox-servidor.service
```

Ver logs em tempo real:
```bash
sudo journalctl -u jukebox-servidor.service -f
```

Depois de editar `servidor.py`, basta reiniciar o serviço (não precisa de
`daemon-reload`, que só é necessário ao editar o próprio arquivo
`.service`):
```bash
sudo systemctl restart jukebox-servidor.service
```

---

## 2. Cliente câmera (Raspberry Pi Zero W)

### 2.1. Sistema base

```bash
sudo apt update
sudo apt upgrade -y
```

Habilita a câmera (geralmente automático no Raspberry Pi OS atual, mas
confirma):
```bash
rpicam-hello --list-cameras
```

Se não detectar, confere o cabo CSI (o Zero usa o conector CSI estreito,
diferente do B+/3/4, que usam o conector largo — cabos não são
intercambiáveis entre os dois formatos).

### 2.2. Dependências do cliente

```bash
sudo apt install -y python3-opencv python3-pip libzbar0t64 python3-picamera2
pip3 install pyzbar requests flask --break-system-packages
```

> Em versões mais antigas do Raspberry Pi OS, o pacote pode se chamar
> `libzbar0` em vez de `libzbar0t64` (mudança decorrente da transição
> `time_t` de 64 bits no Debian).

### 2.3. Montagem CIFS (opcional)

No modelo atual, o **cliente não precisa montar o CIFS** — ele só lê QR
codes e envia o código via HTTP para o servidor, que é quem acessa os
arquivos de música.

### 2.4. Estrutura de arquivos do cliente

```bash
mkdir -p /home/pi
```

Copia `cliente.py` para `/home/pi/cliente.py` e edita o IP do servidor:
```python
SERVIDOR_URL = "http://IP_DO_BPLUS:5000"
```

### 2.5. Rodar o cliente

Teste manual:
```bash
python3 /home/pi/cliente.py
```

Preview da câmera (útil para ajustar foco/enquadramento remotamente, sem
monitor): `http://IP_DO_ZERO:8000/`

### 2.6. Rodar como serviço (systemd)

```bash
sudo nano /etc/systemd/system/jukebox-cliente.service
```

```ini
[Unit]
Description=Jukebox - Cliente (leitor de QR via camera)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi
ExecStart=/usr/bin/python3 /home/pi/cliente.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable jukebox-cliente.service
sudo systemctl start jukebox-cliente.service
sudo systemctl status jukebox-cliente.service
```

### 2.7. Ajuste físico da câmera

- **Foco**: módulos OV5647 (Camera v1) têm lente ajustável manualmente;
  gire devagar observando um stream ao vivo (ver dica abaixo) até a
  imagem ficar nítida a ~20-40cm de distância.
- **LEDs infravermelhos** (se o módulo tiver, geralmente para "visão
  noturna"): cobrem com fita isolante preta, pois causam reflexo/névoa na
  leitura de QR em ambientes mais escuros. Alternativa mais elegante:
  cobrir o sensor LDR da placa (não os LEDs), evitando que ele ligue os
  LEDs automaticamente.

Stream ao vivo para ajuste de foco (alternativa ao preview web do
`cliente.py`, útil durante a instalação inicial antes do serviço estar
no ar):
```bash
rpicam-vid -t 0 --width 1296 --height 972 --framerate 15 --inline -o udp://IP_DO_SEU_COMPUTADOR:8888
```
No computador (com VLC instalado), abre **Mídia → Abrir Fluxo de Rede**:
`udp://@:8888`

---

## 3. Cliente Cardputer (M5Stack, opcional)

### 3.1. Ambiente de desenvolvimento

1. Instala a Arduino IDE 2.
2. **File → Preferences**, adiciona em "Additional Boards Manager URLs":
   ```
   https://espressif.github.io/arduino-esp32/package_esp32_index.json
   ```
3. **Tools → Board → Boards Manager**, instala o pacote **esp32 (by
   Espressif Systems)**.
4. **Sketch → Include Library → Manage Libraries**, instala:
   - `M5GFX`
   - `M5Unified`
   - `M5Cardputer`
5. **Tools → Board → esp32 → ESP32S3 Dev Module**.

### 3.2. Compilar e testar via cabo (opcional, recomendado na primeira vez)

Conecta o Cardputer via USB, seleciona a porta em **Tools → Port**, abre
`cardputer_jukebox.ino` e clica em **Upload**.

### 3.3. Gerar o `.bin` para instalar no Launcher

Se você já usa o Launcher (bmorcelli) e quer manter os outros apps
(Bruce, Marauder, etc):

1. **Sketch → Export Compiled Binary**.
2. Localiza a pasta de build gerada dentro da pasta do sketch (ex:
   `cardputer_jukebox/build/esp32.esp32.esp32s3/`). Ela contém vários
   arquivos `.bin` — **use especificamente o `cardputer_jukebox.ino.bin`**
   (o binário do app sozinho, sem bootloader/partições). Os demais, como
   `cardputer_jukebox.ino.merged.bin`, são para gravação direta via cabo
   e **não** servem para o Launcher.
3. Copia esse `.bin` para um cartão microSD formatado em FAT32.
4. Insere o SD no Cardputer, abre o menu de **SD Card** no Launcher,
   seleciona o `.bin` e escolhe **Instalar**.

> A pasta `build/` inteira é gerada a partir do `.ino` a cada compilação
> — não precisa fazer parte do controle de versão.

### 3.4. Configuração de Wi-Fi e servidor

Na primeira execução (ou se as credenciais salvas falharem), o Cardputer
abre uma rede Wi-Fi própria (`Jukebox-Config`, sem senha). Conecta um
celular nela e acessa `http://192.168.4.1` para configurar a rede real.

Alternativamente, tudo (SSID, senha, IP do servidor, porta) pode ser
configurado direto pelo teclado físico, através do menu: `Tab` →
Configurações.

### 3.5. Controles do Cardputer

**Modo normal:**

| Tecla | Ação |
|---|---|
| `Enter` | Play/Pause |
| `,` | Anterior |
| `/` | Próxima |
| `;` | Volume +10 |
| `.` | Volume -10 |
| `Tab` | Abre o menu |

**Dentro de menus/listas:**

| Tecla | Ação |
|---|---|
| `;` / `.` | Navega para cima/baixo |
| `Enter` | Seleciona/confirma |
| `` ` `` | Volta/cancela |

**Em campos de texto** (SSID, senha, IP, porta):

| Tecla | Ação |
|---|---|
| (digitação normal) | Insere caractere |
| `Backspace` | Apaga caractere anterior |
| `Fn` + `,` / `.` | Move o cursor esquerda/direita |
| `Enter` | Confirma |
| `` ` `` | Cancela |

---

## 4. Ferramentas auxiliares (rodam no seu computador)

### 4.1. Gerador de QR codes para impressão

Abre `tools/gerador_qrcodes.html` direto no navegador (não precisa de
servidor nem internet — a lib de geração de QR está embutida no
arquivo). Ajusta os parâmetros (tamanho do QR, margens, pares por linha)
e clica em **Imprimir / salvar PDF**.

Layout: QR codes organizados em pares lado a lado, com margem superior
para escrever o nome da mídia a caneta, e uma linha pontilhada vertical
indicando onde dobrar (o par vira frente/verso do mesmo cartão físico
após dobrar e plastificar).

---

## 5. Estrutura do `lookup.json`

Cada entrada mapeia um código de QR (ou identificador livre) a uma mídia:

```json
{
  "jbx-001": {
    "tipo": "arquivo",
    "path": "/mnt/umbrel/musicas/exemplo.mp3",
    "loop": true
  },
  "jbx-002": {
    "tipo": "pasta",
    "path": "/mnt/umbrel/musicas/playlists/exemplo",
    "loop": true
  },
  "jbx-003": {
    "tipo": "m3u",
    "path": "/mnt/umbrel/musicas/playlists/exemplo.m3u",
    "loop": true
  },
  "jbx-004": {
    "tipo": "youtube",
    "path": "https://www.youtube.com/watch?v=XXXXXXXXXXX",
    "loop": false
  },
  "comando:proxima": {
    "tipo": "comando",
    "acao": "proxima"
  },
  "comando:anterior": {
    "tipo": "comando",
    "acao": "anterior"
  }
}
```

- **Tipos suportados**: `arquivo`, `pasta`, `m3u`, `youtube`, `comando`
  (`proxima`/`anterior`).
- **`loop`** (opcional, padrão `true`): se a mídia repete enquanto o QR
  estiver visível. Recomendado deixar `false` para mídias avulsas
  tocadas via formulário de URL no `/controle`.
- A edição mais prática é pela interface web `/admin`, que já gera essa
  estrutura automaticamente (incluindo navegação pelos arquivos do
  `/mnt/umbrel` sem precisar digitar paths manualmente).

---

## 6. Geração de QR codes em lote (IDs pré-definidos)

Fluxo recomendado: gera um lote de QR codes com IDs neutros (ex:
`jbx-001` a `jbx-030`) usando a ferramenta da seção 4.1, imprime e
plastifica todos de uma vez, e só depois vincula cada um a uma mídia
real pela interface `/admin` — assim os cartões físicos nunca precisam
ser reimpressos, mesmo trocando o conteúdo vinculado.

---

## 7. Limitações conhecidas

- **Lives do YouTube** são instáveis nesse setup — o CDN do YouTube troca
  de servidor no meio da transmissão (URLs assinadas com expiração
  curta), e o `mpv`/`ffmpeg` não se recupera bem dessa troca em streams
  HLS ao vivo, mesmo com flags de reconexão. Vídeos gravados funcionam
  normalmente. Recomendação: preferir versões gravadas/compiladas em vez
  de lives quando possível.
- O servidor Flask roda em modo de desenvolvimento (não é um servidor de
  produção WSGI), o que é aceitável para uso doméstico na rede local, mas
  não deve ser exposto à internet.
- As interfaces `/admin` e `/controle` não têm autenticação — assumem uso
  em rede doméstica confiável.
- O Cardputer precisa estar na mesma rede que o servidor; não há suporte
  a redes diferentes/VPN nessa versão.

---

## 8. Troubleshooting rápido

| Sintoma | Causa provável | Solução |
|---|---|---|
| `mount error: could not resolve address` | mDNS falhando para `.local` | Usa o IP direto no `/etc/fstab` |
| `yt-dlp` falha com "Requested format is not available" | Versão desatualizada / SABR do YouTube | `pip3 install -U yt-dlp --break-system-packages` |
| Áudio do YouTube não toca via systemd, mas funciona no terminal | `yt-dlp` fora do `PATH` do serviço | Adiciona `Environment="PATH=..."` no `.service` |
| `Camera frontend has timed out` | Cabo CSI mal encaixado | Desliga o Pi, reencaixa o cabo, liga de novo |
| Servidor não reconhece QR mas câmera detecta | Código não cadastrado no `lookup.json` | Cadastra pelo `/admin` |
| Música não pausa/retoma ao tirar/recolocar o QR | Cliente não está reenviando ao reaparecer o mesmo código | Confirma a lógica de `pausa_ja_enviada` no `cliente.py` |
| Cardputer: `'TipoX' was not declared in this scope` ao compilar/exportar | Geração automática de protótipos da Arduino IDE falha com `R"HTML(...)"` (raw string) no sketch | Protótipos de função e `enum`s já declarados manualmente no topo do `.ino` — se voltar a acontecer após editar, confirma se a nova função foi adicionada também ao bloco de protótipos |