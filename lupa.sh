#!/usr/bin/env bash
# Launcher da Lupa — roda o lupa.py com um Python que tenha GTK3 (PyGObject).
#
# Nesta máquina o interpretador é o Python 3.12 (`python3`), que já tem o
# GTK3. Este launcher procura um Python utilizável e executa o lupa.py.
#
# Uso:  ./lupa.sh   (ou ./lupa.sh --monitor 1, --selftest, etc.)
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Typelibs instalados no nível do usuário (sem sudo).
if [ -d "$HOME/.local/share/gir-1.0" ]; then
  export GI_TYPELIB_PATH="$HOME/.local/share/gir-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
fi

for PY in /usr/bin/python3 /usr/bin/python3.12 python3 python3.12; do
  if command -v "$PY" >/dev/null 2>&1 && \
     "$PY" -c "import gi; gi.require_version('Gtk','3.0')" >/dev/null 2>&1; then
    exec "$PY" "$DIR/lupa.py" "$@"
  fi
done

echo "Não encontrei um Python com GTK3 (PyGObject)." >&2
echo "Instale com:  sudo apt install python3-gi gir1.2-gtk-3.0" >&2
exit 2