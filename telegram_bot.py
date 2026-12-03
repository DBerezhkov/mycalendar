#!/usr/bin/env python3
"""Telegram-бот: любое сообщение боту — задача в «Без даты».

Отдельная user systemd-служба kanban-telegram, как kanban-notify. Long polling (getUpdates),
поэтому не нужен ни внешний адрес, ни HTTPS. Первая строка сообщения — название, остальное —
заметка; в заметку дописывается, от кого задача.

Токен — ~/.config/kanban-quick/telegram_token (или KANBAN_TG_TOKEN), в репозиторий не попадает.
Если есть ~/.config/kanban-quick/telegram_allowed (id пользователей по одному в строке) — задачи
принимаются только от них; без файла — от всех. Адрес и пароль сервера — как у notifier.py.
"""
import json
import os
import sys
import time
import urllib.request

from notifier import Client, CONF, read_conf

TITLE_MAX = 500


def allowed_ids():
    try:
        with open(os.path.join(CONF, "telegram_allowed")) as f:
            return {int(x) for x in f.read().split() if x.strip().lstrip("-").isdigit()}
    except OSError:
        return None  # файла нет — пускаем всех


def sender(u):
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x) or str(u.get("id"))
    return f"{name} (@{u['username']})" if u.get("username") else name


def to_task(text, frm):
    """Текст сообщения → поля задачи без даты (None, если текста нет)."""
    lines = (text or "").strip().splitlines()
    if not lines:
        return None
    title = lines[0].strip()[:TITLE_MAX]
    rest = "\n".join(lines[1:]).strip()
    note = (rest + "\n\n" if rest else "") + f"Из Telegram: {sender(frm)}"
    return {"title": title, "note": note}


class Bot:
    def __init__(self, token):
        self.base = f"https://api.telegram.org/bot{token}/"

    def call(self, method, wait=15, **params):
        req = urllib.request.Request(self.base + method, data=json.dumps(params).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=wait) as r:
            d = json.loads(r.read())
        if not d.get("ok"):
            raise RuntimeError(d)
        return d["result"]

    def reply(self, chat, text):
        try:
            self.call("sendMessage", chat_id=chat, text=text)
        except Exception as e:
            print("reply failed:", e, file=sys.stderr, flush=True)


def handle(bot, client, msg, allow):
    chat, frm = msg["chat"]["id"], msg.get("from", {})
    text = msg.get("text") or msg.get("caption")
    if allow is not None and frm.get("id") not in allow:
        return bot.reply(chat, f"Нет доступа. Ваш id: {frm.get('id')}")
    if text and text.strip() == "/start":
        return bot.reply(chat, "Напишите задачу — она попадёт в «Без даты». "
                               "Первая строка — название, остальное — заметка.")
    task = to_task(text, frm)
    if not task:
        return bot.reply(chat, "Пришлите задачу текстом.")
    client.call("POST", "/api/tasks", task)  # без due — значит «Без даты»
    bot.reply(chat, f"✓ Записал: {task['title']}")


def main():
    token = os.environ.get("KANBAN_TG_TOKEN") or read_conf("telegram_token")
    if not token:
        sys.exit(f"Нет токена: положите его в {os.path.join(CONF, 'telegram_token')}")
    url = os.environ.get("KANBAN_URL") or read_conf("url", "http://localhost:8766")
    bot, client = Bot(token), Client(url, os.environ.get("KANBAN_PASSWORD") or read_conf("password"))
    print(f"Telegram → {url}", flush=True)
    offset = None
    while True:
        try:
            ups = bot.call("getUpdates", wait=60, offset=offset, timeout=50, allowed_updates=["message"])
        except Exception as e:  # нет сети, сон — попробуем позже
            print("poll failed:", e, file=sys.stderr, flush=True)
            time.sleep(10)
            continue
        allow = allowed_ids()
        for u in ups:
            msg = u.get("message")
            if msg:
                try:
                    handle(bot, client, msg, allow)
                except Exception as e:  # сервер задач недоступен — не теряем сообщение
                    print("task failed:", e, file=sys.stderr, flush=True)
                    bot.reply(msg["chat"]["id"], "Не получилось записать, попробую ещё раз через минуту.")
                    time.sleep(60)
                    break
            offset = u["update_id"] + 1


if __name__ == "__main__":
    main()
