#!/usr/bin/env python3
"""
Gera os arquivos de beep de feedback sonoro usados pelo servidor.py.

Nao depende de numpy nem de nenhuma biblioteca externa -- so o modulo
'wave' e 'struct' da biblioteca padrao do Python, entao roda sem
instalar nada extra no Pi.

Uso: python3 gerar_beeps.py
Gera os arquivos dentro de ./sons/
"""

import math
import os
import struct
import wave

SAMPLE_RATE = 44100
PASTA_SAIDA = "sons"


def gerar_tom(freq, duracao_s, volume=0.5, fade_ms=15):
    n = int(SAMPLE_RATE * duracao_s)
    fade_n = max(1, int(SAMPLE_RATE * fade_ms / 1000))
    amostras = []
    for i in range(n):
        t = i / SAMPLE_RATE
        valor = math.sin(2 * math.pi * freq * t)
        if i < fade_n:
            env = i / fade_n
        elif i > n - fade_n:
            env = (n - i) / fade_n
        else:
            env = 1.0
        amostras.append(valor * env * volume)
    return amostras


def salvar_wav(path, amostras):
    with wave.open(path, "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SAMPLE_RATE)
        dados = b"".join(
            struct.pack("<h", int(max(-1, min(1, a)) * 32767)) for a in amostras
        )
        f.writeframes(dados)


def main():
    os.makedirs(PASTA_SAIDA, exist_ok=True)

    silencio_curto = [0.0] * int(SAMPLE_RATE * 0.08)

    # Beep de SUCESSO: 1 tom curto e grave
    sucesso = gerar_tom(330, 0.12)  # Mi3
    salvar_wav(os.path.join(PASTA_SAIDA, "beep_ok.wav"), sucesso)

    # Beep de NAO RECONHECIDO: 2 tons curtos (mesma altura, repetido)
    nao_reconhecido = (
        gerar_tom(220, 0.10) + silencio_curto + gerar_tom(220, 0.10)
    )  # La2, repetido
    salvar_wav(os.path.join(PASTA_SAIDA, "beep_erro.wav"), nao_reconhecido)

    print(f"Arquivos gerados em ./{PASTA_SAIDA}/:")
    for nome in ("beep_ok.wav", "beep_erro.wav"):
        caminho = os.path.join(PASTA_SAIDA, nome)
        print(f"  {caminho}: {os.path.getsize(caminho)} bytes")


if __name__ == "__main__":
    main()