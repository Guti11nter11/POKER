#!/bin/bash
# PokerTH dentro de una pantalla virtual: un programa de póker de verdad, hecho por otros, para
# comprobar que Farol entiende una mesa que no ha visto nunca. No se usa para entrenar.
#
#   sudo apt-get install -y pokerth xvfb xdotool imagemagick
#   ./pokerth.sh start            pantalla virtual y partida local contra el ordenador
#   ./pokerth.sh shot foto.png    guarda lo que se ve
#   ./pokerth.sh do call          fold | call (pasa o iguala) | raise | allin
#   ./pokerth.sh play 40 carpeta  juega solo 40 pulsaciones y guarda capturas numeradas
#   ./pokerth.sh stop             cierra solo lo que abrió este script
#
# Se puede cambiar con variables: PTH_IDIOMA=es, PTH_MESA=danuxi1, PTH_BARAJA=default4c,
# PTH_JUGADORES=6, PTH_FICHAS=5000, PTH_VELOCIDAD=8, PTH_PANTALLA=77, PTH_TAMANO=1280x800, PTH_DIR.
set -u

DIR=${PTH_DIR:-${TMPDIR:-/tmp}/farol-pokerth}
SCREEN=${PTH_PANTALLA:-77}
SIZE=${PTH_TAMANO:-1280x800}
GAME=$(command -v pokerth || echo /usr/games/pokerth)
SHARE=/usr/share/games/pokerth/gfx
CONFIG=$DIR/home/.pokerth/config.xml
export DISPLAY=:$SCREEN

running() { [ -s "$DIR/$1.pid" ] && kill -0 "$(cat "$DIR/$1.pid")" 2>/dev/null; }

launch() { # nombre orden...
  local name=$1
  shift
  HOME=$DIR/home nohup "$@" >"$DIR/$name.log" 2>&1 &
  echo $! >"$DIR/$name.pid"
}

close() { # nombre
  running "$1" || return 0
  local pid
  pid=$(cat "$DIR/$1.pid")
  kill "$pid" 2>/dev/null
  for _ in 1 2 3 4 5 6; do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
  # PokerTH a veces ignora el aviso mientras reparte.
  kill -9 "$pid" 2>/dev/null
  rm -f "$DIR/$1.pid"
}

option() { sed -i -E "s#(<$1 value=\")[^\"]*#\1$2#" "$CONFIG"; }

window() { xdotool search --onlyvisible --name "$1" 2>/dev/null | tail -1; }

start() {
  mkdir -p "$DIR/home"
  if ! running xvfb; then
    launch xvfb Xvfb ":$SCREEN" -screen 0 "${SIZE}x24" -nolisten tcp
    sleep 1.5
  fi
  close pokerth
  if [ ! -s "$CONFIG" ]; then
    # La primera vez escribe su configuración de fábrica; luego se retoca.
    launch pokerth "$GAME"
    for _ in $(seq 20); do [ -s "$CONFIG" ] && break; sleep 0.5; done
    sleep 1
    close pokerth
  fi
  option Language "${PTH_IDIOMA:-C}"
  option NumberOfPlayers "${PTH_JUGADORES:-6}"
  option StartCash "${PTH_FICHAS:-5000}"
  option GameSpeed "${PTH_VELOCIDAD:-8}"
  option ShowGameSettingsDialogOnNewGame 0
  option DisableSplashScreenOnStartup 1
  option AccidentallyCallBlocker 0
  option PlaySoundEffects 0
  option GameTableWidthSave "${SIZE%x*}"
  option GameTableHeightSave "${SIZE#*x}"
  local table=${PTH_MESA:-default} deck=${PTH_BARAJA:-default}
  option CurrentGameTableStyle "$SHARE/gui/table/$table/${table}tablestyle.xml"
  option CurrentCardDeckStyle "$SHARE/cards/$deck/${deck}deckstyle.xml"
  launch pokerth "$GAME"
  for _ in $(seq 40); do [ -n "$(window '^PokerTH')" ] && break; sleep 0.5; done
  sleep 1.5
  # «Partida local» es la primera entrada del menú.
  xdotool mousemove 225 92 click 1
  for _ in $(seq 20); do [ -n "$(window 'Texas')" ] && break; sleep 0.5; done
  sleep 1
  # El ratón, fuera de la mesa: si no, sale en las capturas y resalta botones.
  xdotool mousemove 0 0
  xdotool windowfocus "$(window 'Texas')" 2>/dev/null
  echo "PokerTH en la pantalla $DISPLAY"
}

press() {
  case $1 in
    fold) xdotool key F1 ;;
    call | check) xdotool key F2 ;;
    raise | bet) xdotool key F3 ;;
    allin) xdotool key F4 ;;
    *) echo "No conozco «$1»" >&2; return 1 ;;
  esac
}

shot() { import -silent -window root "$1"; }

play() {
  local turns=$1 out=$2 k r
  mkdir -p "$out"
  for k in $(seq -f %04g "$turns"); do
    shot "$out/$k.png"
    r=$((RANDOM % 20))
    # De vez en cuando sube o se retira, para que aparezcan mesas distintas.
    if [ $r -eq 0 ]; then press fold; elif [ $r -le 2 ]; then press raise; else press call; fi
    sleep "0.$((RANDOM % 9))"
    sleep 1
  done
}

case ${1:-} in
  start) start ;;
  shot) shot "$2" ;;
  do) press "$2" ;;
  play) play "$2" "$3" ;;
  stop) close pokerth; close xvfb ;;
  *) sed -n '2,15p' "$0"; exit 1 ;;
esac
