/*
  Jukebox - Cliente Cardputer (completo)

  Navegacao de menus:
    Tab        -> Abre menu principal
    ; / .      -> Navega itens do menu/lista
    Enter      -> Seleciona / confirma
    ` (backt.) -> Volta / cancela

  Nos campos de texto:
    Digita normalmente pelo teclado
    Fn + , / . -> Move o cursor esquerda/direita
    Backspace  -> Apaga caractere antes do cursor
    Enter      -> Confirma e salva
    `          -> Cancela sem salvar

  Modo normal (fora dos menus):
    Enter      -> Play/Pause
    ,          -> Anterior
    /          -> Proxima
    ;          -> Volume +10
    .          -> Volume -10

  Requer: M5Cardputer, M5GFX, M5Unified
  (inclusos no pacote ESP32, nao precisa instalar extra)
*/

#include <M5Cardputer.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <Preferences.h>

// ---------- Protótipos de funções e tipos ----------
// Declarados explicitamente para evitar problemas de geracao automatica
// de protótipos da Arduino IDE (especialmente com raw string literals
// como o R"HTML(...)" usado mais abaixo, que confunde o parser).

enum CampoTextoDestino {
  CAMPO_WIFI_SSID,
  CAMPO_WIFI_SENHA,
  CAMPO_SERVIDOR_IP,
  CAMPO_SERVIDOR_PORTA,
};

void desenharTela();
void mostrarMensagem(String msg);
void atualizarNomeExibidoAtual();
String extrairNomeArquivo(const String& path, const String& tipo);
String extrairCampoJson(const String& json, const String& chave);
String aplicarScrollHorizontal(const String& texto, int maxCols, int* posicaoAtual, unsigned long* ultimoPasso);
bool enviarPost(String caminho, String corpoJson = "");
void buscarVolumeAtual();
void buscarStatusMidia();
void ajustarVolume(int delta);
void carregarListaMidias();
void navegarMenu(int* selecionado, int* rolagem, int total, int delta);
void abrirCampoTexto(CampoTextoDestino destino, const String& titulo, const String& valorInicial, bool senha, int maxLen);
void confirmarCampoTexto();
void cancelarCampoTexto();
void selecionarMenuPrincipal();
void selecionarMenuConfig();
void tocarMidiaSelecionada();
void iniciarPortalConfigWifi();
void encerrarPortalConfigWifi();
bool conectarWifiSalvo();
void carregarConfiguracaoServidor();
void processarTeclaCampoTexto(Keyboard_Class::KeysState& estado);

// ---------- Configuracao (sobrescrita pela NVS se salvo) ----------

String servidorIp = "192.168.31.197";
int servidorPorta = 5000;

const char* AP_CONFIG_SSID = "Jukebox-Config";
const char* AP_CONFIG_SENHA = "";

const unsigned long TIMEOUT_CONEXAO_MS = 10000;

// ---------- Estados da maquina de estados ----------

enum Estado {
  ESTADO_NORMAL,
  ESTADO_MENU_PRINCIPAL,
  ESTADO_MENU_CONFIG,
  ESTADO_LISTA_MIDIAS,
  ESTADO_CAMPO_TEXTO,
  ESTADO_CONFIG_WIFI_AP,
};

Estado estadoAtual = ESTADO_NORMAL;

// ---------- Estado geral ----------

String mensagemStatus = "";
unsigned long mensagemStatusAteMs = 0;

bool midiaTocando = false;
bool midiaPausada = false;
String midiaCodigoAtual = "";
String midiaTipoAtual = "";
String midiaPathAtual = "";
bool conectadoAoServidor = false;

Preferences preferencias;
WebServer servidorConfig(80);

// ---------- Scroll horizontal (generico) ----------

const int INTERVALO_SCROLL_MS = 300;
const int CARACTERES_VISIVEIS_NOME = 24;

String aplicarScrollHorizontal(const String& texto, int maxCols, int* posicaoAtual, unsigned long* ultimoPasso) {
  if (texto.length() == 0) return "";
  if ((int)texto.length() <= maxCols) return texto;

  if (millis() - *ultimoPasso > INTERVALO_SCROLL_MS) {
    (*posicaoAtual)++;
    if (*posicaoAtual >= (int)(texto.length() + 3)) *posicaoAtual = 0;
    *ultimoPasso = millis();
  }

  String tc = texto + "   " + texto;
  int inicio = *posicaoAtual;
  int fim = min(inicio + maxCols, (int)tc.length());
  return tc.substring(inicio, fim);
}

// Scroll do nome da midia tocando atualmente (tela normal)
String nomeArquivoExibido = "";
int scrollNomeAtualPos = 0;
unsigned long scrollNomeAtualUltimoPasso = 0;

// ---------- Menu ----------

const char* itensMenuPrincipal[] = {"Midias", "Configuracoes", "Voltar"};
const int TOTAL_MENU_PRINCIPAL = 3;

const char* itensMenuConfig[] = {"Wi-Fi (teclado)", "Wi-Fi (portal web)", "IP do servidor", "Porta", "Voltar"};
const int TOTAL_MENU_CONFIG = 5;

int menuIndiceSelecionado = 0;
const int LINHAS_MENU_VISIVEIS = 5;
int menuRolagem = 0;

// ---------- Campo de texto ----------

CampoTextoDestino campoAtualDestino;
String campoTitulo = "";
String campoValor = "";
bool campoEhSenha = false;
int campoMaxLen = 64;
int campoCursorPos = 0;

bool aguardandoSenhaAposSSID = false;
String ssidTemporario = "";

// ---------- Lista de midias (com path/nome) ----------

#define MAX_ITENS_LISTA 40
#define MAX_TAMANHO_CODIGO 24
#define LINHAS_VISIVEIS_LISTA 3  // 2 linhas por item = menos itens visiveis

String listaCodigos[MAX_ITENS_LISTA];
String listaNomes[MAX_ITENS_LISTA];
int totalItensLista = 0;
int listaIndiceSelecionado = 0;
int listaRolagem = 0;
bool listaJaCarregada = false;

// Scroll horizontal do item selecionado na lista
int scrollListaPos = 0;
unsigned long scrollListaUltimoPasso = 0;
String scrollListaUltimoTexto = "";

// ---------- Utilitarios ----------

String extrairNomeArquivo(const String& path, const String& tipo) {
  if (path.length() == 0) return "";
  if (tipo == "youtube") return path;
  String s = path;
  while (s.endsWith("/")) s = s.substring(0, s.length() - 1);
  int ub = s.lastIndexOf('/');
  return (ub == -1) ? s : s.substring(ub + 1);
}

void atualizarNomeExibidoAtual() {
  String novoNome = extrairNomeArquivo(midiaPathAtual, midiaTipoAtual);
  if (novoNome != nomeArquivoExibido) {
    nomeArquivoExibido = novoNome;
    scrollNomeAtualPos = 0;
    scrollNomeAtualUltimoPasso = millis();
  }
}

String extrairCampoJson(const String& json, const String& chave) {
  String busca = "\"" + chave + "\":";
  int idx = json.indexOf(busca);
  if (idx == -1) return "";
  int iv = idx + busca.length();
  while (iv < (int)json.length() && json[iv] == ' ') iv++;
  if (iv >= (int)json.length()) return "";
  if (json[iv] == '"') {
    int fim = json.indexOf('"', iv + 1);
    return (fim == -1) ? "" : json.substring(iv + 1, fim);
  } else if (json.substring(iv, iv + 4) == "null") {
    return "";
  } else {
    int fim = iv;
    while (fim < (int)json.length() && json[fim] != ',' && json[fim] != '}') fim++;
    return json.substring(iv, fim);
  }
}

// ---------- Tela ----------

void desenharTelaMenu(const char** itens, int total, int selecionado, int rolagem, const char* titulo) {
  M5Cardputer.Display.fillScreen(BLACK);
  M5Cardputer.Display.setTextSize(1);
  M5Cardputer.Display.setCursor(4, 4);
  M5Cardputer.Display.setTextColor(WHITE);
  M5Cardputer.Display.println(titulo);
  M5Cardputer.Display.drawFastHLine(0, 16, M5Cardputer.Display.width(), DARKGREY);

  int y = 22;
  int visiveis = min(LINHAS_MENU_VISIVEIS, total);
  for (int i = rolagem; i < rolagem + visiveis && i < total; i++) {
    bool sel = (i == selecionado);
    if (sel) {
      M5Cardputer.Display.fillRect(0, y - 2, M5Cardputer.Display.width(), 13, NAVY);
      M5Cardputer.Display.setTextColor(YELLOW);
      M5Cardputer.Display.setCursor(4, y);
      M5Cardputer.Display.print("> ");
    } else {
      M5Cardputer.Display.setTextColor(WHITE);
      M5Cardputer.Display.setCursor(4, y);
      M5Cardputer.Display.print("  ");
    }
    M5Cardputer.Display.println(itens[i]);
    y += 14;
  }

  M5Cardputer.Display.setCursor(4, 112);
  M5Cardputer.Display.setTextColor(DARKGREY);
  M5Cardputer.Display.println(String(selecionado + 1) + "/" + String(total) + "  ` volta");
}

void desenharTelaCampoTexto() {
  M5Cardputer.Display.fillScreen(BLACK);
  M5Cardputer.Display.setTextSize(1);
  M5Cardputer.Display.setCursor(4, 4);
  M5Cardputer.Display.setTextColor(WHITE);
  M5Cardputer.Display.println(campoTitulo);
  M5Cardputer.Display.drawFastHLine(0, 16, M5Cardputer.Display.width(), DARKGREY);

  String exibido = "";
  if (campoEhSenha) {
    for (unsigned int i = 0; i < campoValor.length(); i++) exibido += "*";
  } else {
    exibido = campoValor;
  }
  String comCursor = exibido.substring(0, campoCursorPos) + "_" + exibido.substring(campoCursorPos);

  int maxCols = 26;
  int janelaInicio = 0;
  if (campoCursorPos >= maxCols) {
    janelaInicio = campoCursorPos - maxCols + 1;
  }
  String visivel = comCursor.substring(janelaInicio, min(janelaInicio + maxCols + 1, (int)comCursor.length()));

  M5Cardputer.Display.setCursor(4, 30);
  M5Cardputer.Display.setTextColor(GREEN);
  M5Cardputer.Display.println(visivel);

  M5Cardputer.Display.setCursor(4, 60);
  M5Cardputer.Display.setTextColor(DARKGREY);
  M5Cardputer.Display.println("Enter: confirma");
  M5Cardputer.Display.setCursor(4, 72);
  M5Cardputer.Display.println("` : cancela");
  M5Cardputer.Display.setCursor(4, 84);
  M5Cardputer.Display.println("Fn+,/. : mover cursor");
}

void desenharTelaNormal() {
  M5Cardputer.Display.setCursor(4, 18);
  if (WiFi.status() == WL_CONNECTED) {
    M5Cardputer.Display.setTextColor(GREEN);
    M5Cardputer.Display.print("Wi-Fi OK  ");
    M5Cardputer.Display.setTextColor(conectadoAoServidor ? GREEN : RED);
    M5Cardputer.Display.println(conectadoAoServidor ? "Servidor OK" : "Sem servidor");
  } else {
    M5Cardputer.Display.setTextColor(RED);
    M5Cardputer.Display.println("Sem Wi-Fi");
  }

  M5Cardputer.Display.drawFastHLine(0, 30, M5Cardputer.Display.width(), DARKGREY);

  String textoEstado;
  uint16_t corEstado;
  if (!conectadoAoServidor) {
    textoEstado = "---";
    corEstado = DARKGREY;
  } else if (midiaTocando && midiaPausada) {
    textoEstado = "PAUSADO";
    corEstado = ORANGE;
  } else if (midiaTocando) {
    textoEstado = "TOCANDO";
    corEstado = GREEN;
  } else {
    textoEstado = "PARADO";
    corEstado = DARKGREY;
  }

  M5Cardputer.Display.setCursor(4, 36);
  M5Cardputer.Display.setTextColor(corEstado);
  M5Cardputer.Display.println(textoEstado);

  M5Cardputer.Display.setCursor(4, 48);
  M5Cardputer.Display.setTextColor(WHITE);
  M5Cardputer.Display.println(aplicarScrollHorizontal(
    nomeArquivoExibido.length() > 0 ? nomeArquivoExibido : "(nada tocando)",
    CARACTERES_VISIVEIS_NOME, &scrollNomeAtualPos, &scrollNomeAtualUltimoPasso));

  M5Cardputer.Display.drawFastHLine(0, 60, M5Cardputer.Display.width(), DARKGREY);

  M5Cardputer.Display.setTextColor(WHITE);
  M5Cardputer.Display.setCursor(4, 66);
  M5Cardputer.Display.println("Enter: play/pause");
  M5Cardputer.Display.setCursor(4, 78);
  M5Cardputer.Display.println(",/. : ant/prox");
  M5Cardputer.Display.setCursor(4, 90);
  M5Cardputer.Display.println("; . : vol+/-  Tab: menu");

  if (mensagemStatus.length() > 0 && millis() < mensagemStatusAteMs) {
    M5Cardputer.Display.fillRect(0, 104, M5Cardputer.Display.width(), 20, NAVY);
    M5Cardputer.Display.setCursor(4, 108);
    M5Cardputer.Display.setTextColor(YELLOW);
    M5Cardputer.Display.println(mensagemStatus);
  }
}

void desenharTelaListaMidias() {
  M5Cardputer.Display.setCursor(4, 18);
  M5Cardputer.Display.setTextColor(WHITE);
  M5Cardputer.Display.println("Selecione (;/. Enter)");
  M5Cardputer.Display.drawFastHLine(0, 28, M5Cardputer.Display.width(), DARKGREY);

  if (totalItensLista == 0) {
    M5Cardputer.Display.setCursor(4, 40);
    M5Cardputer.Display.setTextColor(DARKGREY);
    M5Cardputer.Display.println("Lista vazia");
    return;
  }

  // Reseta o scroll horizontal quando a selecao muda de item
  String textoAtualSelecionado = listaNomes[listaIndiceSelecionado];
  if (textoAtualSelecionado != scrollListaUltimoTexto) {
    scrollListaPos = 0;
    scrollListaUltimoPasso = millis();
    scrollListaUltimoTexto = textoAtualSelecionado;
  }

  int y = 32;
  const int ALTURA_ITEM = 26;
  for (int i = listaRolagem; i < min(listaRolagem + LINHAS_VISIVEIS_LISTA, totalItensLista); i++) {
    bool sel = (i == listaIndiceSelecionado);

    if (sel) {
      M5Cardputer.Display.fillRect(0, y - 2, M5Cardputer.Display.width(), ALTURA_ITEM - 2, NAVY);
    }

    // Linha 1: codigo
    M5Cardputer.Display.setTextColor(sel ? YELLOW : WHITE);
    M5Cardputer.Display.setCursor(4, y);
    M5Cardputer.Display.print(sel ? "> " : "  ");
    M5Cardputer.Display.println(listaCodigos[i]);

    // Linha 2: nome do arquivo (com scroll se for o item selecionado)
    M5Cardputer.Display.setTextColor(sel ? GREEN : DARKGREY);
    M5Cardputer.Display.setCursor(14, y + 12);
    String nomeExibido = listaNomes[i].length() > 0 ? listaNomes[i] : "(sem nome)";

    if (sel) {
      M5Cardputer.Display.println(aplicarScrollHorizontal(nomeExibido, 24, &scrollListaPos, &scrollListaUltimoPasso));
    } else {
      if (nomeExibido.length() > 24) nomeExibido = nomeExibido.substring(0, 21) + "...";
      M5Cardputer.Display.println(nomeExibido);
    }

    y += ALTURA_ITEM;
  }

  M5Cardputer.Display.setCursor(4, 112);
  M5Cardputer.Display.setTextColor(DARKGREY);
  M5Cardputer.Display.println(String(listaIndiceSelecionado + 1) + "/" + String(totalItensLista) + "  ` volta");
}

void desenharTelaConfigAP() {
  M5Cardputer.Display.setTextColor(WHITE);
  M5Cardputer.Display.setCursor(4, 20);
  M5Cardputer.Display.println("Configuracao de Wi-Fi");
  M5Cardputer.Display.drawFastHLine(0, 32, M5Cardputer.Display.width(), DARKGREY);
  M5Cardputer.Display.setCursor(4, 40);
  M5Cardputer.Display.setTextColor(YELLOW);
  M5Cardputer.Display.println("1. Conecte no Wi-Fi:");
  M5Cardputer.Display.setCursor(4, 52);
  M5Cardputer.Display.setTextColor(GREEN);
  M5Cardputer.Display.println(AP_CONFIG_SSID);
  M5Cardputer.Display.setCursor(4, 68);
  M5Cardputer.Display.setTextColor(YELLOW);
  M5Cardputer.Display.println("2. Acesse no navegador:");
  M5Cardputer.Display.setCursor(4, 80);
  M5Cardputer.Display.setTextColor(GREEN);
  M5Cardputer.Display.println("192.168.4.1");
  M5Cardputer.Display.setCursor(4, 100);
  M5Cardputer.Display.setTextColor(DARKGREY);
  M5Cardputer.Display.println("Aguardando...  ` cancela");
}

void desenharTela() {
  M5Cardputer.Display.fillScreen(BLACK);
  M5Cardputer.Display.setTextSize(1);
  M5Cardputer.Display.setCursor(4, 4);
  M5Cardputer.Display.setTextColor(WHITE);

  switch (estadoAtual) {
    case ESTADO_NORMAL:
      M5Cardputer.Display.println("Jukebox - Controle");
      desenharTelaNormal();
      break;
    case ESTADO_MENU_PRINCIPAL:
      desenharTelaMenu(itensMenuPrincipal, TOTAL_MENU_PRINCIPAL, menuIndiceSelecionado, menuRolagem, "Menu");
      break;
    case ESTADO_MENU_CONFIG:
      desenharTelaMenu(itensMenuConfig, TOTAL_MENU_CONFIG, menuIndiceSelecionado, menuRolagem, "Configuracoes");
      break;
    case ESTADO_LISTA_MIDIAS:
      M5Cardputer.Display.println("Jukebox - Midias");
      desenharTelaListaMidias();
      break;
    case ESTADO_CAMPO_TEXTO:
      desenharTelaCampoTexto();
      break;
    case ESTADO_CONFIG_WIFI_AP:
      M5Cardputer.Display.println("Jukebox - Setup Wi-Fi");
      desenharTelaConfigAP();
      break;
  }
}

void mostrarMensagem(String msg) {
  mensagemStatus = msg;
  mensagemStatusAteMs = millis() + 1500;
  if (estadoAtual == ESTADO_NORMAL) desenharTela();
}

// ---------- Comunicacao com o servidor ----------

bool enviarPost(String caminho, String corpoJson) {
  if (WiFi.status() != WL_CONNECTED) { mostrarMensagem("Sem Wi-Fi!"); return false; }
  HTTPClient http;
  String url = "http://" + servidorIp + ":" + String(servidorPorta) + caminho;
  http.begin(url);
  http.addHeader("Content-Type", "application/json");
  http.setTimeout(3000);
  int cod = (corpoJson.length() > 0) ? http.POST(corpoJson) : http.POST("");
  bool ok = (cod >= 200 && cod < 300);
  http.end();
  return ok;
}

int volumeAtualCache = 100;

void buscarVolumeAtual() {
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  http.begin("http://" + servidorIp + ":" + String(servidorPorta) + "/controle/volume");
  http.setTimeout(3000);
  if (http.GET() == 200) {
    String v = extrairCampoJson(http.getString(), "volume");
    if (v.length() > 0) volumeAtualCache = v.toInt();
  }
  http.end();
}

void buscarStatusMidia() {
  if (WiFi.status() != WL_CONNECTED) { conectadoAoServidor = false; return; }
  HTTPClient http;
  http.begin("http://" + servidorIp + ":" + String(servidorPorta) + "/status");
  http.setTimeout(3000);
  int cod = http.GET();
  if (cod == 200) {
    String r = http.getString();
    conectadoAoServidor = true;
    midiaTocando = extrairCampoJson(r, "tocando") == "true";
    midiaPausada = extrairCampoJson(r, "pausado") == "true";
    midiaCodigoAtual = extrairCampoJson(r, "codigo_atual");
    midiaTipoAtual = extrairCampoJson(r, "tipo_atual");
    midiaPathAtual = extrairCampoJson(r, "path_atual");
    atualizarNomeExibidoAtual();
  } else {
    conectadoAoServidor = false;
  }
  http.end();
}

void ajustarVolume(int delta) {
  buscarVolumeAtual();
  int novo = constrain(volumeAtualCache + delta, 0, 100);
  if (enviarPost("/controle/volume", "{\"volume\":" + String(novo) + "}")) {
    volumeAtualCache = novo;
    mostrarMensagem("Volume: " + String(novo) + "%");
  } else {
    mostrarMensagem("Erro ao ajustar volume");
  }
}

void carregarListaMidias() {
  totalItensLista = 0;
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  http.begin("http://" + servidorIp + ":" + String(servidorPorta) + "/admin/lookup");
  http.setTimeout(4000);
  if (http.GET() != 200) { http.end(); return; }
  String json = http.getString();
  http.end();

  int pos = 1;
  while (pos < (int)json.length() && totalItensLista < MAX_ITENS_LISTA) {
    int ai = json.indexOf('"', pos);
    if (ai == -1) break;
    int af = json.indexOf('"', ai + 1);
    if (af == -1) break;
    String chave = json.substring(ai + 1, af);
    int ao = json.indexOf('{', af);
    if (ao == -1) break;
    int fo = json.indexOf('}', ao);
    if (fo == -1) break;

    String objeto = json.substring(ao, fo + 1);
    String tipo = extrairCampoJson(objeto, "tipo");

    if (tipo != "comando" && chave.length() <= MAX_TAMANHO_CODIGO) {
      String path = extrairCampoJson(objeto, "path");
      listaCodigos[totalItensLista] = chave;
      listaNomes[totalItensLista] = extrairNomeArquivo(path, tipo);
      totalItensLista++;
    }

    pos = fo + 1;
  }
  listaJaCarregada = true;
  listaIndiceSelecionado = 0;
  listaRolagem = 0;
  scrollListaPos = 0;
  scrollListaUltimoTexto = "";
}

// ---------- Navegacao de menus ----------

void navegarMenu(int* selecionado, int* rolagem, int total, int delta) {
  *selecionado += delta;
  if (*selecionado < 0) *selecionado = total - 1;
  if (*selecionado >= total) *selecionado = 0;
  if (*selecionado < *rolagem) *rolagem = *selecionado;
  if (*selecionado >= *rolagem + LINHAS_MENU_VISIVEIS) *rolagem = *selecionado - LINHAS_MENU_VISIVEIS + 1;
  desenharTela();
}

void abrirCampoTexto(CampoTextoDestino destino, const String& titulo, const String& valorInicial, bool senha, int maxLen) {
  campoAtualDestino = destino;
  campoTitulo = titulo;
  campoValor = valorInicial;
  campoEhSenha = senha;
  campoMaxLen = maxLen;
  campoCursorPos = valorInicial.length();
  estadoAtual = ESTADO_CAMPO_TEXTO;
  desenharTela();
}

void confirmarCampoTexto() {
  switch (campoAtualDestino) {
    case CAMPO_WIFI_SSID:
      ssidTemporario = campoValor;
      aguardandoSenhaAposSSID = true;
      abrirCampoTexto(CAMPO_WIFI_SENHA, "Senha Wi-Fi:", "", true, 64);
      break;

    case CAMPO_WIFI_SENHA: {
      preferencias.begin("wifi", false);
      preferencias.putString("ssid", ssidTemporario);
      preferencias.putString("senha", campoValor);
      preferencias.end();
      aguardandoSenhaAposSSID = false;

      M5Cardputer.Display.fillScreen(BLACK);
      M5Cardputer.Display.setCursor(4, 40);
      M5Cardputer.Display.setTextColor(GREEN);
      M5Cardputer.Display.println("Wi-Fi salvo!");
      M5Cardputer.Display.setCursor(4, 56);
      M5Cardputer.Display.setTextColor(WHITE);
      M5Cardputer.Display.println("Reiniciando...");
      delay(1500);
      ESP.restart();
      break;
    }

    case CAMPO_SERVIDOR_IP:
      servidorIp = campoValor;
      preferencias.begin("servidor", false);
      preferencias.putString("ip", servidorIp);
      preferencias.end();
      mostrarMensagem("IP salvo: " + servidorIp);
      estadoAtual = ESTADO_MENU_CONFIG;
      menuIndiceSelecionado = 2;
      desenharTela();
      break;

    case CAMPO_SERVIDOR_PORTA:
      servidorPorta = campoValor.toInt();
      preferencias.begin("servidor", false);
      preferencias.putInt("porta", servidorPorta);
      preferencias.end();
      mostrarMensagem("Porta salva: " + String(servidorPorta));
      estadoAtual = ESTADO_MENU_CONFIG;
      menuIndiceSelecionado = 3;
      desenharTela();
      break;
  }
}

void cancelarCampoTexto() {
  aguardandoSenhaAposSSID = false;
  estadoAtual = ESTADO_MENU_CONFIG;
  menuIndiceSelecionado = 0;
  menuRolagem = 0;
  desenharTela();
}

void selecionarMenuPrincipal() {
  switch (menuIndiceSelecionado) {
    case 0:
      if (!listaJaCarregada) { mostrarMensagem("Carregando..."); carregarListaMidias(); }
      if (totalItensLista == 0) { mostrarMensagem("Nenhuma midia cadastrada"); return; }
      estadoAtual = ESTADO_LISTA_MIDIAS;
      desenharTela();
      break;
    case 1:
      estadoAtual = ESTADO_MENU_CONFIG;
      menuIndiceSelecionado = 0;
      menuRolagem = 0;
      desenharTela();
      break;
    case 2:
      estadoAtual = ESTADO_NORMAL;
      desenharTela();
      break;
  }
}

void selecionarMenuConfig() {
  switch (menuIndiceSelecionado) {
    case 0:
      abrirCampoTexto(CAMPO_WIFI_SSID, "SSID (nome da rede):", "", false, 32);
      break;
    case 1:
      iniciarPortalConfigWifi();
      break;
    case 2:
      abrirCampoTexto(CAMPO_SERVIDOR_IP, "IP do servidor:", servidorIp, false, 15);
      break;
    case 3:
      abrirCampoTexto(CAMPO_SERVIDOR_PORTA, "Porta do servidor:", String(servidorPorta), false, 5);
      break;
    case 4:
      estadoAtual = ESTADO_MENU_PRINCIPAL;
      menuIndiceSelecionado = 1;
      menuRolagem = 0;
      desenharTela();
      break;
  }
}

void tocarMidiaSelecionada() {
  if (totalItensLista == 0) return;
  String codigo = listaCodigos[listaIndiceSelecionado];
  if (enviarPost("/presenca", "{\"codigo\":\"" + codigo + "\"}")) {
    mostrarMensagem("Tocando: " + codigo);
  } else {
    mostrarMensagem("Erro ao tocar");
  }
  estadoAtual = ESTADO_NORMAL;
  buscarStatusMidia();
  desenharTela();
}

// ---------- Portal Web de configuracao de Wi-Fi ----------

const char* PAGINA_CONFIG_HTML = R"HTML(
<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Configurar Wi-Fi - Jukebox</title>
<style>
  body { font-family: sans-serif; background: #1b1d23; color: #e8e9ed; padding: 24px; }
  h1 { font-size: 1.3rem; }
  label { display: block; margin-top: 16px; font-size: 0.85rem; color: #9499a8; }
  input { width: 100%; padding: 10px; margin-top: 6px; border-radius: 6px; border: 1px solid #383c47; background: #262932; color: #e8e9ed; font-size: 1rem; box-sizing: border-box; }
  button { margin-top: 20px; width: 100%; padding: 12px; background: #5b8cff; color: white; border: none; border-radius: 8px; font-size: 1rem; font-weight: 600; }
</style>
</head>
<body>
  <h1>Configurar Wi-Fi do Jukebox</h1>
  <form action="/salvar" method="POST">
    <label>Nome da rede (SSID)</label>
    <input type="text" name="ssid" required>
    <label>Senha</label>
    <input type="password" name="senha">
    <button type="submit">Salvar e conectar</button>
  </form>
</body>
</html>
)HTML";

void tratarPaginaConfig() {
  servidorConfig.send(200, "text/html", PAGINA_CONFIG_HTML);
}

void tratarSalvarConfig() {
  String novoSsid = servidorConfig.arg("ssid");
  String novaSenha = servidorConfig.arg("senha");
  preferencias.begin("wifi", false);
  preferencias.putString("ssid", novoSsid);
  preferencias.putString("senha", novaSenha);
  preferencias.end();
  servidorConfig.send(200, "text/html",
    "<html><body style='font-family:sans-serif;background:#1b1d23;color:#e8e9ed;padding:24px;'>"
    "<h2>Salvo! Reiniciando...</h2></body></html>");
  delay(1500);
  ESP.restart();
}

void iniciarPortalConfigWifi() {
  estadoAtual = ESTADO_CONFIG_WIFI_AP;
  desenharTela();
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP(AP_CONFIG_SSID, AP_CONFIG_SENHA);
  servidorConfig.on("/", tratarPaginaConfig);
  servidorConfig.on("/salvar", HTTP_POST, tratarSalvarConfig);
  servidorConfig.begin();
}

void encerrarPortalConfigWifi() {
  servidorConfig.stop();
  WiFi.softAPdisconnect(true);
  estadoAtual = ESTADO_MENU_CONFIG;
  menuIndiceSelecionado = 1;
  menuRolagem = 0;
  desenharTela();
}

// ---------- Wi-Fi ----------

bool conectarWifiSalvo() {
  preferencias.begin("wifi", true);
  String ssid = preferencias.getString("ssid", "");
  String senha = preferencias.getString("senha", "");
  preferencias.end();
  if (ssid.length() == 0) return false;
  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid.c_str(), senha.c_str());
  unsigned long t = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t < TIMEOUT_CONEXAO_MS) delay(250);
  return WiFi.status() == WL_CONNECTED;
}

void carregarConfiguracaoServidor() {
  preferencias.begin("servidor", true);
  String ip = preferencias.getString("ip", "");
  int porta = preferencias.getInt("porta", 0);
  preferencias.end();
  if (ip.length() > 0) servidorIp = ip;
  if (porta > 0) servidorPorta = porta;
}

// ---------- Tratamento de teclado no campo de texto ----------

void processarTeclaCampoTexto(Keyboard_Class::KeysState& estado) {
  bool backtickPressionado = false;
  for (auto c : estado.word) {
    if (c == '`') backtickPressionado = true;
  }

  if (backtickPressionado) {
    cancelarCampoTexto();
    return;
  }

  if (estado.enter) {
    confirmarCampoTexto();
    return;
  }

  if (estado.del) {
    if (campoCursorPos > 0) {
      campoValor = campoValor.substring(0, campoCursorPos - 1) + campoValor.substring(campoCursorPos);
      campoCursorPos--;
    }
    desenharTela();
    return;
  }

  if (estado.fn) {
    for (auto c : estado.word) {
      if (c == ',') {
        if (campoCursorPos > 0) campoCursorPos--;
      } else if (c == '.') {
        if (campoCursorPos < (int)campoValor.length()) campoCursorPos++;
      }
    }
    desenharTela();
    return;
  }

  for (auto c : estado.word) {
    if (c >= 32 && c < 127 && (int)campoValor.length() < campoMaxLen) {
      campoValor = campoValor.substring(0, campoCursorPos) + c + campoValor.substring(campoCursorPos);
      campoCursorPos++;
    }
  }
  desenharTela();
}

// ---------- Setup / Loop ----------

void setup() {
  auto cfg = M5.config();
  M5Cardputer.begin(cfg, true);
  M5Cardputer.Display.setRotation(1);
  M5Cardputer.Display.setTextSize(1);
  M5Cardputer.Display.fillScreen(BLACK);
  M5Cardputer.Display.setCursor(4, 4);
  M5Cardputer.Display.setTextColor(WHITE);
  M5Cardputer.Display.println("Jukebox iniciando...");

  carregarConfiguracaoServidor();

  M5Cardputer.Display.setCursor(4, 20);
  M5Cardputer.Display.println("Conectando Wi-Fi...");

  bool conectou = conectarWifiSalvo();

  if (!conectou) {
    iniciarPortalConfigWifi();
    return;
  }

  buscarStatusMidia();
  estadoAtual = ESTADO_NORMAL;
  desenharTela();
}

void loop() {
  if (estadoAtual == ESTADO_CONFIG_WIFI_AP) {
    servidorConfig.handleClient();
    M5Cardputer.update();
    if (M5Cardputer.Keyboard.isChange() && M5Cardputer.Keyboard.isPressed()) {
      Keyboard_Class::KeysState estado = M5Cardputer.Keyboard.keysState();
      for (auto c : estado.word) {
        if (c == '`') encerrarPortalConfigWifi();
      }
    }
    return;
  }

  M5Cardputer.update();

  if (M5Cardputer.Keyboard.isChange() && M5Cardputer.Keyboard.isPressed()) {
    Keyboard_Class::KeysState estado = M5Cardputer.Keyboard.keysState();

    bool backtickPressionado = false;
    bool tabPressionado = estado.tab;
    for (auto c : estado.word) {
      if (c == '`') backtickPressionado = true;
    }

    switch (estadoAtual) {

      case ESTADO_NORMAL:
        if (tabPressionado) {
          estadoAtual = ESTADO_MENU_PRINCIPAL;
          menuIndiceSelecionado = 0;
          menuRolagem = 0;
          desenharTela();
        } else if (estado.enter) {
          if (enviarPost("/controle/play-pause")) mostrarMensagem("Play/Pause");
          else mostrarMensagem("Erro no comando");
          buscarStatusMidia();
        } else {
          for (auto c : estado.word) {
            if (c == ',') { if (enviarPost("/controle/anterior")) mostrarMensagem("Anterior"); buscarStatusMidia(); }
            else if (c == '/') { if (enviarPost("/controle/proxima")) mostrarMensagem("Proxima"); buscarStatusMidia(); }
            else if (c == ';') ajustarVolume(10);
            else if (c == '.') ajustarVolume(-10);
          }
        }
        break;

      case ESTADO_MENU_PRINCIPAL:
        if (backtickPressionado) {
          estadoAtual = ESTADO_NORMAL;
          desenharTela();
        } else if (estado.enter) {
          selecionarMenuPrincipal();
        } else {
          for (auto c : estado.word) {
            if (c == ';') navegarMenu(&menuIndiceSelecionado, &menuRolagem, TOTAL_MENU_PRINCIPAL, -1);
            else if (c == '.') navegarMenu(&menuIndiceSelecionado, &menuRolagem, TOTAL_MENU_PRINCIPAL, 1);
          }
        }
        break;

      case ESTADO_MENU_CONFIG:
        if (backtickPressionado) {
          estadoAtual = ESTADO_MENU_PRINCIPAL;
          menuIndiceSelecionado = 1;
          menuRolagem = 0;
          desenharTela();
        } else if (estado.enter) {
          selecionarMenuConfig();
        } else {
          for (auto c : estado.word) {
            if (c == ';') navegarMenu(&menuIndiceSelecionado, &menuRolagem, TOTAL_MENU_CONFIG, -1);
            else if (c == '.') navegarMenu(&menuIndiceSelecionado, &menuRolagem, TOTAL_MENU_CONFIG, 1);
          }
        }
        break;

      case ESTADO_LISTA_MIDIAS:
        if (backtickPressionado || tabPressionado) {
          estadoAtual = ESTADO_MENU_PRINCIPAL;
          menuIndiceSelecionado = 0;
          menuRolagem = 0;
          desenharTela();
        } else if (estado.enter) {
          tocarMidiaSelecionada();
        } else {
          for (auto c : estado.word) {
            if (c == ';') {
              listaIndiceSelecionado--;
              if (listaIndiceSelecionado < 0) listaIndiceSelecionado = totalItensLista - 1;
              if (listaIndiceSelecionado < listaRolagem) listaRolagem = listaIndiceSelecionado;
              if (listaIndiceSelecionado >= listaRolagem + LINHAS_VISIVEIS_LISTA) listaRolagem = listaIndiceSelecionado - LINHAS_VISIVEIS_LISTA + 1;
              desenharTela();
            } else if (c == '.') {
              listaIndiceSelecionado++;
              if (listaIndiceSelecionado >= totalItensLista) listaIndiceSelecionado = 0;
              if (listaIndiceSelecionado < listaRolagem) listaRolagem = listaIndiceSelecionado;
              if (listaIndiceSelecionado >= listaRolagem + LINHAS_VISIVEIS_LISTA) listaRolagem = listaIndiceSelecionado - LINHAS_VISIVEIS_LISTA + 1;
              desenharTela();
            }
          }
        }
        break;

      case ESTADO_CAMPO_TEXTO:
        processarTeclaCampoTexto(estado);
        break;

      default:
        break;
    }
  }

  // Redesenho periodico no modo normal e na lista de midias (scroll horizontal)
  static unsigned long ultimoRedesenho = 0;
  bool precisaRedesenhoPeriodico = (estadoAtual == ESTADO_NORMAL) || (estadoAtual == ESTADO_LISTA_MIDIAS);
  if (precisaRedesenhoPeriodico && millis() - ultimoRedesenho > 300) {
    desenharTela();
    ultimoRedesenho = millis();
  }

  // Polling de status da midia a cada 3s, so no modo normal
  static unsigned long ultimoStatus = 0;
  if (estadoAtual == ESTADO_NORMAL && millis() - ultimoStatus > 3000) {
    buscarStatusMidia();
    ultimoStatus = millis();
  }
}