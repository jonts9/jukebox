# Cardputer Jukebox

Cliente do Jukebox para M5Stack Cardputer, rodando como app dentro do
Launcher (bmorcelli). Permite controlar o servidor (play/pause, volume,
seleção de mídias, etc.) pelo teclado físico do Cardputer.

---

## Requisitos

- Arduino IDE 2
- Pacote de placas **esp32 by Espressif Systems**
- Bibliotecas: `M5GFX`, `M5Unified`, `M5Cardputer`

---

## Configuração do ambiente (primeira vez)

### 1. Adicionar suporte a ESP32

**File → Preferences**, adiciona em "Additional Boards Manager URLs":
```
https://espressif.github.io/arduino-esp32/package_esp32_index.json
```

**Tools → Board → Boards Manager**, instala **esp32 (by Espressif Systems)**.

### 2. Instalar bibliotecas

**Sketch → Include Library → Manage Libraries**, instala nessa ordem:
- `M5GFX`
- `M5Unified`
- `M5Cardputer`

### 3. Selecionar a placa

**Tools → Board → esp32 → ESP32S3 Dev Module**

---

## Compilar e gravar

### Via cabo (desenvolvimento/teste)

Conecta o Cardputer via USB, seleciona a porta em **Tools → Port** e
clica em **Upload**.

### Via Launcher (uso normal)

1. **Sketch → Export Compiled Binary**
2. Localiza a pasta de build gerada:
   ```
   cardputer_jukebox/build/esp32.esp32.esp32s3/
   ```
3. Usa o arquivo **`cardputer_jukebox.ino.bin`** — não o
   `cardputer_jukebox.ino.merged.bin` (esse é para gravação direta via
   cabo e não serve para o Launcher).
4. Copia o `.bin` para um cartão microSD formatado em FAT32.
5. Insere o SD no Cardputer, abre o menu **SD Card** no Launcher,
   seleciona o `.bin` e escolhe **Instalar**.

> A pasta `build/` não precisa ser versionada — é um artefato de build
> reproduzível a partir do `.ino`.

---

## Configuração inicial (primeira execução)

Na primeira execução, ou se as credenciais de Wi-Fi salvas falharem, o
Cardputer abre uma rede própria **`Jukebox-Config`** (sem senha). Conecta
um celular nela e acessa `http://192.168.4.1` para configurar a rede real.

Alternativamente, Wi-Fi, IP do servidor e porta podem ser configurados
direto pelo teclado: `Tab` → **Configurações**.

O IP padrão do servidor está definido no código:
```cpp
String servidorIp = "192.168.31.197";
int servidorPorta = 5000;
```
Se necessário, edita antes de compilar, ou configura pelo menu após gravar.

---

## Controles

### Modo normal

| Tecla | Ação |
|---|---|
| `Enter` | Play/Pause |
| `,` | Faixa anterior |
| `/` | Próxima faixa |
| `;` | Volume +10 |
| `.` | Volume -10 |
| `Tab` | Abre o menu |

### Dentro de menus e listas

| Tecla | Ação |
|---|---|
| `;` / `.` | Navega para cima/baixo |
| `Enter` | Seleciona / confirma |
| `` ` `` | Volta / cancela |

### Em campos de texto (SSID, senha, IP, porta)

| Tecla | Ação |
|---|---|
| (digitação normal) | Insere caractere |
| `Backspace` | Apaga caractere anterior |
| `Fn` + `,` | Move cursor para a esquerda |
| `Fn` + `.` | Move cursor para a direita |
| `Enter` | Confirma |
| `` ` `` | Cancela |

---

## Nota sobre compilação

O sketch usa `R"HTML(...)"` (raw string literal) para o HTML do portal de
configuração de Wi-Fi. Isso pode confundir o gerador automático de
protótipos de função da Arduino IDE, causando erros como:

```
'TipoX' was not declared in this scope
```

Para evitar esse problema, todos os protótipos de função e o enum
`CampoTextoDestino` são declarados explicitamente no topo do arquivo,
logo após os `#include`. Se você adicionar novas funções ao sketch,
declare o protótipo correspondente nesse bloco também.