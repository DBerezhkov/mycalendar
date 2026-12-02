#!/bin/sh
# Ставит значок «Канбан: записать» в меню (дальше — правый клик → «Добавить на панель»).
# Адрес канбана: ./install.sh https://kanban.example.com   (без аргумента — оставить как есть)
set -e
cd "$(dirname "$0")"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/kanban-quick"
mkdir -p ~/.local/bin ~/.local/share/applications ~/.local/share/icons/hicolor/scalable/apps "$CONF"
install -m 755 kanban-quick ~/.local/bin/kanban-quick
sed "s|^Exec=kanban-quick|Exec=$HOME/.local/bin/kanban-quick|" kanban-quick.desktop > ~/.local/share/applications/kanban-quick.desktop
install -m 644 kanban-quick.svg ~/.local/share/icons/hicolor/scalable/apps/kanban-quick.svg
[ -n "$1" ] && printf '%s\n' "${1%/}" > "$CONF/url"
gtk-update-icon-cache -q ~/.local/share/icons/hicolor 2>/dev/null || true
update-desktop-database -q ~/.local/share/applications 2>/dev/null || true
echo "Готово. Адрес: $(cat "$CONF/url" 2>/dev/null || echo http://localhost:8766)"
