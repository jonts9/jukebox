#!/usr/bin/env python3
"""
Cliente do Jukebox (roda no Raspberry Pi Zero W).

Modelo de "midia fisica": a cada frame, verifica se algum QR esta
visivel na camera.

  - QR visivel (novo ou o mesmo) -> avisa o servidor imediatamente.
  - Nenhum QR visivel -> so avisa o servidor (pausar) depois de
    PAUSA_APOS_SEGUNDOS sem ver nada -- tolera a mao da crianca
    passando na frente, ou pequenas oscilacoes de leitura.

Tambem expoe uma pagina web simples de preview da camera (nao precisa
ser tempo real -- atualiza a cada PREVIEW_INTERVALO_SEGUNDOS), util
para conferir enquadramento/foco remotamente sem precisar plugar
monitor no Zero.

Uso: python3 cliente.py
Ctrl+C para sair.

Preview: http://IP_DO_ZERO:8000/
"""

import threading
import time

import requests
from flask import Flask, Response
from picamera2 import Picamera2
from pyzbar import pyzbar
import cv2

# ---------- Configuracao ----------

SERVIDOR_URL = "http://192.168.31.197:5000"  # IP do B+ -- AJUSTAR
RESOLUCAO = (1296, 972)
TIMEOUT_REQUISICAO = 3.0

# Tempo sem ver NENHUM qr antes de mandar pausar.
# Parametrizavel -- ajuste aqui conforme os testes.
PAUSA_APOS_SEGUNDOS = 3.0

# Preview web da camera (nao precisa ser tempo real)
PREVIEW_PORTA = 8000
PREVIEW_INTERVALO_SEGUNDOS = 1.0  # com que frequencia o frame exibido atualiza
PREVIEW_QUALIDADE_JPEG = 70  # 0-100, menor = arquivo mais leve


# ---------- Estado compartilhado entre o loop da camera e o servidor web ----------

ultimo_frame_jpeg = None
lock_frame = threading.Lock()


# ---------- Comunicacao com o servidor principal (B+) ----------

def enviar_presenca(codigo):
    """codigo=None significa 'nenhum QR visivel'."""
    try:
        resposta = requests.post(
            f"{SERVIDOR_URL}/presenca",
            json={"codigo": codigo},
            timeout=TIMEOUT_REQUISICAO,
        )
        dados = resposta.json()

        if resposta.status_code == 200:
            print(f"[{time.strftime('%H:%M:%S')}] OK: {dados.get('status')} (codigo={codigo})")
        else:
            print(f"[{time.strftime('%H:%M:%S')}] Erro do servidor: {dados.get('erro')}")

    except requests.exceptions.RequestException as e:
        print(f"[{time.strftime('%H:%M:%S')}] Falha ao contatar servidor: {e}")


# ---------- Servidor web de preview (roda em thread separada) ----------

app_preview = Flask(__name__)

PAGINA_PREVIEW_HTML = """
<!DOCTYPE html>
<html lang="pt-br">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Preview da Camera - Jukebox</title>
<style>
  body {
    background: #1b1d23;
    color: #e8e9ed;
    font-family: -apple-system, system-ui, sans-serif;
    margin: 0;
    padding: 16px;
    text-align: center;
  }
  h1 { font-size: 1.1rem; margin-bottom: 4px; }
  .subtitulo { color: #9499a8; font-size: 0.8rem; margin-bottom: 16px; }
  img {
    max-width: 100%;
    border-radius: 8px;
    border: 1px solid #383c47;
  }
</style>
</head>
<body>
  <h1>Preview da camera</h1>
  <div class="subtitulo">Atualiza a cada ~1s -- nao e tempo real</div>
  <img id="preview" src="/frame.jpg" alt="Preview da camera">
  <script>
    const img = document.getElementById("preview");
    setInterval(() => {
      img.src = "/frame.jpg?t=" + Date.now();  // evita cache do navegador
    }, __INTERVALO_MS__);
  </script>
</body>
</html>
""".replace("__INTERVALO_MS__", str(int(PREVIEW_INTERVALO_SEGUNDOS * 1000)))


@app_preview.route("/")
def pagina_preview():
    return PAGINA_PREVIEW_HTML


@app_preview.route("/frame.jpg")
def frame_atual():
    with lock_frame:
        if ultimo_frame_jpeg is None:
            return "Sem frame disponivel ainda", 503
        dados = bytes(ultimo_frame_jpeg)
    return Response(dados, mimetype="image/jpeg")


def rodar_servidor_preview():
    # use_reloader=False e necessario rodando em thread (o reloader do
    # Flask so funciona na thread principal)
    app_preview.run(host="0.0.0.0", port=PREVIEW_PORTA, debug=False, use_reloader=False)


# ---------- Loop principal ----------

def main():
    global ultimo_frame_jpeg

    picam2 = Picamera2()
    config = picam2.create_preview_configuration(
        main={"size": RESOLUCAO, "format": "RGB888"}
    )
    picam2.configure(config)
    picam2.start()

    thread_preview = threading.Thread(target=rodar_servidor_preview, daemon=True)
    thread_preview.start()

    print(f"Cliente do jukebox iniciado. Servidor: {SERVIDOR_URL}")
    print(f"Pausa apos {PAUSA_APOS_SEGUNDOS}s sem ver QR nenhum.")
    print(f"Preview da camera em: http://0.0.0.0:{PREVIEW_PORTA}/")
    print("Aponte um QR code... Ctrl+C para sair.\n")

    codigo_informado_ao_servidor = None  # ultimo estado que o servidor recebeu
    momento_ultima_visao = None          # quando foi a ultima vez que vimos QR
    pausa_ja_enviada = True              # comeca True pois nada esta tocando ainda
    ultimo_envio_preview = 0.0

    try:
        while True:
            frame = picam2.capture_array()
            gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
            codigos = pyzbar.decode(gray)

            agora = time.time()

            # Atualiza o frame de preview, sem fazer isso a cada
            # iteracao do loop (so no intervalo configurado, para nao
            # gastar CPU codificando JPEG sem necessidade)
            if agora - ultimo_envio_preview >= PREVIEW_INTERVALO_SEGUNDOS:
                frame_bgr = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
                ok, buffer_jpeg = cv2.imencode(
                    ".jpg", frame_bgr,
                    [cv2.IMWRITE_JPEG_QUALITY, PREVIEW_QUALIDADE_JPEG],
                )
                if ok:
                    with lock_frame:
                        ultimo_frame_jpeg = buffer_jpeg
                ultimo_envio_preview = agora

            codigo_visivel_agora = None
            if codigos:
                # Se houver mais de um QR no campo de visao, usa o primeiro.
                codigo_visivel_agora = codigos[0].data.decode("utf-8")

            if codigo_visivel_agora is not None:
                momento_ultima_visao = agora

                # QR visivel: avisa o servidor se for um codigo diferente
                # do que ele ja sabe, OU se for o mesmo codigo mas o
                # servidor foi avisado de pausa nesse meio tempo (nesse
                # caso precisa reenviar para disparar a retomada).
                eh_codigo_novo = codigo_visivel_agora != codigo_informado_ao_servidor
                precisa_retomar = (
                    codigo_visivel_agora == codigo_informado_ao_servidor
                    and pausa_ja_enviada
                )

                if eh_codigo_novo or precisa_retomar:
                    print(f"[{time.strftime('%H:%M:%S')}] QR detectado: {codigo_visivel_agora}")
                    enviar_presenca(codigo_visivel_agora)
                    codigo_informado_ao_servidor = codigo_visivel_agora
                    pausa_ja_enviada = False

            else:
                # Nenhum QR visivel neste frame.
                tempo_sem_ver = (
                    (agora - momento_ultima_visao)
                    if momento_ultima_visao is not None
                    else float("inf")
                )

                deve_pausar = (
                    tempo_sem_ver >= PAUSA_APOS_SEGUNDOS
                    and not pausa_ja_enviada
                    and codigo_informado_ao_servidor is not None
                )

                if deve_pausar:
                    print(f"[{time.strftime('%H:%M:%S')}] QR ausente ha {tempo_sem_ver:.1f}s -> pausando")
                    enviar_presenca(None)
                    pausa_ja_enviada = True
                    # Mantem codigo_informado_ao_servidor -- se o MESMO QR
                    # voltar, o servidor sabe que e o caso de "retomar".

            time.sleep(0.1)

    except KeyboardInterrupt:
        print("\nEncerrando...")
    finally:
        picam2.stop()


if __name__ == "__main__":
    main()