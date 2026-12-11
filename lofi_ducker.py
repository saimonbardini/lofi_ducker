#!/usr/bin/env python3
"""
lofi_ducker.py — baixa o volume do YouTube (lo-fi) quando outro app toca áudio.

Como funciona:
  - A cada meio segundo lê `pmset -g assertions`. No macOS, quando um app
    toca som, o coreaudiod cria uma "assertion" dizendo qual PID está
    reproduzindo áudio. Assim dá para saber se o WhatsApp está tocando.
  - Quando um app vigiado começa a tocar, o script entra nas abas do
    YouTube do navegador e abaixa o volume do vídeo (ou pausa).
  - Quando o áudio termina, devolve o volume original (ou dá play).

Requisitos (macOS, só biblioteca padrão do Python):
  - Chrome: menu Visualizar > Desenvolvedor > "Permitir JavaScript de Eventos da Apple"
  - Safari: Ajustes > Avançado > "Mostrar recursos para desenvolvedores web";
            depois menu Desenvolvedor > "Permitir JavaScript de Eventos da Apple"
  - Na primeira execução o macOS pede para o Terminal controlar o navegador: aceite.

Uso:
  python3 lofi_ducker.py           # roda até Ctrl+C
  python3 lofi_ducker.py --debug   # mostra quais apps estão tocando áudio
"""

import re
import subprocess
import sys
import time

# ============ CONFIGURAÇÃO ============
# Apps que, ao tocar áudio, fazem o lo-fi abaixar (nome do processo).
APPS_VIGIADOS = ["WhatsApp"]

# Navegador onde o lo-fi toca: "Google Chrome", "Brave Browser",
# "Microsoft Edge" ou "Safari".
NAVEGADOR = "Google Chrome"

# "abaixar" = reduz o volume; "pausar" = pausa e retoma depois.
MODO = "abaixar"

# Volume durante o áudio do WhatsApp (0.0 a 1.0, relativo ao volume atual).
VOLUME_REDUZIDO = 0.15

# Segundos de silêncio antes de devolver o volume (evita "sobe e desce"
# entre um áudio e outro em sequência).
ESPERA_PARA_VOLTAR = 1.5

INTERVALO = 0.5  # segundos entre verificações

# Enquanto abaixado, reaplica a redução a cada N segundos (pega vídeos novos,
# anúncios e casos em que o YouTube devolveu o volume por conta própria).
REAPLICAR_A_CADA = 2.0
# ======================================

DEBUG = "--debug" in sys.argv

RE_PID = re.compile(r"Created for PID:\s*(\d+)")


def pids_tocando_audio():
    """Retorna os PIDs para os quais o coreaudiod abriu uma saída de áudio."""
    try:
        saida = subprocess.run(
            ["pmset", "-g", "assertions"],
            capture_output=True, text=True, timeout=5,
        ).stdout
    except Exception:
        return set()

    pids = set()
    linhas = saida.splitlines()
    for i, linha in enumerate(linhas):
        if "coreaudiod" in linha:
            # o "Created for PID" fica na mesma linha ou na seguinte
            trecho = linha + " " + (linhas[i + 1] if i + 1 < len(linhas) else "")
            m = RE_PID.search(trecho)
            if m:
                pids.add(int(m.group(1)))
    return pids


def nome_do_processo(pid):
    try:
        caminho = subprocess.run(
            ["ps", "-p", str(pid), "-o", "comm="],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
        return caminho.rsplit("/", 1)[-1]
    except Exception:
        return ""


def app_vigiado_tocando():
    nomes = {nome_do_processo(p) for p in pids_tocando_audio()}
    nomes.discard("")
    if DEBUG and nomes:
        print(time.strftime("%H:%M:%S"), " tocando áudio agora:",
              ", ".join(sorted(nomes)))
    return any(n in nomes for n in APPS_VIGIADOS)


def js_abaixar():
    if MODO == "pausar":
        return ("document.querySelectorAll('video').forEach(v=>{"
                "if(!v.paused){v.dataset.duckPaused='1';v.pause();}});")
    # O player do YouTube às vezes reaplica o próprio volume no <video>
    # (volume estável, anúncios, troca de qualidade...). Por isso, além de
    # abaixar, registramos um listener de 'volumechange' que segura o volume
    # baixo enquanto duckOrig existir. O estado fica todo em dataset (DOM),
    # que é compartilhado mesmo se o JS rodar num "mundo isolado".
    return ("document.querySelectorAll('video').forEach(v=>{"
            "if(v.dataset.duckOrig===undefined){v.dataset.duckOrig=v.volume;}"
            "const segura=()=>{if(v.dataset.duckOrig===undefined)return;"
            f"const alvo={VOLUME_REDUZIDO}*parseFloat(v.dataset.duckOrig);"
            "if(v.volume>alvo+0.001){v.volume=alvo;}};"
            "if(!v.dataset.duckListen){v.dataset.duckListen='1';"
            "v.addEventListener('volumechange',segura);}"
            "segura();});")


def js_restaurar():
    if MODO == "pausar":
        return ("document.querySelectorAll('video').forEach(v=>{"
                "if(v.dataset.duckPaused){delete v.dataset.duckPaused;v.play();}});")
    return ("document.querySelectorAll('video').forEach(v=>{"
            "if(v.dataset.duckOrig!==undefined){"
            # apaga duckOrig ANTES de mudar o volume, senão o listener
            # de 'volumechange' abaixaria de novo
            "const o=parseFloat(v.dataset.duckOrig);delete v.dataset.duckOrig;"
            "v.volume=o;}});")


def rodar_js_no_youtube(js):
    js = js.replace("\\", "\\\\").replace('"', '\\"')
    if NAVEGADOR == "Safari":
        comando = f'do JavaScript "{js}" in t'
    else:
        comando = f'execute t javascript "{js}"'

    script = f'''
    if application "{NAVEGADOR}" is running then
        tell application "{NAVEGADOR}"
            repeat with w in windows
                repeat with t in tabs of w
                    if URL of t contains "youtube.com" then
                        {comando}
                    end if
                end repeat
            end repeat
        end tell
    end if
    '''
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode != 0:
        print("Erro ao falar com o navegador:", r.stderr.strip())
        print("Confira se 'Permitir JavaScript de Eventos da Apple' está ativado.")


def main():
    print(f"Vigiando {', '.join(APPS_VIGIADOS)} — lo-fi no {NAVEGADOR} ({MODO}).")
    print("Ctrl+C para sair.")
    abaixado = False
    ultimo_som = 0.0
    ultima_aplicacao = 0.0

    try:
        while True:
            if app_vigiado_tocando():
                ultimo_som = time.time()
                if not abaixado:
                    print(time.strftime("%H:%M:%S"), "🔉 Áudio detectado — abaixando o lo-fi")
                    rodar_js_no_youtube(js_abaixar())
                    abaixado = True
                    ultima_aplicacao = time.time()
                elif time.time() - ultima_aplicacao > REAPLICAR_A_CADA:
                    rodar_js_no_youtube(js_abaixar())
                    ultima_aplicacao = time.time()
            elif abaixado and time.time() - ultimo_som > ESPERA_PARA_VOLTAR:
                print(time.strftime("%H:%M:%S"), "🔊 Áudio terminou — devolvendo o lo-fi")
                rodar_js_no_youtube(js_restaurar())
                abaixado = False
            time.sleep(INTERVALO)
    except KeyboardInterrupt:
        if abaixado:
            rodar_js_no_youtube(js_restaurar())
        print("\nAté mais!")


if __name__ == "__main__":
    main()
