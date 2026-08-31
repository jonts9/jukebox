#!/usr/bin/env python3
"""
Servidor do Jukebox (roda no Raspberry Pi B+).

Modelo de "midia fisica": o cliente (camera) informa continuamente
qual QR esta visivel (ou nenhum). O servidor decide:

  - QR novo aparece (diferente do que esta tocando) -> troca na hora,
    sem nenhuma espera (como trocar um disco).
  - QR atual continua visivel -> nao faz nada (ja esta tocando).
  - Nenhum QR visivel -> o cliente e responsavel por aguardar
    PAUSA_APOS_SEGUNDOS antes de chamar /pausar (essa espera vive no
    cliente, nao aqui, ja que e ele quem ve a camera continuamente).
  - QR que ja estava tocando (mas pausado) reaparece -> retoma do
    ponto em que parou, nao reinicia do zero.

Tipos de QR suportados no lookup.json:
  - "arquivo":  um unico arquivo de midia (local/rede)
  - "pasta":    toca todos os arquivos de audio de uma pasta, em ordem
  - "m3u":      playlist explicita em arquivo .m3u
  - "youtube":  URL do YouTube (via yt-dlp)
  - "comando":  comando de controle (proxima / anterior -- playpause
                ficou obsoleto com o modelo de presenca, mas proxima/
                anterior continuam uteis dentro de uma playlist)

Endpoints:
  POST /presenca   body: {"codigo": "..." | null}
                    -- "codigo": null ou ausente significa "nenhum QR visivel"
  POST /parar       para e descarrega a midia atual por completo
  GET  /status
  POST /recarregar-lookup
"""

import json
import os
import socket
import subprocess
import threading
import time

from flask import Flask, request, jsonify

# ---------- Configuracao ----------

LOOKUP_PATH = "/home/pi/jukebox/lookup.json"
SOCKET_PATH = "/tmp/mpv-jukebox.sock"
PORTA = 5000

TIPOS_COM_PLAYLIST = {"pasta", "m3u"}

# Sons de feedback (gerados previamente, ver gerar_beeps.py)
PASTA_SONS = "/home/pi/jukebox/sons"
SOM_OK = os.path.join(PASTA_SONS, "beep_ok.wav")
SOM_ERRO = os.path.join(PASTA_SONS, "beep_erro.wav")

# Volume da musica e abaixado para este valor (0-100) enquanto o beep toca
VOLUME_DUCKING = 25
VOLUME_NORMAL = 100
DURACAO_DUCKING_SEGUNDOS = 0.5  # tempo total que o volume fica abaixado

# Pasta raiz onde o navegador de arquivos da interface de administracao
# pode navegar (geralmente o mount do Umbrel/NAS)
RAIZ_MIDIA = "/mnt/umbrel"

# Extensoes tratadas como arquivo de audio na navegacao
EXTENSOES_AUDIO = {".mp3", ".flac", ".m4a", ".wav", ".ogg", ".opus", ".aac"}


# ---------- Carregamento do lookup table ----------

def carregar_lookup():
    with open(LOOKUP_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def salvar_lookup(dados):
    with open(LOOKUP_PATH, "w", encoding="utf-8") as f:
        json.dump(dados, f, indent=2, ensure_ascii=False)


# ---------- Controle do player (mpv via socket IPC) ----------

class Player:
    """
    Gerencia um unico processo mpv por vez, controlado via socket IPC.

    Diferente da versao anterior, agora distingue "pausado" (processo
    mpv ainda vivo, midia carregada, so nao tocando) de "parado"
    (nenhum processo rodando).
    """

    def __init__(self, socket_path):
        self.socket_path = socket_path
        self.processo = None
        self.codigo_atual = None
        self.tipo_atual = None
        self.path_atual = None
        self.pausado = False
        self.volume_desejado = VOLUME_NORMAL  # persiste entre midias/trocas

    # -- ciclo de vida do processo --

    def tocar_novo(self, codigo, entrada):
        """Inicia uma midia nova do zero, descartando a anterior."""
        self.parar()

        tipo = entrada.get("tipo")
        path = entrada.get("path")
        loop = entrada.get("loop", True)  # padrao: loop ativado (comportamento historico)

        if os.path.exists(self.socket_path):
            os.remove(self.socket_path)

        args_base = [
            "mpv", "--no-video",
            f"--input-ipc-server={self.socket_path}",
            "--idle=once",
            f"--volume={self.volume_desejado}",
            "--audio-device=alsa/plughw:0,0",
        ]

        if tipo == "arquivo":
            args = args_base + (["--loop-file=inf"] if loop else []) + [path]
        elif tipo == "pasta":
            args = args_base + ["--directory-mode=lazy"] + (["--loop-playlist=inf"] if loop else []) + [path]
        elif tipo == "m3u":
            args = args_base + (["--loop-playlist=inf"] if loop else []) + ["--playlist=" + path]
        elif tipo == "youtube":
            args = args_base + (["--loop-file=inf"] if loop else []) + ["--ytdl-format=bestaudio/worst", path]
        else:
            print(f"Tipo de midia desconhecido para '{codigo}': {tipo}")
            return False

        print(f"[{time.strftime('%H:%M:%S')}] Tocando (novo): {codigo} ({tipo}, loop={loop}) -> {path}")
        self.processo = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.codigo_atual = codigo
        self.tipo_atual = tipo
        self.path_atual = path
        self.pausado = False

        self._aguardar_socket()
        return True

    def pausar(self):
        if not self.esta_tocando() or self.pausado:
            return
        ok, _ = self.enviar_comando_ipc({"command": ["set_property", "pause", True]})
        if ok:
            self.pausado = True
            print(f"[{time.strftime('%H:%M:%S')}] Pausado: {self.codigo_atual}")

    def retomar(self):
        if not self.esta_tocando() or not self.pausado:
            return
        ok, _ = self.enviar_comando_ipc({"command": ["set_property", "pause", False]})
        if ok:
            self.pausado = False
            print(f"[{time.strftime('%H:%M:%S')}] Retomado: {self.codigo_atual}")

    def toggle_pause(self):
        if not self.esta_tocando():
            return False, "nenhuma midia em reproducao"
        if self.pausado:
            self.retomar()
        else:
            self.pausar()
        return True, None

    def parar(self):
        if self.processo and self.processo.poll() is None:
            self.processo.terminate()
            try:
                self.processo.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.processo.kill()
        self.processo = None
        self.codigo_atual = None
        self.tipo_atual = None
        self.path_atual = None
        self.pausado = False

    def esta_tocando(self):
        return self.processo is not None and self.processo.poll() is None

    # -- comandos via socket IPC --

    def _aguardar_socket(self, tentativas=20, intervalo=0.1):
        for _ in range(tentativas):
            if os.path.exists(self.socket_path):
                return True
            time.sleep(intervalo)
        return False

    def enviar_comando_ipc(self, comando_json):
        if not self.esta_tocando():
            return False, "nenhuma midia em reproducao"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(2)
                s.connect(self.socket_path)
                s.sendall((json.dumps(comando_json) + "\n").encode("utf-8"))
            return True, None
        except (ConnectionRefusedError, FileNotFoundError, socket.timeout) as e:
            return False, str(e)

    def consultar_propriedade_ipc(self, nome_propriedade):
        """
        Envia um comando 'get_property' e LE a resposta do mpv, diferente
        de enviar_comando_ipc que e fire-and-forget. Usado para ler
        time-pos/duration para o slider de progresso.

        Retorna (valor, erro). Se sucesso, erro e None.
        """
        if not self.esta_tocando():
            return None, "nenhuma midia em reproducao"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(2)
                s.connect(self.socket_path)
                s.sendall(
                    (json.dumps({"command": ["get_property", nome_propriedade]}) + "\n").encode("utf-8")
                )
                resposta_bruta = s.recv(4096).decode("utf-8", errors="ignore")

            # O mpv pode mandar varias linhas (eventos + resposta do comando).
            # Procura a linha que tem "error" no nivel raiz, que e a resposta
            # do nosso get_property especificamente.
            for linha in resposta_bruta.strip().split("\n"):
                if not linha:
                    continue
                dados = json.loads(linha)
                if "error" in dados and "data" in dados:
                    if dados["error"] == "success":
                        return dados["data"], None
                    return None, dados["error"]

            return None, "resposta inesperada do mpv"
        except (ConnectionRefusedError, FileNotFoundError, socket.timeout, json.JSONDecodeError) as e:
            return None, str(e)

    def obter_posicao(self):
        """Retorna {'posicao': segundos, 'duracao': segundos} ou (None, erro)."""
        if not self.esta_tocando():
            return None, "nenhuma midia em reproducao"

        posicao, erro = self.consultar_propriedade_ipc("time-pos")
        if erro:
            return None, erro

        duracao, erro = self.consultar_propriedade_ipc("duration")
        if erro:
            return None, erro

        return {
            "posicao": round(posicao, 1) if posicao is not None else None,
            "duracao": round(duracao, 1) if duracao is not None else None,
        }, None

    def buscar_posicao(self, segundos, relativo=False):
        """
        Move a reproducao para uma posicao especifica (relativo=False,
        usado pelo slider) ou avanca/retrocede um deslocamento
        (relativo=True, usado pelos botoes +5s/-30s/etc).
        """
        modo = "relative" if relativo else "absolute"
        return self.enviar_comando_ipc({"command": ["seek", segundos, modo]})

    def proxima(self):
        if self.tipo_atual not in TIPOS_COM_PLAYLIST:
            return True, "ignorado: tipo atual nao suporta navegacao"
        return self.enviar_comando_ipc({"command": ["playlist-next"]})

    def anterior(self):
        if self.tipo_atual not in TIPOS_COM_PLAYLIST:
            return True, "ignorado: tipo atual nao suporta navegacao"
        return self.enviar_comando_ipc({"command": ["playlist-prev"]})

    # -- feedback sonoro (beep com ducking) --

    def tocar_beep(self, caminho_som):
        """
        Toca um beep curto de feedback. Se houver musica em reproducao
        (e nao pausada), abaixa o volume dela durante o beep e restaura
        depois (ducking), para o beep ficar audivel sem cortar a musica.

        Roda em thread separada para nao bloquear a resposta HTTP.
        """
        def _tarefa():
            havia_musica_tocando = self.esta_tocando() and not self.pausado

            if havia_musica_tocando:
                self.enviar_comando_ipc({"command": ["set_property", "volume", VOLUME_DUCKING]})

            try:
                subprocess.run(
                    ["aplay", "-q", caminho_som],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
            except (subprocess.TimeoutExpired, FileNotFoundError) as e:
                print(f"[{time.strftime('%H:%M:%S')}] Falha ao tocar beep: {e}")

            if havia_musica_tocando:
                time.sleep(max(0, DURACAO_DUCKING_SEGUNDOS))
                self.enviar_comando_ipc({"command": ["set_property", "volume", self.volume_desejado]})

        threading.Thread(target=_tarefa, daemon=True).start()

    # -- controle de volume --

    def obter_volume(self):
        """Retorna o volume atual (consultado do mpv se houver midia tocando,
        ou o ultimo valor desejado caso contrario)."""
        if self.esta_tocando():
            volume, erro = self.consultar_propriedade_ipc("volume")
            if not erro and volume is not None:
                return round(volume), None
        return self.volume_desejado, None

    def definir_volume(self, novo_volume):
        """Define o volume (0-100), aplicando imediatamente se houver
        midia tocando, e guardando para as proximas midias/beeps."""
        novo_volume = max(0, min(100, int(novo_volume)))
        self.volume_desejado = novo_volume

        if self.esta_tocando():
            ok, erro = self.enviar_comando_ipc({"command": ["set_property", "volume", novo_volume]})
            if not ok:
                return False, erro
        return True, None


# ---------- Servidor Flask ----------

app = Flask(__name__)
player = Player(SOCKET_PATH)
lookup = carregar_lookup()


@app.route("/presenca", methods=["POST"])
def presenca():
    """
    Endpoint principal do modelo de "midia fisica".

    body: {"codigo": "musica:teste123"}  -- QR visivel
    body: {"codigo": null}               -- nenhum QR visivel
    """
    dados = request.get_json(silent=True) or {}
    codigo = dados.get("codigo")

    # Nenhum QR visivel -> cliente decidiu (apos seu proprio timer)
    # que deve pausar.
    if codigo is None:
        player.pausar()
        return jsonify({"status": "pausado", "codigo_atual": player.codigo_atual})

    entrada = lookup.get(codigo)
    if entrada is None:
        print(f"[{time.strftime('%H:%M:%S')}] Codigo nao reconhecido: {codigo}")
        player.tocar_beep(SOM_ERRO)
        return jsonify({"erro": "codigo nao encontrado no lookup", "codigo": codigo}), 404

    tipo = entrada.get("tipo")

    # QR de comando (proxima/anterior) -- nao troca midia
    if tipo == "comando":
        acao = entrada.get("acao")
        resposta = _executar_comando(acao)
        player.tocar_beep(SOM_OK)
        return resposta

    # Mesmo codigo que ja esta carregado
    if codigo == player.codigo_atual:
        if player.pausado:
            player.retomar()
            player.tocar_beep(SOM_OK)
            return jsonify({"status": "retomado", "codigo": codigo})
        return jsonify({"status": "ja_tocando", "codigo": codigo})

    # Codigo diferente -> troca imediatamente, como trocar um disco
    sucesso = player.tocar_novo(codigo, entrada)
    if not sucesso:
        player.tocar_beep(SOM_ERRO)
        return jsonify({"erro": "tipo de midia invalido", "codigo": codigo}), 500

    player.tocar_beep(SOM_OK)
    return jsonify({"status": "tocando", "codigo": codigo})


def _executar_comando(acao):
    if acao == "proxima":
        ok, erro = player.proxima()
    elif acao == "anterior":
        ok, erro = player.anterior()
    else:
        return jsonify({"erro": f"acao de comando desconhecida: {acao}"}), 400

    if not ok:
        return jsonify({"erro": erro, "acao": acao}), 409

    return jsonify({"status": "comando_executado", "acao": acao, "detalhe": erro})


@app.route("/parar", methods=["POST"])
def parar():
    player.parar()
    return jsonify({"status": "parado"})


@app.route("/status", methods=["GET"])
def status():
    return jsonify({
        "codigo_atual": player.codigo_atual,
        "tipo_atual": player.tipo_atual,
        "path_atual": player.path_atual,
        "tocando": player.esta_tocando(),
        "pausado": player.pausado,
    })


@app.route("/recarregar-lookup", methods=["POST"])
def recarregar_lookup():
    global lookup
    lookup = carregar_lookup()
    return jsonify({"status": "lookup recarregado", "total_entradas": len(lookup)})


# ---------- Controle remoto simples (URL do YouTube + play/pause/proxima/anterior) ----------

@app.route("/tocar-url", methods=["POST"])
def tocar_url():
    """
    Toca uma URL do YouTube diretamente, sem passar pelo lookup table.
    body: {"url": "https://www.youtube.com/watch?v=...", "loop": false}

    Por padrao NAO repete (loop=false), diferente das entradas do
    lookup table que tem loop=true por padrao -- midias enviadas pelo
    formulario sao tipicamente "tocar uma vez e pronto".
    """
    dados = request.get_json(silent=True) or {}
    url = (dados.get("url") or "").strip()
    loop = bool(dados.get("loop", False))

    if not url:
        return jsonify({"erro": "campo 'url' obrigatorio"}), 400

    if "youtube.com" not in url and "youtu.be" not in url:
        return jsonify({"erro": "isso nao parece ser uma URL do YouTube"}), 400

    entrada = {"tipo": "youtube", "path": url, "loop": loop}
    # Usa a propria URL como "codigo" interno, so para fins de identificacao
    sucesso = player.tocar_novo(url, entrada)
    if not sucesso:
        player.tocar_beep(SOM_ERRO)
        return jsonify({"erro": "falha ao iniciar reproducao"}), 500

    player.tocar_beep(SOM_OK)
    return jsonify({"status": "tocando", "url": url})


@app.route("/controle/play-pause", methods=["POST"])
def controle_play_pause():
    ok, erro = player.toggle_pause()
    if not ok:
        return jsonify({"erro": erro}), 409
    return jsonify({"status": "pausado" if player.pausado else "tocando"})


@app.route("/controle/proxima", methods=["POST"])
def controle_proxima():
    ok, erro = player.proxima()
    if not ok:
        return jsonify({"erro": erro}), 409
    return jsonify({"status": "ok", "detalhe": erro})


@app.route("/controle/anterior", methods=["POST"])
def controle_anterior():
    ok, erro = player.anterior()
    if not ok:
        return jsonify({"erro": erro}), 409
    return jsonify({"status": "ok", "detalhe": erro})


@app.route("/controle/posicao", methods=["GET"])
def controle_posicao():
    dados, erro = player.obter_posicao()
    if erro:
        return jsonify({"erro": erro}), 409
    return jsonify(dados)


@app.route("/controle/seek", methods=["POST"])
def controle_seek():
    """
    body: {"segundos": 45}              -> vai para o segundo 45 (slider)
    body: {"segundos": 5, "relativo": true}   -> avanca 5s
    body: {"segundos": -30, "relativo": true} -> retrocede 30s
    """
    dados = request.get_json(silent=True) or {}
    segundos = dados.get("segundos")
    relativo = bool(dados.get("relativo", False))

    if segundos is None:
        return jsonify({"erro": "campo 'segundos' obrigatorio"}), 400

    ok, erro = player.buscar_posicao(segundos, relativo=relativo)
    if not ok:
        return jsonify({"erro": erro}), 409
    return jsonify({"status": "ok"})


@app.route("/controle/volume", methods=["GET"])
def controle_obter_volume():
    volume, erro = player.obter_volume()
    if erro:
        return jsonify({"erro": erro}), 409
    return jsonify({"volume": volume})


@app.route("/controle/volume", methods=["POST"])
def controle_definir_volume():
    """body: {"volume": 70}  -- de 0 a 100"""
    dados = request.get_json(silent=True) or {}
    volume = dados.get("volume")

    if volume is None:
        return jsonify({"erro": "campo 'volume' obrigatorio"}), 400

    ok, erro = player.definir_volume(volume)
    if not ok:
        return jsonify({"erro": erro}), 409
    return jsonify({"status": "ok", "volume": player.volume_desejado})


@app.route("/controle", methods=["GET"])
def controle_pagina():
    return CONTROLE_HTML


# ---------- Administracao (interface web) ----------

@app.route("/admin", methods=["GET"])
def admin_pagina():
    return ADMIN_HTML


@app.route("/admin/lookup", methods=["GET"])
def admin_listar_lookup():
    """Retorna o lookup table completo, para a interface exibir/editar."""
    return jsonify(lookup)


@app.route("/admin/lookup", methods=["POST"])
def admin_salvar_entrada():
    """
    Cria ou atualiza uma entrada do lookup table.
    body: {"codigo": "jbx-001", "entrada": {"tipo": "arquivo", "path": "..."}}
    """
    global lookup
    dados = request.get_json(silent=True) or {}
    codigo = dados.get("codigo")
    entrada = dados.get("entrada")

    if not codigo or not isinstance(entrada, dict):
        return jsonify({"erro": "campos 'codigo' e 'entrada' sao obrigatorios"}), 400

    lookup[codigo] = entrada
    salvar_lookup(lookup)

    return jsonify({"status": "salvo", "codigo": codigo, "entrada": entrada})


@app.route("/admin/lookup/<codigo>", methods=["DELETE"])
def admin_remover_entrada(codigo):
    global lookup
    if codigo in lookup:
        del lookup[codigo]
        salvar_lookup(lookup)
        return jsonify({"status": "removido", "codigo": codigo})
    return jsonify({"erro": "codigo nao encontrado"}), 404


@app.route("/admin/arquivos", methods=["GET"])
def admin_listar_arquivos():
    """
    Lista arquivos e pastas dentro de RAIZ_MIDIA, para a interface
    montar um navegador simples sem o usuario digitar paths manualmente.

    query param opcional: ?subpasta=playlists/manu
    """
    subpasta = request.args.get("subpasta", "")
    caminho_alvo = os.path.normpath(os.path.join(RAIZ_MIDIA, subpasta))

    # Protecao simples contra navegar para fora da raiz (ex: ../../etc)
    if not caminho_alvo.startswith(os.path.normpath(RAIZ_MIDIA)):
        return jsonify({"erro": "caminho invalido"}), 400

    if not os.path.isdir(caminho_alvo):
        return jsonify({"erro": "pasta nao encontrada", "caminho": caminho_alvo}), 404

    pastas = []
    arquivos_audio = []
    outros_arquivos = []

    try:
        for nome in sorted(os.listdir(caminho_alvo), key=str.lower):
            caminho_completo = os.path.join(caminho_alvo, nome)
            if os.path.isdir(caminho_completo):
                pastas.append(nome)
            else:
                ext = os.path.splitext(nome)[1].lower()
                if ext in EXTENSOES_AUDIO:
                    arquivos_audio.append(nome)
                elif ext == ".m3u":
                    outros_arquivos.append(nome)
    except PermissionError:
        return jsonify({"erro": "sem permissao para ler essa pasta"}), 403

    return jsonify({
        "subpasta_atual": subpasta,
        "caminho_completo": caminho_alvo,
        "pastas": pastas,
        "arquivos_audio": arquivos_audio,
        "playlists_m3u": outros_arquivos,
    })


ADMIN_HTML = """
<!DOCTYPE html>
<html lang="pt-br">
<head>
<meta charset="UTF-8">
<title>Jukebox - Administracao</title>
<style>
  :root {
    --bg: #1b1d23;
    --card: #262932;
    --texto: #e8e9ed;
    --texto-fraco: #9499a8;
    --azul: #5b8cff;
    --verde: #4caf7d;
    --vermelho: #e25c5c;
    --borda: #383c47;
  }
  * { box-sizing: border-box; }
  body {
    background: var(--bg);
    color: var(--texto);
    font-family: -apple-system, system-ui, sans-serif;
    max-width: 760px;
    margin: 0 auto;
    padding: 24px 16px 60px;
  }
  h1 { font-size: 1.4rem; margin-bottom: 4px; }
  .subtitulo { color: var(--texto-fraco); margin-bottom: 24px; font-size: 0.9rem; }
  .card {
    background: var(--card);
    border: 1px solid var(--borda);
    border-radius: 10px;
    padding: 18px;
    margin-bottom: 20px;
  }
  label { display: block; font-size: 0.85rem; color: var(--texto-fraco); margin: 14px 0 5px; }
  input, select {
    width: 100%;
    background: var(--bg);
    border: 1px solid var(--borda);
    color: var(--texto);
    padding: 9px 10px;
    border-radius: 6px;
    font-size: 0.95rem;
  }
  button {
    cursor: pointer;
    border: none;
    border-radius: 6px;
    padding: 9px 16px;
    font-size: 0.9rem;
    font-weight: 600;
  }
  .btn-principal { background: var(--azul); color: white; margin-top: 16px; }
  .btn-secundario { background: var(--borda); color: var(--texto); }
  .btn-remover { background: transparent; color: var(--vermelho); padding: 4px 8px; font-size: 0.8rem; }
  .navegador {
    margin-top: 8px;
    border: 1px solid var(--borda);
    border-radius: 6px;
    max-height: 220px;
    overflow-y: auto;
  }
  .item-nav {
    padding: 8px 12px;
    border-bottom: 1px solid var(--borda);
    cursor: pointer;
    font-size: 0.88rem;
    display: flex;
    justify-content: space-between;
  }
  .item-nav:hover { background: var(--bg); }
  .item-nav.selecionado { background: rgba(91,140,255,0.18); }
  .breadcrumb { font-size: 0.8rem; color: var(--texto-fraco); margin-top: 8px; }
  table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
  th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--borda); }
  th { color: var(--texto-fraco); font-weight: 500; }
  .tag {
    display: inline-block;
    background: var(--borda);
    border-radius: 4px;
    padding: 1px 7px;
    font-size: 0.75rem;
    color: var(--texto-fraco);
  }
  .caminho-curto { color: var(--texto-fraco); font-size: 0.8rem; word-break: break-all; }
  .escondido { display: none; }
  .campo-checkbox { margin-top: 16px; }
  .label-checkbox {
    display: flex !important;
    align-items: center;
    gap: 8px;
    font-size: 0.88rem;
    color: var(--texto);
    cursor: pointer;
  }
  .label-checkbox input[type="checkbox"] {
    width: auto;
    cursor: pointer;
  }
  .tag-loop {
    font-size: 0.75rem;
    color: var(--texto-fraco);
  }
  .msg-status { margin-top: 10px; font-size: 0.85rem; min-height: 18px; }
  .msg-status.ok { color: var(--verde); }
  .msg-status.erro { color: var(--vermelho); }
</style>
</head>
<body>

<h1>Jukebox &mdash; Administracao</h1>
<div class="subtitulo">Vincule QR codes a musicas, playlists ou videos do YouTube.</div>

<div class="card">
  <strong>Nova entrada / editar existente</strong>

  <label>Codigo do QR</label>
  <input id="campo-codigo" placeholder="ex: jbx-007 ou comando:proxima">

  <label>Tipo de midia</label>
  <select id="campo-tipo" onchange="aoTrocarTipo()">
    <option value="arquivo">Arquivo (musica unica)</option>
    <option value="pasta">Pasta (toca tudo dentro, em ordem)</option>
    <option value="m3u">Playlist .m3u</option>
    <option value="youtube">YouTube (URL)</option>
    <option value="comando">Comando (proxima / anterior)</option>
  </select>

  <div id="bloco-navegador">
    <label>Escolha o arquivo/pasta no Umbrel</label>
    <div class="breadcrumb" id="breadcrumb">/</div>
    <div class="navegador" id="navegador"></div>
    <div class="caminho-curto" id="caminho-selecionado">Nada selecionado ainda.</div>
  </div>

  <div id="bloco-youtube" class="escondido">
    <label>URL do YouTube</label>
    <input id="campo-youtube" placeholder="https://www.youtube.com/watch?v=...">
  </div>

  <div id="bloco-comando" class="escondido">
    <label>Acao do comando</label>
    <select id="campo-acao">
      <option value="proxima">Proxima faixa</option>
      <option value="anterior">Faixa anterior</option>
    </select>
  </div>

  <div id="bloco-loop" class="campo-checkbox">
    <label class="label-checkbox">
      <input type="checkbox" id="campo-loop" checked>
      Repetir em loop enquanto o QR estiver visivel
    </label>
  </div>

  <button class="btn-principal" onclick="salvarEntrada()">Salvar vinculo</button>
  <div class="msg-status" id="msg-salvar"></div>
</div>

<div class="card">
  <strong>Entradas cadastradas</strong>
  <table id="tabela-lookup">
    <thead>
      <tr><th>Codigo</th><th>Tipo</th><th>Destino</th><th>Loop</th><th></th></tr>
    </thead>
    <tbody id="corpo-tabela"></tbody>
  </table>
</div>

<script>
let subpastaAtual = "";
let caminhoSelecionado = null;
let tipoSelecionadoNav = null; // "arquivo" ou "pasta", conforme o clique

function aoTrocarTipo() {
  const tipo = document.getElementById("campo-tipo").value;
  document.getElementById("bloco-navegador").classList.toggle("escondido", !(tipo === "arquivo" || tipo === "pasta" || tipo === "m3u"));
  document.getElementById("bloco-youtube").classList.toggle("escondido", tipo !== "youtube");
  document.getElementById("bloco-comando").classList.toggle("escondido", tipo !== "comando");
  document.getElementById("bloco-loop").classList.toggle("escondido", tipo === "comando");
  if (tipo === "pasta") {
    document.querySelector("#bloco-navegador label").textContent = "Escolha a PASTA da playlist";
  } else if (tipo === "m3u") {
    document.querySelector("#bloco-navegador label").textContent = "Escolha o arquivo .m3u";
  } else {
    document.querySelector("#bloco-navegador label").textContent = "Escolha o arquivo de musica";
  }
}

async function carregarNavegador(subpasta) {
  subpastaAtual = subpasta;
  const resp = await fetch(`/admin/arquivos?subpasta=${encodeURIComponent(subpasta)}`);
  const dados = await resp.json();
  if (dados.erro) {
    document.getElementById("navegador").innerHTML = `<div class="item-nav">${dados.erro}</div>`;
    return;
  }

  document.getElementById("breadcrumb").textContent = "/" + (dados.subpasta_atual || "");

  let html = "";
  if (subpasta) {
    const partes = subpasta.split("/");
    partes.pop();
    const pastaPai = partes.join("/");
    html += `<div class="item-nav" onclick="carregarNavegador('${pastaPai}')">.. (voltar)</div>`;
  }

  for (const pasta of dados.pastas) {
    const novoPath = subpasta ? `${subpasta}/${pasta}` : pasta;
    const tipo = document.getElementById("campo-tipo").value;
    html += `<div class="item-nav" onclick="carregarNavegador('${novoPath}')">
      <span>&#128193; ${pasta}</span>
      ${tipo === "pasta" ? `<button class="btn-secundario" onclick="event.stopPropagation(); selecionarCaminho('${novoPath}', 'pasta', '${pasta}')">usar esta pasta</button>` : ""}
    </div>`;
  }

  const listaArquivos = tipoAtualEhM3u() ? dados.playlists_m3u : dados.arquivos_audio;
  for (const arq of listaArquivos) {
    const novoPath = subpasta ? `${subpasta}/${arq}` : arq;
    html += `<div class="item-nav" onclick="selecionarCaminho('${novoPath}', 'arquivo', '${arq}')">&#127925; ${arq}</div>`;
  }

  document.getElementById("navegador").innerHTML = html || "<div class='item-nav'>Pasta vazia.</div>";
}

function tipoAtualEhM3u() {
  return document.getElementById("campo-tipo").value === "m3u";
}

function selecionarCaminho(caminhoRelativo, tipoItem, nomeExibicao) {
  caminhoSelecionado = "/mnt/umbrel/" + caminhoRelativo;
  tipoSelecionadoNav = tipoItem;
  document.getElementById("caminho-selecionado").textContent = "Selecionado: " + caminhoSelecionado;
}

async function carregarTabela() {
  const resp = await fetch("/admin/lookup");
  const dados = await resp.json();
  const corpo = document.getElementById("corpo-tabela");
  corpo.innerHTML = "";

  for (const codigo in dados) {
    const entrada = dados[codigo];
    const destino = entrada.path || entrada.acao || "";
    const temLoop = entrada.tipo !== "comando";
    const textoLoop = temLoop ? (entrada.loop === false ? "nao" : "sim") : "&mdash;";
    const linha = document.createElement("tr");
    linha.innerHTML = `
      <td>${codigo}</td>
      <td><span class="tag">${entrada.tipo}</span></td>
      <td class="caminho-curto">${destino}</td>
      <td class="tag-loop">${textoLoop}</td>
      <td><button class="btn-remover" onclick="removerEntrada('${codigo}')">remover</button></td>
    `;
    corpo.appendChild(linha);
  }
}

async function removerEntrada(codigo) {
  if (!confirm(`Remover o vinculo de "${codigo}"?`)) return;
  await fetch(`/admin/lookup/${encodeURIComponent(codigo)}`, { method: "DELETE" });
  carregarTabela();
}

async function salvarEntrada() {
  const codigo = document.getElementById("campo-codigo").value.trim();
  const tipo = document.getElementById("campo-tipo").value;
  const msg = document.getElementById("msg-salvar");

  if (!codigo) {
    msg.textContent = "Informe o codigo do QR.";
    msg.className = "msg-status erro";
    return;
  }

  let entrada = { tipo };

  if (tipo === "youtube") {
    const url = document.getElementById("campo-youtube").value.trim();
    if (!url) {
      msg.textContent = "Informe a URL do YouTube.";
      msg.className = "msg-status erro";
      return;
    }
    entrada.path = url;
    entrada.loop = document.getElementById("campo-loop").checked;
  } else if (tipo === "comando") {
    entrada.acao = document.getElementById("campo-acao").value;
  } else {
    if (!caminhoSelecionado) {
      msg.textContent = "Escolha um arquivo/pasta no navegador acima.";
      msg.className = "msg-status erro";
      return;
    }
    entrada.path = caminhoSelecionado;
    entrada.loop = document.getElementById("campo-loop").checked;
  }

  const resp = await fetch("/admin/lookup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ codigo, entrada }),
  });
  const resultado = await resp.json();

  if (resp.ok) {
    msg.textContent = `Salvo: ${codigo} -> ${tipo}`;
    msg.className = "msg-status ok";
    document.getElementById("campo-codigo").value = "";
    caminhoSelecionado = null;
    document.getElementById("caminho-selecionado").textContent = "Nada selecionado ainda.";
    carregarTabela();
  } else {
    msg.textContent = resultado.erro || "Erro ao salvar.";
    msg.className = "msg-status erro";
  }
}

aoTrocarTipo();
carregarNavegador("");
carregarTabela();
</script>
</body>
</html>
"""


CONTROLE_HTML = """
<!DOCTYPE html>
<html lang="pt-br">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jukebox - Controle</title>
<style>
  :root {
    --bg: #1b1d23;
    --card: #262932;
    --texto: #e8e9ed;
    --texto-fraco: #9499a8;
    --azul: #5b8cff;
    --verde: #4caf7d;
    --vermelho: #e25c5c;
    --borda: #383c47;
  }
  * { box-sizing: border-box; }
  body {
    background: var(--bg);
    color: var(--texto);
    font-family: -apple-system, system-ui, sans-serif;
    max-width: 420px;
    margin: 0 auto;
    padding: 28px 18px 60px;
  }
  h1 { font-size: 1.3rem; margin-bottom: 4px; }
  .subtitulo { color: var(--texto-fraco); margin-bottom: 24px; font-size: 0.88rem; }
  .card {
    background: var(--card);
    border: 1px solid var(--borda);
    border-radius: 10px;
    padding: 18px;
    margin-bottom: 20px;
  }
  label { display: block; font-size: 0.85rem; color: var(--texto-fraco); margin-bottom: 6px; }
  input {
    width: 100%;
    background: var(--bg);
    border: 1px solid var(--borda);
    color: var(--texto);
    padding: 11px 12px;
    border-radius: 6px;
    font-size: 1rem;
  }
  button {
    cursor: pointer;
    border: none;
    border-radius: 8px;
    font-weight: 600;
  }
  .btn-enviar {
    width: 100%;
    background: var(--azul);
    color: white;
    padding: 12px;
    font-size: 0.95rem;
    margin-top: 12px;
  }
  .label-checkbox-controle {
    display: flex !important;
    align-items: center;
    gap: 8px;
    font-size: 0.85rem;
    color: var(--texto-fraco);
    margin-top: 10px;
    cursor: pointer;
  }
  .label-checkbox-controle input[type="checkbox"] {
    width: auto;
    cursor: pointer;
  }
  .controles {
    display: flex;
    gap: 10px;
    justify-content: center;
  }
  .btn-controle {
    flex: 1;
    background: var(--borda);
    color: var(--texto);
    padding: 16px 0;
    font-size: 1.4rem;
  }
  .btn-controle:active { background: var(--azul); }

  .progresso-linha {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .tempo {
    font-size: 0.75rem;
    color: var(--texto-fraco);
    font-variant-numeric: tabular-nums;
    min-width: 38px;
    text-align: center;
  }
  .slider {
    flex: 1;
    -webkit-appearance: none;
    appearance: none;
    height: 5px;
    border-radius: 3px;
    background: var(--borda);
    outline: none;
    cursor: pointer;
  }
  .slider::-webkit-slider-thumb {
    -webkit-appearance: none;
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: var(--azul);
    cursor: pointer;
  }
  .slider::-moz-range-thumb {
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: var(--azul);
    border: none;
    cursor: pointer;
  }
  .slider:disabled { opacity: 0.4; cursor: default; }

  .controles-seek {
    display: flex;
    gap: 8px;
    justify-content: center;
    margin: 14px 0;
  }
  .btn-seek {
    flex: 1;
    background: var(--borda);
    color: var(--texto-fraco);
    padding: 9px 0;
    font-size: 0.8rem;
  }
  .btn-seek:active { background: var(--azul); color: white; }

  .volume-linha {
    margin-top: 18px;
    padding-top: 16px;
    border-top: 1px solid var(--borda);
  }
  .icone-volume {
    font-size: 0.95rem;
    min-width: 18px;
    text-align: center;
  }

  .msg-status { margin-top: 12px; font-size: 0.85rem; min-height: 18px; text-align: center; }
  .msg-status.ok { color: var(--verde); }
  .msg-status.erro { color: var(--vermelho); }

  .status-linha {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 20px;
    font-size: 0.78rem;
    font-weight: 600;
    white-space: nowrap;
  }
  .badge .ponto {
    width: 8px;
    height: 8px;
    border-radius: 50%;
  }
  .badge.tocando { background: rgba(76,175,125,0.15); color: var(--verde); }
  .badge.tocando .ponto { background: var(--verde); }
  .badge.pausado { background: rgba(245,180,80,0.15); color: #f5b450; }
  .badge.pausado .ponto { background: #f5b450; }
  .badge.parado { background: rgba(148,153,168,0.15); color: var(--texto-fraco); }
  .badge.parado .ponto { background: var(--texto-fraco); }

  .status-midia {
    font-size: 0.85rem;
    color: var(--texto);
    margin-top: 10px;
    word-break: break-all;
    line-height: 1.4;
  }
  .status-midia .rotulo { color: var(--texto-fraco); font-size: 0.75rem; display: block; margin-bottom: 2px; }
</style>
</head>
<body>

<h1>Jukebox &mdash; Controle</h1>
<div class="subtitulo">Toque um video do YouTube ou controle o que esta tocando.</div>

<div class="card">
  <div class="status-linha">
    <span class="badge parado" id="status-badge"><span class="ponto"></span><span id="status-badge-texto">carregando...</span></span>
  </div>
  <div class="status-midia" id="status-midia"></div>
</div>

<div class="card">
  <label>URL do YouTube</label>
  <input id="campo-url" placeholder="https://www.youtube.com/watch?v=..." inputmode="url">
  <label class="label-checkbox-controle">
    <input type="checkbox" id="campo-url-loop">
    Repetir em loop
  </label>
  <button class="btn-enviar" onclick="enviarUrl()">Tocar</button>
  <div class="msg-status" id="msg-url"></div>
</div>

<div class="card">
  <div class="progresso-linha">
    <span class="tempo" id="tempo-atual">--:--</span>
    <input type="range" id="slider-progresso" class="slider" min="0" max="100" value="0" step="1">
    <span class="tempo" id="tempo-total">--:--</span>
  </div>

  <div class="controles-seek">
    <button class="btn-seek" onclick="seekRelativo(-30)">&minus;30s</button>
    <button class="btn-seek" onclick="seekRelativo(-5)">&minus;5s</button>
    <button class="btn-seek" onclick="seekRelativo(5)">+5s</button>
    <button class="btn-seek" onclick="seekRelativo(30)">+30s</button>
  </div>

  <div class="controles">
    <button class="btn-controle" onclick="enviarControle('anterior')" aria-label="Anterior">&#9198;</button>
    <button class="btn-controle" onclick="enviarControle('play-pause')" aria-label="Play/Pause">&#9199;</button>
    <button class="btn-controle" onclick="enviarControle('proxima')" aria-label="Proxima">&#9197;</button>
  </div>
  <div class="msg-status" id="msg-controle"></div>

  <div class="progresso-linha volume-linha">
    <span class="icone-volume">&#128266;</span>
    <input type="range" id="slider-volume" class="slider" min="0" max="100" value="100" step="1">
    <span class="tempo" id="valor-volume">100%</span>
  </div>
</div>

<script>
function rotuloTipo(tipo) {
  const nomes = {
    arquivo: "Arquivo",
    pasta: "Playlist (pasta)",
    m3u: "Playlist (m3u)",
    youtube: "YouTube",
  };
  return nomes[tipo] || tipo || "";
}

function nomeAmigavel(path, tipo) {
  if (!path) return "";
  if (tipo === "youtube") return path;
  // Extrai so o ultimo segmento do path (nome do arquivo/pasta)
  let pathLimpo = path;
  while (pathLimpo.endsWith("/")) {
    pathLimpo = pathLimpo.slice(0, -1);
  }
  const partes = pathLimpo.split("/");
  return partes[partes.length - 1] || path;
}

async function atualizarStatus() {
  try {
    const resp = await fetch("/status");
    const dados = await resp.json();

    const badge = document.getElementById("status-badge");
    const badgeTexto = document.getElementById("status-badge-texto");
    const midiaEl = document.getElementById("status-midia");

    let estado = "parado";
    let textoEstado = "Parado";
    if (dados.tocando && dados.pausado) {
      estado = "pausado";
      textoEstado = "Pausado";
    } else if (dados.tocando) {
      estado = "tocando";
      textoEstado = "Tocando";
    }

    badge.className = `badge ${estado}`;
    badgeTexto.textContent = textoEstado;

    if (dados.codigo_atual) {
      const nome = nomeAmigavel(dados.path_atual, dados.tipo_atual);
      midiaEl.innerHTML = `<span class="rotulo">${rotuloTipo(dados.tipo_atual)} &mdash; ${dados.codigo_atual}</span>${nome}`;
    } else {
      midiaEl.innerHTML = "";
    }
  } catch (e) {
    const badge = document.getElementById("status-badge");
    const badgeTexto = document.getElementById("status-badge-texto");
    badge.className = "badge parado";
    badgeTexto.textContent = "Sem conexao";
  }
}

async function enviarUrl() {
  const url = document.getElementById("campo-url").value.trim();
  const loop = document.getElementById("campo-url-loop").checked;
  const msg = document.getElementById("msg-url");

  if (!url) {
    msg.textContent = "Cole uma URL do YouTube.";
    msg.className = "msg-status erro";
    return;
  }

  msg.textContent = "Carregando...";
  msg.className = "msg-status";

  const resp = await fetch("/tocar-url", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url, loop }),
  });
  const resultado = await resp.json();

  if (resp.ok) {
    msg.textContent = "Tocando!";
    msg.className = "msg-status ok";
    document.getElementById("campo-url").value = "";
  } else {
    msg.textContent = resultado.erro || "Erro ao tocar.";
    msg.className = "msg-status erro";
  }

  atualizarStatus();
}

async function enviarControle(acao) {
  const msg = document.getElementById("msg-controle");
  const resp = await fetch(`/controle/${acao}`, { method: "POST" });
  const resultado = await resp.json();

  if (resp.ok) {
    msg.textContent = resultado.status || "ok";
    msg.className = "msg-status ok";
  } else {
    msg.textContent = resultado.erro || "Erro ao executar comando.";
    msg.className = "msg-status erro";
  }

  atualizarStatus();
}

// -- Slider de progresso --

let arrastandoSlider = false;

function formatarTempo(segundos) {
  if (segundos === null || segundos === undefined || isNaN(segundos)) return "--:--";
  segundos = Math.max(0, Math.round(segundos));
  const min = Math.floor(segundos / 60);
  const seg = segundos % 60;
  return `${min}:${String(seg).padStart(2, "0")}`;
}

async function atualizarProgresso() {
  if (arrastandoSlider) return; // nao sobrescreve enquanto o usuario arrasta

  const slider = document.getElementById("slider-progresso");
  const tempoAtualEl = document.getElementById("tempo-atual");
  const tempoTotalEl = document.getElementById("tempo-total");

  try {
    const resp = await fetch("/controle/posicao");
    const dados = await resp.json();

    if (!resp.ok || dados.posicao === null || dados.duracao === null) {
      slider.disabled = true;
      slider.value = 0;
      tempoAtualEl.textContent = "--:--";
      tempoTotalEl.textContent = "--:--";
      return;
    }

    slider.disabled = false;
    slider.max = Math.max(1, Math.round(dados.duracao));
    slider.value = Math.round(dados.posicao);
    tempoAtualEl.textContent = formatarTempo(dados.posicao);
    tempoTotalEl.textContent = formatarTempo(dados.duracao);
  } catch (e) {
    slider.disabled = true;
  }
}

async function seekAbsoluto(segundos) {
  await fetch("/controle/seek", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ segundos }),
  });
  atualizarProgresso();
}

async function seekRelativo(delta) {
  await fetch("/controle/seek", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ segundos: delta, relativo: true }),
  });
  atualizarProgresso();
}

const sliderEl = document.getElementById("slider-progresso");

sliderEl.addEventListener("input", () => {
  arrastandoSlider = true;
  document.getElementById("tempo-atual").textContent = formatarTempo(parseInt(sliderEl.value));
});

sliderEl.addEventListener("change", () => {
  seekAbsoluto(parseInt(sliderEl.value));
  arrastandoSlider = false;
});

// Suporte a touch (mobile) -- 'change' ja cobre touch na maioria dos
// navegadores modernos, mas garantimos liberar a flag em touchend
sliderEl.addEventListener("touchend", () => {
  setTimeout(() => { arrastandoSlider = false; }, 300);
});

// -- Slider de volume --

let arrastandoVolume = false;
let debounceVolume = null;

async function carregarVolumeInicial() {
  try {
    const resp = await fetch("/controle/volume");
    const dados = await resp.json();
    if (resp.ok && dados.volume !== undefined) {
      document.getElementById("slider-volume").value = dados.volume;
      document.getElementById("valor-volume").textContent = `${dados.volume}%`;
    }
  } catch (e) {
    // mantem o padrao (100%) se nao conseguir consultar
  }
}

async function enviarVolume(valor) {
  await fetch("/controle/volume", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ volume: valor }),
  });
}

const sliderVolumeEl = document.getElementById("slider-volume");

sliderVolumeEl.addEventListener("input", () => {
  arrastandoVolume = true;
  const valor = parseInt(sliderVolumeEl.value);
  document.getElementById("valor-volume").textContent = `${valor}%`;

  clearTimeout(debounceVolume);
  debounceVolume = setTimeout(() => enviarVolume(valor), 150);
});

sliderVolumeEl.addEventListener("change", () => {
  enviarVolume(parseInt(sliderVolumeEl.value));
  setTimeout(() => { arrastandoVolume = false; }, 200);
});

sliderVolumeEl.addEventListener("touchend", () => {
  setTimeout(() => { arrastandoVolume = false; }, 300);
});

atualizarStatus();
atualizarProgresso();
carregarVolumeInicial();
setInterval(atualizarStatus, 4000);
setInterval(atualizarProgresso, 2000);
</script>
</body>
</html>
"""


if __name__ == "__main__":
    print(f"Servidor do jukebox iniciado na porta {PORTA}.")
    print(f"{len(lookup)} midias carregadas do lookup table.")
    app.run(host="0.0.0.0", port=PORTA)