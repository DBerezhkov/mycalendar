#!/bin/sh
# Ставит быстрое добавление задач: значок «Задачи: записать» в меню (правый клик → «Добавить на панель»),
# сочетание Ctrl+Alt+Space (Cinnamon) и службу системных уведомлений kanban-notify.
# Адрес сервера: ./install.sh https://tasks.example.com   (без аргумента — оставить как есть)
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
# Ctrl+Alt+Space → окно быстрого добавления (если сочетание уже наше — только обновить)
KB=org.cinnamon.desktop.keybindings
if gsettings list-schemas 2>/dev/null | grep -qx "$KB"; then
  LIST=$(gsettings get $KB custom-list)
  SLOT=""
  for n in $(echo "$LIST" | sed 's/^@as //' | tr -d "[]',"); do
    case "$(gsettings get $KB.custom-keybinding:/org/cinnamon/desktop/keybindings/custom-keybindings/$n/ command)" in
      *kanban-quick*) SLOT=$n ;;
    esac
  done
  if [ -z "$SLOT" ]; then
    i=0
    while echo "$LIST" | grep -q "'custom$i'"; do i=$((i + 1)); done
    SLOT=custom$i
    case "$LIST" in
      *"[]"*) gsettings set $KB custom-list "['$SLOT']" ;;
      *) gsettings set $KB custom-list "$(echo "$LIST" | sed "s/]\$/, '$SLOT']/")" ;;
    esac
  fi
  P=$KB.custom-keybinding:/org/cinnamon/desktop/keybindings/custom-keybindings/$SLOT/
  gsettings set "$P" name "Задачи: записать"
  gsettings set "$P" command "$HOME/.local/bin/kanban-quick"
  gsettings set "$P" binding "['<Primary><Alt>space']"
fi

# Системные уведомления: user-сервис рядом с kanban.service
U="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$U"
ln -sfn "$(cd .. && pwd)/kanban-notify.service" "$U/kanban-notify.service"
systemctl --user daemon-reload
systemctl --user enable --now kanban-notify.service >/dev/null 2>&1 || echo "Не удалось включить kanban-notify — см. systemctl --user status kanban-notify"

# Telegram-бот: только если положен токен ($CONF/telegram_token)
if [ -s "$CONF/telegram_token" ]; then
  ln -sfn "$(cd .. && pwd)/kanban-telegram.service" "$U/kanban-telegram.service"
  systemctl --user daemon-reload
  systemctl --user enable --now kanban-telegram.service >/dev/null 2>&1 || echo "Не удалось включить kanban-telegram — см. systemctl --user status kanban-telegram"
fi

echo "Готово. Адрес: $(cat "$CONF/url" 2>/dev/null || echo http://localhost:8766). Быстрое добавление: Ctrl+Alt+Space"
