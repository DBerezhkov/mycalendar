"""python3 -m unittest test_telegram — сообщение → задача без даты (без сети)."""
import unittest

from telegram_bot import handle, to_task

U = {"id": 7, "first_name": "Павел", "username": "pavel"}


class Fake:
    def __init__(self):
        self.sent, self.posted = [], []

    def reply(self, chat, text):
        self.sent.append(text)

    def call(self, method, path, body=None):
        self.posted.append((method, path, body))


def msg(text):
    return {"chat": {"id": 1}, "from": U, "text": text}


class ToTask(unittest.TestCase):
    def test_title_note_sender(self):
        t = to_task("  Купить лампочку \nE27, тёплая\n", U)
        self.assertEqual(t, {"title": "Купить лампочку", "note": "E27, тёплая\n\nИз Telegram: Павел (@pavel)"})
        self.assertNotIn("due", t)  # без даты

    def test_empty_and_long(self):
        self.assertIsNone(to_task("  \n ", U))
        self.assertIsNone(to_task(None, U))
        self.assertEqual(len(to_task("x" * 900, U)["title"]), 500)


class Handle(unittest.TestCase):
    def test_posts_task(self):
        f = Fake()
        handle(f, f, msg("Позвонить"), None)
        self.assertEqual(f.posted[0][:2], ("POST", "/api/tasks"))
        self.assertEqual(f.posted[0][2]["title"], "Позвонить")
        self.assertIn("Записал", f.sent[0])

    def test_start_and_not_allowed(self):
        f = Fake()
        handle(f, f, msg("/start"), None)
        handle(f, f, msg("Задача"), {99})
        self.assertEqual(f.posted, [])
        self.assertIn("id: 7", f.sent[1])


if __name__ == "__main__":
    unittest.main()
