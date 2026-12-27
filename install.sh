#!/usr/bin/env bash
# Instalador de este repo de dotfiles (flipfrog/hypr + resto de
# config de shell/WM). Pensado para Arch/CachyOS.
#
# Uso en una máquina nueva: bootstrap.sh (una línea, clona + respalda +
# corre esto). A mano, este repo vive en ~/.config, no en una carpeta
# aparte, así que "clonar" significa fusionarlo con lo que ya haya ahí:
#
#   git clone --depth 1 <url-del-repo> /tmp/dotfiles-clone
#   cp -a /tmp/dotfiles-clone/. ~/.config/
#   rm -rf /tmp/dotfiles-clone
#   bash ~/.config/install.sh
#
# Pregunta dos cosas (teclado y extras, en un menú para marcar cada uno);
# sin terminal o para no preguntar:
#   FLIPFROG_KB=latam|es|us|us-intl
#   FLIPFROG_EXTRAS=0|1|ids,separados (ver EXTRAS_LIST)
#
# `install.sh --extras` (lo que corre `ff-extras`): solo el menú de extras
# y su instalación, para elegirlos después de la primera instalación.
#
# Salida: una barra de progreso con lo que está haciendo; todo lo demás
# va a ~/.cache/flipfrog-install.log. Idempotente (instala con --needed).
set -euo pipefail

TARGET="$HOME/.config"
EXTRAS_ONLY=0
[[ "${1:-}" == "--extras" ]] && EXTRAS_ONLY=1

if [[ "$(cd "$(dirname "$(readlink -f "$0")")" && pwd)" != "$TARGET" ]]; then
    echo "Este script asume que ya vive en ~/.config (ver comentario de uso arriba)." >&2
    exit 1
fi

if [[ -t 1 ]]; then
    BOLD=$'\033[1m'; RESET=$'\033[0m'; DIM=$'\033[2m'
    GREEN=$'\033[32m'; YELLOW=$'\033[33m'; RED=$'\033[31m'; CYAN=$'\033[36m'
    BAR_MODE=1
else
    BOLD=""; RESET=""; DIM=""; GREEN=""; YELLOW=""; RED=""; CYAN=""
    BAR_MODE=0
fi

# Símbolos: la consola de texto de Linux (TERM=linux, donde corre la
# instalación desde el TTY) no trae braille ni ✓/❯/⚠/✘ en su fuente --
# el spinner salía como "1" (visto en VM). Ahí van en ASCII.
if [[ "${TERM:-}" == linux ]]; then
    SPIN=('|' '/' '-' '\'); G_OK="*"; G_PTR=">"; G_WARN="!"; G_FAIL="X"
else
    SPIN=(⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏); G_OK="✓"; G_PTR="❯"; G_WARN="⚠"; G_FAIL="✘"
fi
SPIN_I=0

LOG="$HOME/.cache/flipfrog-install.log"
mkdir -p "$(dirname "$LOG")"
: > "$LOG"
log() { printf '%s\n' "$*" >> "$LOG"; }

WARNINGS=()
warn() { WARNINGS+=("$1"); log "AVISO: $1"; }

# Preguntas por /dev/tty: con `curl ... | bash` (bootstrap.sh) stdin es el
# propio script y `read` se lo comería.
if { : < /dev/tty; } 2>/dev/null; then
    HAS_TTY=1
else
    HAS_TTY=0
fi

ask() {  # ask <variable> <texto>
    local answer=""
    [[ $HAS_TTY == 1 ]] && read -r -p "$2" answer < /dev/tty
    printf -v "$1" '%s' "$answer"
}

# Pantalla: cada pregunta se borra al contestarla y queda solo el resumen
# (título + respuestas), con la barra debajo.
SUMMARY=()
[[ -n "${FLIPFROG_BACKUP:-}" ]] && SUMMARY+=("Tu configuración anterior quedó en ${FLIPFROG_BACKUP/#$HOME/\~}")
screen() {
    [[ $BAR_MODE == 1 ]] && printf '\033[H\033[2J\033[3J'
    if [[ $EXTRAS_ONLY == 1 ]]; then
        echo "${BOLD}${GREEN}Instalando extras de flipfrog${RESET}"
    else
        echo "${BOLD}${GREEN}Instalando flipfrog (Hyprland + barra + panel)${RESET}"
    fi
    local line
    for line in "${SUMMARY[@]}"; do echo "$line"; done
}

KEYBOARD_FILE="$TARGET/hypr/keyboard.lua"
KB="${FLIPFROG_KB:-}"
if [[ $EXTRAS_ONLY == 0 ]]; then  # ---- teclado (no en ff-extras)
if [[ -z "$KB" && ! -f "$KEYBOARD_FILE" && $HAS_TTY == 1 ]]; then
    screen
    echo
    echo "${BOLD}¿Qué teclado tienes?${RESET}"
    echo "  1) Español Latinoamérica (tiene Ñ, y ¿ junto al 0)"
    echo "  2) Español España (tiene Ñ, y ' junto al 0)"
    echo "  3) Inglés (sin Ñ)"
    echo "  4) Inglés internacional (sin Ñ, acentos con ' + letra)"
    ask kb_choice "Elige un número [1]: "
    case "$kb_choice" in
        2) KB=es ;;
        3) KB=us ;;
        4) KB=us-intl ;;
        *) KB=latam ;;
    esac
fi
case "$KB" in
    latam)   SUMMARY+=("Teclado: Español Latinoamérica") ;;
    es)      SUMMARY+=("Teclado: Español España") ;;
    us)      SUMMARY+=("Teclado: Inglés") ;;
    us-intl) SUMMARY+=("Teclado: Inglés internacional") ;;
    "")      SUMMARY+=("Teclado: sin cambios") ;;
    *)       SUMMARY+=("Teclado: $KB") ;;
esac
fi  # ---- fin teclado

# Extras: menú para marcar uno por uno (pedido explícito del usuario).
# FLIPFROG_EXTRAS: 0 = ninguno, 1 = todos, o ids separados por coma
# (ver los ids en EXTRAS_LIST); sin la variable, EXTRA_DEFAULTS marcados.
# Una entrada por extra: id|sección|nombre|descripción|comando (si existe,
# ya está instalado; "pkg:<paquete>" para los que no traen comando;
# "file:<ruta desde ~>" para funciones del repo que solo se activan). La
# sección se muestra como encabezado cuando cambia.
EXTRAS_LIST=(
    "brave|Internet|Brave Origin|navegador (el que abre SUPER+B y los enlaces)|brave-origin"
    "vesktop|Internet|Discord (Vesktop)|Discord con soporte para compartir pantalla en Wayland|vesktop"
    "zapfast|Internet|WhatsApp (ZapFast)|cliente nativo de WhatsApp, ligero|zapfast"
    "stremio|Internet|Stremio|películas y series en streaming|stremio"
    "onlyoffice|Oficina y creación|OnlyOffice|documentos, hojas de cálculo y presentaciones|onlyoffice-desktopeditors"
    "gimp|Oficina y creación|GIMP|editor de imágenes|gimp"
    "obs|Oficina y creación|OBS Studio|grabar la pantalla y hacer streams|obs"
    "davinci|Oficina y creación|DaVinci Resolve|editor de video profesional (~3.3 GB, tarda mucho, ver aviso)|davinci-resolve"
    "vlc|Oficina y creación|VLC|reproductor de video y música|vlc"
    "galculator|Oficina y creación|Calculadora (Galculator)|calculadora sencilla, con modo científico|galculator"
    "audiolibros|Oficina y creación|Audiolibros narrados|convierte libros EPUB en audio (voz en español, ~73 MB)|piper-tts"
    "steam|Juegos|Steam|tienda de juegos de PC|steam"
    "millennium|Juegos|Temas para Steam (Millennium)|Steam con los colores del tema; también instala Steam|pkg:millennium-bin"
    "tiempojuego|Juegos|Tiempo de juego|registra cuánto juegas de verdad y cuánto queda abierto cada juego|file:.local/share/flipfrog/playtime-config.json"
    "shelly|Sistema|Shelly|tienda de apps: busca e instala cualquier programa sin usar la terminal|shelly"
    "openrgb|Sistema|OpenRGB|controla las luces RGB del teclado, mouse, RAM, etc.|openrgb"
    "overskride|Sistema|Overskride|administrador de Bluetooth alterno al del panel|overskride"
)
EXTRA_IDS=(); EXTRA_SECTIONS=(); EXTRA_NAMES=(); EXTRA_DESC=(); EXTRA_CMDS=()
for row in "${EXTRAS_LIST[@]}"; do
    IFS='|' read -r id section name desc cmd <<< "$row"
    EXTRA_IDS+=("$id"); EXTRA_SECTIONS+=("$section"); EXTRA_NAMES+=("$name")
    EXTRA_DESC+=("$desc"); EXTRA_CMDS+=("$cmd")
done
installed_extra() {  # installed_extra <índice>
    local cmd="${EXTRA_CMDS[$1]}"
    if [[ $cmd == pkg:* ]]; then
        pacman -Q "${cmd#pkg:}" >/dev/null 2>&1
    elif [[ $cmd == file:* ]]; then
        [[ -e "$HOME/${cmd#file:}" ]]
    else
        command -v "$cmd" >/dev/null
    fi
}
# Marcados por defecto: Brave es el navegador del repo (mimeapps.list,
# SUPER+B, búsqueda con "?" del launcher) y Shelly es dónde instalar lo que
# no esté en esta lista sin usar la terminal.
EXTRA_DEFAULTS=(brave shelly)
declare -A EXTRA_ON=()
EXTRAS_ENV="${FLIPFROG_EXTRAS:-}"
case "$EXTRAS_ENV" in
    1|all) for id in "${EXTRA_IDS[@]}"; do EXTRA_ON[$id]=1; done ;;
    "") for i in "${!EXTRA_IDS[@]}"; do
            [[ " ${EXTRA_DEFAULTS[*]} " == *" ${EXTRA_IDS[$i]} "* ]] && ! installed_extra "$i" \
                && EXTRA_ON[${EXTRA_IDS[$i]}]=1
        done ;;
    0) ;;
    *) IFS=, read -ra env_ids <<< "$EXTRAS_ENV"; for id in "${env_ids[@]}"; do EXTRA_ON[$id]=1; done ;;
esac

toggle_extra() {  # toggle_extra <índice> -- los ya instalados no se marcan
    local id="${EXTRA_IDS[$1]}"
    installed_extra "$1" && return 0
    if [[ -n "${EXTRA_ON[$id]:-}" ]]; then unset "EXTRA_ON[$id]"; else EXTRA_ON[$id]=1; fi
}

extras_menu() {
    local cursor=0 key rest i mark pointer
    printf '\033[?25l'
    while true; do
        screen
        echo
        echo "${BOLD}¿Qué extras quieres instalar?${RESET} Todos son opcionales; los que vienen marcados son los recomendados."
        echo "${DIM}↑/↓ para moverte, Espacio marca o desmarca, Enter para continuar${RESET}"
        if [[ $EXTRAS_ONLY == 0 ]]; then
            echo "${DIM}¿Prefieres decidir después? Deja sin marcar lo que no quieras ahora y cuando quieras escribe ${RESET}ff-extras${DIM} en una terminal.${RESET}"
        fi
        echo
        for i in "${!EXTRA_IDS[@]}"; do
            if (( i == 0 )) || [[ ${EXTRA_SECTIONS[$i]} != "${EXTRA_SECTIONS[$((i - 1))]}" ]]; then
                (( i > 0 )) && echo
                echo "  ${YELLOW}${EXTRA_SECTIONS[$i]}${RESET}"
            fi
            mark=" "; [[ -n "${EXTRA_ON[${EXTRA_IDS[$i]}]:-}" ]] && mark="${GREEN}x${RESET}"
            installed_extra "$i" && mark="${DIM}${G_OK}${RESET}"
            pointer="  "; [[ $i == "$cursor" ]] && pointer="${CYAN}${G_PTR}${RESET} "
            if [[ $i == "$cursor" ]]; then
                echo "${pointer}[${mark}] ${BOLD}${EXTRA_NAMES[$i]}${RESET} ${DIM}— ${EXTRA_DESC[$i]}${RESET}"
            else
                echo "${pointer}[${mark}] ${EXTRA_NAMES[$i]} ${DIM}— ${EXTRA_DESC[$i]}${RESET}"
            fi
        done
        if [[ -n "${EXTRA_ON[davinci]:-}" ]]; then
            echo
            echo "${YELLOW}${G_WARN} DaVinci Resolve:${RESET} son ~3.3 GB y la instalación puede tardar mucho (más de una hora"
            echo "  con internet lento); la barra se puede quedar un buen rato en el mismo punto. Si no lo necesitas"
            echo "  ya, instálalo después con ${BOLD}ff-extras${RESET}."
        fi
        echo
        echo "${DIM}${G_OK} = ya instalado${RESET}"
        IFS= read -rsn1 key < /dev/tty || break
        if [[ $key == $'\e' ]]; then
            IFS= read -rsn2 -t 0.05 rest < /dev/tty || rest=""
            key+="$rest"
        fi
        case "$key" in
            $'\e[A'|k) (( cursor > 0 )) && cursor=$((cursor - 1)) ;;
            $'\e[B'|j) (( cursor < ${#EXTRA_IDS[@]} - 1 )) && cursor=$((cursor + 1)) ;;
            " ") toggle_extra "$cursor" ;;
            [1-9])
                i=$((key - 1))
                if (( i < ${#EXTRA_IDS[@]} )); then cursor=$i; toggle_extra "$i"; fi ;;
            "") break ;;
        esac
    done
    printf '\033[?25h'
}

[[ -z "$EXTRAS_ENV" && $HAS_TTY == 1 ]] && extras_menu
if [[ $EXTRAS_ONLY == 1 && ${#EXTRA_ON[@]} == 0 ]]; then
    echo
    echo "No marcaste ningún extra; no hay nada que instalar."
    exit 0
fi
# Millennium no sirve sin Steam.
[[ -n "${EXTRA_ON[millennium]:-}" ]] && EXTRA_ON[steam]=1
extra() { [[ -n "${EXTRA_ON[$1]:-}" ]]; }

chosen=()
for i in "${!EXTRA_IDS[@]}"; do extra "${EXTRA_IDS[$i]}" && chosen+=("${EXTRA_NAMES[$i]}"); done
if (( ${#chosen[@]} )); then
    SUMMARY+=("Extras: $(IFS=,; echo "${chosen[*]}" | sed 's/,/, /g')")
else
    SUMMARY+=("Extras: ninguno")
fi

# `ff-extras` con solo funciones del repo por activar (Tiempo de juego):
# no hay nada que instalar, ni contraseña ni actualización del sistema.
NEEDS_PKGS=1
[[ $EXTRAS_ONLY == 1 && "${!EXTRA_ON[*]}" == tiempojuego ]] && NEEDS_PKGS=0

if [[ $NEEDS_PKGS == 1 ]]; then  # ---- contraseña
# Contraseña una sola vez: las compilaciones de AUR tardan más que el
# tiempo que sudo recuerda la contraseña.
screen
echo
if [[ $HAS_TTY == 1 ]]; then
    sudo -v -p "${BOLD}Escribe tu contraseña${RESET} (solo se pide una vez): " < /dev/tty
else
    sudo -v
fi
( while sleep 50; do sudo -n true 2>/dev/null || exit; kill -0 $$ 2>/dev/null || exit; done ) &
SUDO_KEEPALIVE=$!
trap 'kill $SUDO_KEEPALIVE 2>/dev/null; [[ $BAR_MODE == 1 ]] && printf "\033[?25h"' EXIT
SUMMARY+=("Contraseña ingresada, iniciando proceso...")
fi  # ---- fin contraseña

# Para el detalle final (opcional): paquetes de antes, servicios activados y
# archivos tocados fuera del repo ("ruta|qué es").
PKGS_BEFORE="$(pacman -Q)"
SERVICES=()
CHANGED=()
changed() { CHANGED+=("$1|$2"); }
screen
echo

# --- Barra de progreso. Cada etapa tiene un peso; dentro de las largas
# (pacman/paru) el avance y la etiqueta salen de su salida en el log
# (LC_ALL=C para leerla en inglés): "(12/58) installing foo", "foo
# downloading...", "==> Making package: foo".
W_BASE=30; W_LOGIN=3; W_SERVICES=2; W_PARU=3; W_APPS=15; W_AUR=20
W_UPDATE=15; W_EXTRAS_PACMAN=15; W_EXTRAS_AUR=20; W_MODELS=5; W_CONFIG=4; W_FONTS=2
if [[ $EXTRAS_ONLY == 1 ]]; then
    TOTAL_W=$((W_UPDATE + W_PARU + W_CONFIG))
else
    TOTAL_W=$((W_UPDATE + W_BASE + W_LOGIN + W_SERVICES + W_PARU + W_APPS + W_AUR + W_CONFIG + W_FONTS))
fi
(( ${#EXTRA_ON[@]} )) && TOTAL_W=$((TOTAL_W + W_EXTRAS_PACMAN + W_EXTRAS_AUR))
extra audiolibros && TOTAL_W=$((TOTAL_W + W_MODELS))
[[ $NEEDS_PKGS == 0 ]] && TOTAL_W=$W_CONFIG
RUN_OFF=0; DONE_W=0; STAGE_W=0; STAGE_FRAC=0; LABEL=""; LAST_LINE=""

draw() {  # draw <fracción 0-1000 dentro de la etapa> <etiqueta>
    # Nunca hacia atrás: con varios paquetes, la lectura de cada uno empieza de cero.
    (( $1 > STAGE_FRAC )) && STAGE_FRAC=$1
    local pct=$(( (DONE_W * 1000 + STAGE_W * STAGE_FRAC) / (TOTAL_W * 10) ))
    (( pct > 100 )) && pct=100
    if [[ $BAR_MODE == 0 ]]; then
        local line="[$pct%] $2"
        [[ "$line" != "$LAST_LINE" ]] && echo "$line"
        LAST_LINE="$line"
        return
    fi
    local width=30 filled=$(( pct * 30 / 100 ))
    local bar="${GREEN}$(printf '█%.0s' $(seq 1 $filled 2>/dev/null))${RESET}${DIM}$(printf '░%.0s' $(seq 1 $((width - filled)) 2>/dev/null))${RESET}"
    (( filled == 0 )) && bar="${DIM}$(printf '░%.0s' $(seq 1 $width))${RESET}"
    (( filled == width )) && bar="${GREEN}$(printf '█%.0s' $(seq 1 $width))${RESET}"
    local cols; cols=$(tput cols 2>/dev/null || echo 80)
    local text="$2"
    (( ${#text} > cols - 42 )) && text="${text:0:$((cols - 43))}…"
    SPIN_I=$(( (SPIN_I + 1) % ${#SPIN[@]} ))
    printf '\r\033[K\033[?25l[%s] %3d%%  %s %s' "$bar" "$pct" "${CYAN}${SPIN[$SPIN_I]}${RESET}" "$text"
}

stage() {  # stage <peso> <etiqueta>
    DONE_W=$((DONE_W + STAGE_W))
    STAGE_W=$1; STAGE_FRAC=0; LABEL="$2"
    log ""; log "=== $2"
    draw 0 "$LABEL"
}

# Avance y etiqueta a partir de lo que pacman/paru escribieron desde `off`.
# Sin terminal pacman no numera los paquetes ("upgrading gtk3...", sin
# "(n/m)"; la barra se quedaba en 0%, visto en VM): se cuentan contra el
# total de "Packages (N)". Los hooks del final sí traen "( n/m)"; el de
# initcpio (imagen de arranque, cuando se actualiza el kernel) es el más
# lento y se nombra aparte.
parse_progress() {  # parse_progress <offset>
    tail -c +"$(( $1 + 1 ))" "$LOG" 2>/dev/null | tr '\r' '\n' | awk -v base="$LABEL" '
        /^Packages \([0-9]+\)/ { match($0, /\(([0-9]+)\)/, m); total = m[1]; dl = 0; n = 0; post = 0 }
        / downloading\.\.\.$/  { dl++; state = "dl" }
        /^(\( *[0-9]+\/[0-9]+\) )?checking / { state = "check" }
        /^(\( *[0-9]+\/[0-9]+\) )?(installing|upgrading|reinstalling|downgrading) [^ ]+/ {
            line = $0; n++
            if (match(line, /^\( *([0-9]+)\/([0-9]+)\) /, m)) { n = m[1]; total = m[2] }
            sub(/^\( *[0-9]+\/[0-9]+\) /, "", line)
            split(line, w, " "); pkg = w[2]; sub(/\.\.\.$/, "", pkg)
            state = "inst" }
        /^:: Running post-transaction hooks/ { post = 1 }
        post && /^\( *[0-9]+\/[0-9]+\) / {
            match($0, /\( *([0-9]+)\/([0-9]+)\)/, m); hn = m[1]; ht = m[2]; state = "hooks"
            boot = ($0 ~ /initcpio|initramfs|dracut|mkinitcpio/) }
        /==> Making package: /  { split($0, a, "Making package: "); split(a[2], b, " "); build = b[1]; state = "build" }
        /==> Retrieving sources/ { if (build != "") state = "src" }
        END {
            if (state == "dl" && total > 0) printf "%d|Descargando paquetes (%d/%d)\n", 500 * dl / total, dl, total
            else if (state == "check") print "500|Verificando paquetes"
            else if (state == "inst" && total > 0) printf "%d|Instalando %s (%d/%d)\n", 500 + 450 * (n > total ? total : n) / total, pkg, n, total
            else if (state == "inst") printf "500|Instalando %s\n", pkg
            else if (state == "hooks" && boot) printf "%d|%s: preparando el arranque (tarda un poco)\n", 950 + 50 * hn / ht, base
            else if (state == "hooks" && ht > 0) printf "%d|%s: pasos finales (%d/%d)\n", 950 + 50 * hn / ht, base, hn, ht
            else if (state == "build") printf "300|Compilando %s\n", build
            else if (state == "src") printf "150|Descargando el código de %s\n", build
            else printf "0|%s\n", base
        }'
}

run() {  # run <comando...> -- en segundo plano, con la barra viva
    local off; off=$(stat -c %s "$LOG")
    RUN_OFF=$off
    LC_ALL=C "$@" >> "$LOG" 2>&1 < /dev/null &
    local pid=$! info frac text status=0
    while kill -0 "$pid" 2>/dev/null; do
        info=$(parse_progress "$off" || true)
        frac=${info%%|*}; text=${info#*|}
        draw "${frac:-0}" "${text:-$LABEL}"
        sleep 0.3
    done
    wait "$pid" || status=$?
    return $status
}

# Para la barra para mostrar algo en pantalla (un error o una pregunta).
break_bar() { [[ $BAR_MODE == 1 ]] && printf '\r\033[K\033[?25h'; return 0; }

fail() {  # fail <mensaje> -- error que impide seguir
    break_bar
    echo "${RED}${G_FAIL} $1${RESET}" >&2
    echo "${DIM}Últimas líneas del registro ($LOG):${RESET}" >&2
    tail -n 15 "$LOG" >&2
    exit 1
}

# pacman sin "¿Continuar? [S/n]". --noconfirm contesta "no" si hay que
# quitar un paquete en conflicto y la instalación falla: solo entonces se
# repite preguntando, fuera de la barra.
# Un espejo que falla (404, "Maximum file size exceeded", visto en VM):
# si la última salida fue un error de descarga, se vuelven a ordenar los
# espejos (cachyos-rate-mirrors, viene con CachyOS) y se resincroniza.
# Solo se le pregunta a la persona si pacman de verdad necesita una
# respuesta (paquetes en conflicto: --noconfirm contesta "no"); con otro
# error se falla con la barra y el final del registro, sin soltar toda la
# salida de pacman en pantalla (pedido explícito del usuario: solo barra).
needs_answer() {
    tail -c +"$(( RUN_OFF + 1 ))" "$LOG" | grep -qE "in conflict|conflicting dependencies|unresolvable package conflicts"
}

retry_mirrors() {
    command -v cachyos-rate-mirrors >/dev/null || return 1
    tail -n 60 "$LOG" | grep -qE "failed retrieving file|failed to retrieve some files" || return 1
    LABEL="Buscando espejos que respondan"
    draw "$STAGE_FRAC" "$LABEL"
    run sudo cachyos-rate-mirrors && run sudo pacman -Syy --noconfirm
}

# Lista de paquetes al día antes de instalar nada: en un CachyOS recién
# instalado está vieja y los espejos ya no tienen esas versiones (404 de
# gvfs, visto en VM). -Syu completo, nunca -Sy solo (actualización parcial).
upgrade() {
    run sudo pacman -Syu --noconfirm && return
    retry_mirrors && run sudo pacman -Syu --noconfirm && return
    needs_answer || return 1
    break_bar
    echo "${YELLOW}${G_WARN} pacman necesita que confirmes algo:${RESET}"
    sudo pacman -Syu < /dev/tty
}

pac() {
    run sudo pacman -S --needed --noconfirm "$@" && return
    retry_mirrors && run sudo pacman -S --needed --noconfirm "$@" && return
    needs_answer || return 1
    break_bar
    echo "${YELLOW}${G_WARN} pacman necesita que confirmes algo:${RESET}"
    sudo pacman -S --needed "$@" < /dev/tty
}

if [[ $NEEDS_PKGS == 1 ]]; then  # ---- paquetes
stage $W_UPDATE "Actualizando el sistema"
upgrade || fail "No se pudo actualizar el sistema"

if [[ $EXTRAS_ONLY == 0 ]]; then  # ---- base (no en ff-extras)
stage $W_BASE "Instalando el escritorio y sus dependencias"
pac \
    hyprland kitty \
    xdg-desktop-portal-hyprland gtk-layer-shell \
    python-gobject python-pillow python-cairo \
    pacman-contrib ffmpegthumbnailer icoutils \
    bluez bluez-utils ddcutil dunst wl-clipboard wl-clip-persist \
    thunar tumbler gvfs fish micro \
    adw-gtk-theme papirus-icon-theme awww mpvpaper \
    noto-fonts-emoji ttf-jetbrains-mono-nerd \
    radicale python-caldav python-icalendar python-httpx \
    hyprpolkitagent nethogs python-psutil \
    mpv python-requests python-cryptography yt-dlp libtorrent-rasterbar imagemagick libjpeg-turbo fuse2 \
    || fail "No se pudieron instalar los paquetes del escritorio"

# Sin gestor de login la PC arranca en una terminal de texto: pasa al
# instalar CachyOS con Hyprland sin el paquete de noctalia (probado en VM).
stage $W_LOGIN "Revisando la pantalla de inicio de sesión"
if [[ -e /etc/systemd/system/display-manager.service ]]; then
    log "Ya hay gestor de login: $(readlink -f /etc/systemd/system/display-manager.service)"
elif pac sddm && run sudo systemctl enable sddm.service; then
    # Sesión preseleccionada: Hyprland (no la variante con uwsm).
    printf '[Last]\nSession=/usr/share/wayland-sessions/hyprland.desktop\n' | sudo tee /var/lib/sddm/state.conf >/dev/null
    sudo chown sddm:sddm /var/lib/sddm/state.conf 2>/dev/null || true
    SERVICES+=("sddm.service (pantalla de inicio de sesión)")
    changed /var/lib/sddm/state.conf "sesión preseleccionada: Hyprland"
else
    warn "No se pudo instalar SDDM -- al reiniciar entra con tu usuario y escribe: Hyprland"
fi
# Instalación normal de CachyOS: noctalia viene incluido y su panel lo
# arranca la config de Hyprland de fábrica (qs -c noctalia-shell), que
# bootstrap.sh ya movió al respaldo -- queda instalado pero sin arrancar.
if pacman -Q noctalia-shell >/dev/null 2>&1 && grep -rqs 'noctalia-shell' "$TARGET/hypr/"; then
    warn "Tu config de Hyprland todavía arranca noctalia -- quita esa línea de hypr/config/autostart.lua"
fi

# hyprpolkitagent: sin agente de polkit, pkexec (UFW en el panel, uso de
# disco como administrador) falla con "No authentication agent found".
# filter-chain: ecualizador de la pestaña "Sonido" (sink-eq6.conf), proceso
# aparte de pipewire.service -- habilitarlo no corta el audio.
stage $W_SERVICES "Activando servicios (contraseñas, ecualizador)"
if run systemctl --user enable --now hyprpolkitagent.service; then
    SERVICES+=("hyprpolkitagent.service, de usuario (ventana de contraseña de pkexec)")
else
    warn "No se pudo habilitar hyprpolkitagent -- las acciones con contraseña del panel no van a funcionar"
fi
if run systemctl --user enable --now filter-chain.service; then
    SERVICES+=("filter-chain.service, de usuario (ecualizador de la pestaña Sonido)")
else
    warn "No se pudo habilitar el ecualizador (filter-chain.service)"
fi

fi  # ---- fin base

stage $W_PARU "Preparando el instalador de AUR (paru)"
if ! command -v paru >/dev/null; then
    pac paru || fail "paru no está en tus repos -- instálalo desde AUR: git clone https://aur.archlinux.org/paru.git && cd paru && makepkg -si"
fi

# Apps de la instalación base (pedido explícito del usuario); Brave y el
# resto de apps van en los extras. Se salta si su comando ya existe.
if [[ $EXTRAS_ONLY == 0 ]]; then  # ---- apps base (no en ff-extras)
stage $W_APPS "Instalando loupe y PowerImage"
APPS_PACMAN=()
# loupe: visor de los formatos que PowerImage no abre (SVG, TIFF, AVIF...).
command -v loupe        >/dev/null || APPS_PACMAN+=(loupe)
if [[ ${#APPS_PACMAN[@]} -gt 0 ]]; then
    pac "${APPS_PACMAN[@]}" \
        || warn "Falló la instalación de ${APPS_PACMAN[*]} -- reinténtalo con: sudo pacman -S ${APPS_PACMAN[*]}"
fi

# PowerImage: visor y editor predeterminado de PNG/JPEG/WebP/GIF/BMP
# (mimeapps.list). Binario de la última publicación de su repo; su acceso
# lo copia el bucle de flipfrog/desktop/ (X-Flipfrog-Requires=ff-powerimage).
POWERIMAGE_URL="https://github.com/ralf-jar/powerimage/releases/latest/download/powerimage-linux-x86_64.tar.gz"
[[ ":$PATH:" == *":$HOME/.local/bin:"* ]] || export PATH="$HOME/.local/bin:$PATH"
if ! command -v ff-powerimage >/dev/null; then
    if [[ $(uname -m) != x86_64 ]]; then
        warn "PowerImage solo tiene binario para x86_64 -- las imágenes se abren con loupe"
    else
        LABEL="Descargando PowerImage"
        pi_tmp="$(mktemp -d)"
        if run curl -fsSL -o "$pi_tmp/powerimage.tar.gz" "$POWERIMAGE_URL" \
            && run tar -xzf "$pi_tmp/powerimage.tar.gz" -C "$pi_tmp"; then
            install -Dm755 "$pi_tmp/ff-powerimage" "$HOME/.local/bin/ff-powerimage"
            install -Dm644 "$pi_tmp/powerimage.png" "$HOME/.local/share/icons/hicolor/128x128/apps/powerimage.png"
            changed "$HOME/.local/bin/ff-powerimage" "PowerImage, visor y editor de imágenes"
        else
            warn "Falló la descarga de PowerImage -- las imágenes se abren con loupe"
        fi
        rm -rf "$pi_tmp"
    fi
fi

# realesrgan / rar: acciones "Escalar imagen con IA" y "Comprimir a .rar" de Thunar (Thunar/uca.xml).
stage $W_AUR "Instalando cursor y herramientas de Thunar (AUR)"
APPS_AUR=(bibata-cursor-theme-bin realesrgan-ncnn-vulkan-bin rar)
run paru -S --needed --noconfirm --skipreview "${APPS_AUR[@]}" \
    || warn "Falló algo de AUR (${APPS_AUR[*]}) -- reinténtalo con: paru -S ${APPS_AUR[*]}"

fi  # ---- fin apps base

# Cada extra se salta si su comando ya existe: en la máquina de origen
# vesktop vino de AUR y los paquetes de los repos chocarían.
# python-onnxruntime-cpu ANTES de piper-tts a propósito -- piper-tts
# depende de un proveedor de python-onnxruntime y, sin resolverlo primero,
# paru pregunta de forma interactiva (cpu/cuda/rocm...).
EXTRAS_PACMAN=()
EXTRAS_AUR=()
want() {  # want <id> <comando> -- marcado y todavía no instalado
    extra "$1" && ! command -v "$2" >/dev/null
}
want brave       brave-origin              && EXTRAS_PACMAN+=(brave-origin-bin)
want shelly      shelly                    && EXTRAS_PACMAN+=(shelly)
want vesktop     vesktop                   && EXTRAS_PACMAN+=(vesktop-bin)
want onlyoffice  onlyoffice-desktopeditors && EXTRAS_PACMAN+=(onlyoffice-bin)
want gimp        gimp                      && EXTRAS_PACMAN+=(gimp)
want obs         obs                       && EXTRAS_PACMAN+=(obs-studio)
want vlc         vlc                       && EXTRAS_PACMAN+=(vlc vlc-plugins-all)
want galculator  galculator                && EXTRAS_PACMAN+=(galculator)
want steam       steam                     && EXTRAS_PACMAN+=(steam)
want openrgb     openrgb                   && EXTRAS_PACMAN+=(openrgb)
if want davinci davinci-resolve; then
    # Pide un proveedor de OpenCL y --noconfirm elegiría el primero de la
    # lista aunque no sea de esta tarjeta: se escoge según la GPU.
    gpus="$(lspci 2>/dev/null | grep -iE 'vga|3d|display' || true)"
    if grep -qi nvidia <<< "$gpus"; then opencl=opencl-nvidia
    elif grep -qiE 'amd|ati' <<< "$gpus"; then opencl=rocm-opencl-runtime
    elif grep -qi intel <<< "$gpus"; then opencl=intel-compute-runtime
    else opencl=opencl-mesa
    fi
    log "DaVinci Resolve: OpenCL con $opencl"
    EXTRAS_PACMAN+=("$opencl" davinci-resolve)
fi
extra audiolibros && EXTRAS_PACMAN+=(python-onnxruntime-cpu) && EXTRAS_AUR+=(piper-tts)
extra millennium  && EXTRAS_AUR+=(millennium-bin)
want zapfast     zapfast                   && EXTRAS_AUR+=(zapfast-bin)
want stremio     stremio                   && EXTRAS_AUR+=(stremio)
want overskride  overskride                && EXTRAS_AUR+=(overskride)
if (( ${#EXTRA_ON[@]} )); then
    stage $W_EXTRAS_PACMAN "Instalando extras"
    if (( ${#EXTRAS_PACMAN[@]} )); then
        pac "${EXTRAS_PACMAN[@]}" \
            || warn "Falló la instalación de ${EXTRAS_PACMAN[*]} -- reinténtalo con: sudo pacman -S ${EXTRAS_PACMAN[*]}"
    fi
    stage $W_EXTRAS_AUR "Instalando extras (AUR)"
    if (( ${#EXTRAS_AUR[@]} )); then
        run paru -S --needed --noconfirm --skipreview "${EXTRAS_AUR[@]}" \
            || warn "Falló algo de AUR (${EXTRAS_AUR[*]}) -- reinténtalo con: paru -S ${EXTRAS_AUR[*]}"
    fi
fi

if extra audiolibros; then
    # Voz en español para Audiolibros (~73 MiB): sin ella bajaría otra al
    # abrir el primer libro. A un .part y renombrada al final para no dejar
    # un archivo truncado si se corta a la mitad.
    VOICES_DIR="$HOME/.local/share/flipfrog/audiobooks/voices"
    VOICE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_ES/sharvard/medium/es_ES-sharvard-medium.onnx"
    stage $W_MODELS "Descargando la voz para audiolibros"
    mkdir -p "$VOICES_DIR"
    for ext in onnx onnx.json; do
        dest="$VOICES_DIR/es_ES-sharvard-medium.$ext"
        [[ -f "$dest" ]] && continue
        LABEL="Descargando $(basename "$dest")"
        if run curl -fsSL -o "$dest.part" "${VOICE_URL%.onnx}.$ext"; then
            mv "$dest.part" "$dest"
        else
            rm -f "$dest.part"
            warn "Falló la descarga de $(basename "$dest") -- Audiolibros bajará otra voz al abrir el primer libro"
        fi
    done
fi

fi  # ---- fin paquetes

stage $W_CONFIG "Copiando la configuración"
if [[ $EXTRAS_ONLY == 0 ]]; then  # ---- configuración (no en ff-extras)
if [[ -n "$KB" ]]; then
    case "$KB" in
        us-intl) kb_layout=us; kb_variant=intl ;;
        *)       kb_layout="$KB"; kb_variant="" ;;
    esac
    printf 'return { layout = "%s", variant = "%s" }\n' "$kb_layout" "$kb_variant" > "$KEYBOARD_FILE"
    changed "$KEYBOARD_FILE" "distribución de teclado"
    log "Teclado: $kb_layout $kb_variant"
fi

# Desde la terminal de texto (sin sesión gráfica) el fondo y dunst no se
# pueden recargar en vivo: el tema queda guardado y se aplica al entrar.
if [[ ! -f "$TARGET/flipfrog/themer/colors.css" ]]; then
    LABEL="Aplicando el tema forest-road"
    run bash "$TARGET/flipfrog/themer/apply-theme.sh" "$TARGET/flipfrog/themer/themes/forest-road.theme" \
        || warn "No se pudo aplicar el tema por defecto -- detalles en $LOG"
    changed "$TARGET/flipfrog/themer/colors.css" "tema activo (forest-road); también recolorea dunst, kitty, GTK, Qt, btop y fastfetch"

    # Apariencia de las apps GTK (botones, listas desplegables): sin esto
    # usan el Adwaita claro de fábrica. Mismo valor en gsettings (lo lee
    # GTK primero) y en settings.ini. Solo en la primera instalación: luego
    # se cambia desde "Personalización" del panel.
    draw 300 "Aplicando el tema oscuro a las apps"
    set_ini() {  # set_ini <archivo> <clave> <valor>
        mkdir -p "$(dirname "$1")"
        [[ -f "$1" ]] || printf '[Settings]\n' > "$1"
        if grep -q "^$2=" "$1"; then
            sed -i "s|^$2=.*|$2=$3|" "$1"
        else
            printf '%s=%s\n' "$2" "$3" >> "$1"
        fi
    }
    for ini in "$TARGET/gtk-3.0/settings.ini" "$TARGET/gtk-4.0/settings.ini"; do
        set_ini "$ini" gtk-theme-name adw-gtk3-dark
        set_ini "$ini" gtk-icon-theme-name Papirus-Dark
        set_ini "$ini" gtk-font-name "Adwaita Sans 11"
        set_ini "$ini" gtk-application-prefer-dark-theme 1
        changed "$ini" "tema GTK oscuro, íconos Papirus-Dark, fuente Adwaita Sans"
    done
    if command -v gsettings >/dev/null; then
        gsettings set org.gnome.desktop.interface gtk-theme adw-gtk3-dark 2>> "$LOG" || true
        gsettings set org.gnome.desktop.interface color-scheme prefer-dark 2>> "$LOG" || true
        gsettings set org.gnome.desktop.interface icon-theme Papirus-Dark 2>> "$LOG" || true
        gsettings set org.gnome.desktop.interface font-name "Adwaita Sans 11" 2>> "$LOG" || true
        changed "gsettings org.gnome.desktop.interface" "gtk-theme, color-scheme, icon-theme, font-name"
    fi
fi

# Ruta completa en el título de Thunar: de ahí saca la carpeta el Ctrl+V que
# pega imágenes (Thunar/scripts/paste-image.sh).
if command -v xfconf-query >/dev/null \
    && xfconf-query -c thunar -p /misc-window-title-style -n -t string -s full-path-with-suffix 2>> "$LOG"; then
    changed "xfconf thunar /misc-window-title-style" "ruta completa en el título (Ctrl+V pega imágenes)"
fi

if [[ ! -f "$TARGET/radicale/config" ]]; then
    draw 500 "Creando la configuración del calendario"
    mkdir -p "$TARGET/radicale" "$HOME/.local/share/radicale/collections"
    cat > "$TARGET/radicale/config" <<'RADICALE_CONFIG'
[server]
hosts = 127.0.0.1:5232

[auth]
type = none

[rights]
type = from_file
file = ~/.config/radicale/rights

[storage]
filesystem_folder = ~/.local/share/radicale/collections
RADICALE_CONFIG
    cat > "$TARGET/radicale/rights" <<'RADICALE_RIGHTS'
[public]
user: .*
collection: .*
permissions: RrWw
RADICALE_RIGHTS
    changed "$TARGET/radicale/config" "calendario local (Radicale, solo en esta PC)"
fi

# Tema de SDDM (flipfrog/sddm/flipfrog). SDDM corre con su propio usuario y
# no lee ~/: sync_sddm.py (lo llama reload.sh en cada cambio de tema) deja
# fondo, colores y textos en /var/lib/flipfrog-sddm, con este usuario como
# dueño, y el theme.conf.user del tema apunta ahí.
if [[ "$(readlink -f /etc/systemd/system/display-manager.service 2>/dev/null)" == *sddm.service ]]; then
    draw 400 "Instalando la pantalla de inicio de sesión"
    if sudo rm -rf /usr/share/sddm/themes/flipfrog \
        && sudo cp -r "$TARGET/flipfrog/sddm/flipfrog" /usr/share/sddm/themes/flipfrog \
        && sudo install -d -m 755 -o "$USER" -g "$(id -gn)" /var/lib/flipfrog-sddm \
        && sudo ln -sf /var/lib/flipfrog-sddm/theme.conf.user /usr/share/sddm/themes/flipfrog/theme.conf.user \
        && sudo mkdir -p /etc/sddm.conf.d \
        && printf '[Theme]\nCurrent=flipfrog\n' | sudo tee /etc/sddm.conf.d/10-flipfrog-theme.conf >/dev/null; then
        changed /usr/share/sddm/themes/flipfrog "tema de la pantalla de inicio de sesión"
        changed /etc/sddm.conf.d/10-flipfrog-theme.conf "activa ese tema"
        changed /var/lib/flipfrog-sddm "fondo y colores del tema para SDDM (dueño: tu usuario)"
        python3 "$TARGET/flipfrog/themer/sync_sddm.py" >> "$LOG" 2>&1 \
            || warn "No se pudieron copiar el fondo y los colores a la pantalla de inicio de sesión"
        # /etc/sddm.conf se lee al final y gana sobre sddm.conf.d.
        if grep -qs '^Current=' /etc/sddm.conf; then
            warn "/etc/sddm.conf elige otro tema de SDDM (línea Current=): bórrala para usar el de flipfrog"
        fi
    else
        warn "No se pudo instalar el tema de la pantalla de inicio de sesión"
    fi
fi

# ff-extras: elegir extras después (fish de CachyOS ya tiene ~/.local/bin
# en el PATH).
mkdir -p "$HOME/.local/bin"
if [[ "$(readlink "$HOME/.local/bin/ff-extras" 2>/dev/null)" != "$TARGET/flipfrog/ff-extras" ]]; then
    ln -sfn "$TARGET/flipfrog/ff-extras" "$HOME/.local/bin/ff-extras"
    changed "$HOME/.local/bin/ff-extras" "comando para instalar extras después"
fi
fi  # ---- fin configuración

if extra tiempojuego; then
    PLAYTIME_CONFIG="$HOME/.local/share/flipfrog/playtime-config.json"
    if python3 "$TARGET/flipfrog/scripts/playtime/playtime_store.py" enable >> "$LOG" 2>&1; then
        changed "$PLAYTIME_CONFIG" "registro del tiempo de juego, prendido"
    else
        warn "No se pudo activar Tiempo de juego -- detalles en $LOG"
    fi
fi

# Accesos a los popups en el lanzador (SUPER+Espacio). Solo si faltan:
# una copia local puede estar oculta o renombrada desde la pestaña
# "Aplicaciones" del panel. Los que piden un extra no instalado se omiten.
APPS_DIR="$HOME/.local/share/applications"
mkdir -p "$APPS_DIR"
for entry in "$TARGET"/flipfrog/desktop/*.desktop; do
    dest="$APPS_DIR/$(basename "$entry")"
    req="$(sed -n 's/^X-Flipfrog-Requires=//p' "$entry")"
    [[ -e "$dest" ]] && continue
    if [[ $req == file:* ]]; then
        [[ -e "$HOME/${req#file:}" ]] || continue
    elif [[ -n "$req" ]]; then
        command -v "$req" >/dev/null || continue
    fi
    draw 800 "Copiando acceso: $(sed -n 's/^Name=//p' "$entry")"
    sed "s|@HOME@|$HOME|g" "$entry" > "$dest"
    added_entries=$(( ${added_entries:-0} + 1 ))
done
(( ${added_entries:-0} )) && changed "$APPS_DIR/custom-*.desktop" "$added_entries accesos a los popups en el lanzador"

if [[ $EXTRAS_ONLY == 0 ]]; then  # ---- bienvenida y fuentes (no en ff-extras)
WELCOME_FILE="$TARGET/flipfrog/scripts/keybinds/welcome.json"
if [[ ! -f "$WELCOME_FILE" ]]; then
    echo '{"show_on_login": true}' > "$WELCOME_FILE"
    changed "$WELCOME_FILE" "abrir la ventana de atajos al iniciar sesión"
fi

stage $W_FONTS "Actualizando las fuentes"
run fc-cache -f || true
fi  # ---- fin bienvenida y fuentes

DONE_W=$TOTAL_W; STAGE_W=0; STAGE_FRAC=0
draw 0 "${GREEN}Listo${RESET}"
break_bar
echo "[${GREEN}$(printf '█%.0s' $(seq 1 30))${RESET}] 100%  ${GREEN}${BOLD}Instalación completa${RESET}"

if [[ ${#WARNINGS[@]} -gt 0 ]]; then
    echo
    echo "${BOLD}${YELLOW}Avisos:${RESET}"
    for w in "${WARNINGS[@]}"; do
        echo "  ${YELLOW}${G_WARN}${RESET} $w"
    done
    echo "  ${DIM}Detalles en $LOG${RESET}"
fi

# Detalle de la instalación: siempre se guarda; verlo es opcional.
DETAIL="$HOME/.cache/flipfrog-install-resumen.txt"
{
    echo "DETALLE DE LA INSTALACIÓN DE FLIPFROG -- $(date '+%Y-%m-%d %H:%M')"
    echo

    new_pkgs="$(comm -13 <(printf '%s\n' "$PKGS_BEFORE" | sort) <(pacman -Q | sort))"
    explicit="$(pacman -Qeq)"
    # Solo los que pidió el instalador (pacman los marca como explícitos);
    # las dependencias son cientos y no se listan.
    requested="" n_req=0
    while read -r name version; do
        [[ -z "$name" ]] && continue
        grep -qx "$name" <<< "$explicit" || continue
        requested+="  $name $version"$'\n'; n_req=$((n_req + 1))
    done <<< "$new_pkgs"
    echo "== Paquetes nuevos ($n_req)"
    if (( n_req )); then printf '%s' "$requested"; else echo "  (ninguno, ya estaban instalados)"; fi
    echo

    echo "== Servicios activados"
    if (( ${#SERVICES[@]} )); then printf '  %s\n' "${SERVICES[@]}"; else echo "  (ninguno nuevo)"; fi
    echo

    echo "== Archivos creados o modificados fuera del repo"
    if (( ${#CHANGED[@]} )); then
        for item in "${CHANGED[@]}"; do
            path="${item%%|*}"
            printf '  %s\n      %s\n' "${path/#$HOME/\~}" "${item#*|}"
        done
    else
        echo "  (ninguno)"
    fi
    echo

    echo "== Configuración copiada a ~/.config (archivos por carpeta)"
    if git -C "$TARGET" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        git -C "$TARGET" ls-files | awk -F/ '{print ($2 == "" ? $1 : $1 "/")}' | sort | uniq -c \
            | awk '{printf "  %-28s %d\n", $2, $1}' || true
    else
        echo "  (no se encontró el repo de git en ~/.config)"
    fi
    echo

    echo "== Respaldo y registro"
    if [[ -n "${FLIPFROG_BACKUP:-}" ]]; then
        echo "  Tu configuración anterior: ${FLIPFROG_BACKUP/#$HOME/\~}"
    else
        echo "  No hubo configuración anterior que respaldar"
    fi
    echo "  Registro completo (salida de pacman y paru): ${LOG/#$HOME/\~}"
    echo "  Este detalle: ${DETAIL/#$HOME/\~}"
} > "$DETAIL" 2>> "$LOG"

if [[ $HAS_TTY == 1 ]]; then
    echo
    ask see_detail "¿Ver el detalle de la instalación? (s/N) "
    if [[ "$see_detail" =~ ^[sSyY] ]]; then
        if command -v less >/dev/null; then
            less -R -P "Detalle de la instalación (flechas para moverte, q para salir)" "$DETAIL" < /dev/tty
        else
            cat "$DETAIL"
        fi
    fi
fi

if [[ $EXTRAS_ONLY == 1 ]]; then
    echo
    echo "${BOLD}Listo:${RESET} ábrelos desde el lanzador (SUPER+Espacio)."
    exit 0
fi

echo
echo "${BOLD}Siguiente paso:${RESET} reinicia la PC."

if [[ $HAS_TTY == 1 ]]; then
    echo
    ask reboot_choice "¿Reiniciar ahora? (S/n) "
    if [[ ! "$reboot_choice" =~ ^[nN] ]]; then
        systemctl reboot
    fi
fi
