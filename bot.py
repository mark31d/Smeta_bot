"""
Telegram-бот для сметы на внутренние работы.

Хранит данные в Google Sheets (через веб-приложение Apps Script, см. code.gs
в этой же папке). Позволяет добавлять, удалять и редактировать позиции и
сразу показывает обновлённый список, итог и ссылку на таблицу.

Важно про Telegram: бот не может сам вписать "/delete " в поле ввода —
Telegram не даёт ботам это делать для обычных сообщений. Вместо этого кнопки
"Удалить" и "Изменить" присылают подсказку с ForceReply — клиент Telegram сам
открывает поле ответа, и достаточно написать только номер (без /delete),
это тоже быстро.

Настройка — см. README.md.
"""

import os
import re
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
from telegram import ForceReply, ReplyKeyboardMarkup, Update, BotCommand
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s %(name)s %(levelname)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("smeta-bot")


# ---- Мини HTTP-сервер: нужен, чтобы Render (бесплатный Web Service) видел
# открытый порт, и чтобы было куда стучаться внешнему пингеру (UptimeRobot,
# cron-job.org и т.п.), не давая сервису засыпать от бездействия.
class _PingHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, *args):
        pass  # не засорять логи каждым пингом


def _run_keepalive_server():
    port = int(os.environ.get("PORT", 10000))
    HTTPServer(("0.0.0.0", port), _PingHandler).serve_forever()


# ---- Настройки: заполните своими значениями (см. README.md) ----
BOT_TOKEN = os.environ.get("BOT_TOKEN", "ВСТАВЬТЕ_ТОКЕН_ОТ_BOTFATHER")
SHEET_API_URL = os.environ.get("SHEET_API_URL", "ВСТАВЬТЕ_URL_APPS_SCRIPT_ВЕБ_ПРИЛОЖЕНИЯ")
SHEET_VIEW_URL = os.environ.get("SHEET_VIEW_URL", "ВСТАВЬТЕ_ССЫЛКУ_НА_ТАБЛИЦУ")

# "Название 250 40" / "Название 250,50 3" — последние два числа это цена и кол-во,
# всё, что перед ними — название работы.
ADD_PATTERN = re.compile(r"^(.+?)\s+([\d]+(?:[.,]\d+)?)\s+([\d]+(?:[.,]\d+)?)\s*$")
# "8 плита 100 50" — первое число это номер позиции, дальше как в ADD_PATTERN
EDIT_PATTERN = re.compile(r"^(\d+)\s+(.+?)\s+([\d]+(?:[.,]\d+)?)\s+([\d]+(?:[.,]\d+)?)\s*$")

# ---- Кнопки-ярлыки (горячие клавиши) под полем ввода ----
BTN_START = "▶️ Старт"
BTN_LIST = "📋 Список"
BTN_DELETE = "🗑 Удалить"
BTN_EDIT = "✏️ Изменить"
BTN_TABLE = "📊 Таблица"

MAIN_KEYBOARD = ReplyKeyboardMarkup(
    [[BTN_START, BTN_LIST], [BTN_DELETE, BTN_EDIT], [BTN_TABLE]],
    resize_keyboard=True,
)

DELETE_PROMPT = "Отправьте номер позиции, которую нужно удалить (ответом на это сообщение)."
EDIT_PROMPT = (
    "Отправьте новую строку в формате: <номер> <название> <цена> <кол-во> "
    "(ответом на это сообщение).\nНапример: 8 плита 100 50"
)


def fmt_number(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",")


def fmt_items(data: dict) -> str:
    items = data.get("items", [])
    if not items:
        return "Пока пусто. Добавьте первую позицию, например:\nШтукатурка стен 250 40"
    lines = []
    for i, item in enumerate(items, start=1):
        lines.append(
            f"{i}. {item['name']} — {fmt_number(item['price'])} x {fmt_number(item['qty'])} "
            f"= {fmt_number(item['total'])} грн"
        )
    lines.append("")
    lines.append(f"ИТОГО: {fmt_number(data.get('total', 0))} грн")
    return "\n".join(lines)


async def call_api(method: str, **kwargs) -> dict:
    # follow_redirects=True обязателен: Google Apps Script всегда отвечает
    # через редирект (302) на script.googleusercontent.com
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        if method == "GET":
            resp = await client.get(SHEET_API_URL, params={"action": "list"})
        else:
            resp = await client.post(SHEET_API_URL, json=kwargs)
        resp.raise_for_status()
        return resp.json()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Привет! Чтобы добавить позицию, просто напишите сообщением:\n"
        "<название> <цена за ед.> <кол-во>\n\n"
        "Например:\nШтукатурка стен 250 40\n\n"
        "Команды:\n"
        "/list — показать все позиции и итог\n"
        "/delete <номер> — удалить позицию\n"
        "/edit <номер> <название> <цена> <кол-во> — заменить позицию\n"
        "/table — ссылка на таблицу\n\n"
        "Внизу есть кнопки-ярлыки для того же самого.",
        reply_markup=MAIN_KEYBOARD,
    )


async def add_item(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    match = ADD_PATTERN.match(text)
    if not match:
        await update.message.reply_text(
            "Не понял формат. Напишите так:\nШтукатурка стен 250 40\n"
            "(название, затем цена за ед. и количество через пробел)"
        )
        return

    name = match.group(1).strip()
    price = float(match.group(2).replace(",", "."))
    qty = float(match.group(3).replace(",", "."))

    try:
        data = await call_api("POST", action="add", name=name, price=price, qty=qty)
    except Exception:
        log.exception("Ошибка запроса к таблице")
        await update.message.reply_text(
            "Не получилось записать в таблицу. Проверьте SHEET_API_URL и попробуйте ещё раз."
        )
        return

    if isinstance(data, dict) and data.get("error"):
        await update.message.reply_text(data["error"])
        return

    reply = (
        f"Добавлено: {name} — {fmt_number(price)} x {fmt_number(qty)} = "
        f"{fmt_number(price * qty)} грн\n\n"
        + fmt_items(data)
        + f"\n\nТаблица: {SHEET_VIEW_URL}"
    )
    await update.message.reply_text(reply)


async def list_items(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        data = await call_api("GET")
    except Exception:
        log.exception("Ошибка запроса к таблице")
        await update.message.reply_text(
            "Не получилось прочитать таблицу. Проверьте SHEET_API_URL и попробуйте ещё раз."
        )
        return
    await update.message.reply_text(fmt_items(data) + f"\n\nТаблица: {SHEET_VIEW_URL}")


async def perform_delete(update: Update, index: int):
    try:
        data = await call_api("POST", action="delete", index=index)
    except Exception:
        log.exception("Ошибка запроса к таблице")
        await update.message.reply_text(
            "Не получилось обратиться к таблице. Проверьте SHEET_API_URL и попробуйте ещё раз."
        )
        return
    if isinstance(data, dict) and data.get("error"):
        await update.message.reply_text(data["error"])
        return
    await update.message.reply_text(
        f"Удалено: позиция №{index}.\n\n" + fmt_items(data) + f"\n\nТаблица: {SHEET_VIEW_URL}"
    )


async def delete_item(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /delete <номер> — удаляем сразу
    if context.args:
        try:
            index = int(context.args[0])
        except ValueError:
            await update.message.reply_text("Номер должен быть числом. Например: /delete 2")
            return
        await perform_delete(update, index)
        return

    # /delete без номера (или кнопка) — показываем список и просим номер ответом
    try:
        data = await call_api("GET")
    except Exception:
        log.exception("Ошибка запроса к таблице")
        await update.message.reply_text(
            "Не получилось прочитать таблицу. Проверьте SHEET_API_URL и попробуйте ещё раз."
        )
        return
    await update.message.reply_text(
        fmt_items(data) + "\n\n" + DELETE_PROMPT,
        reply_markup=ForceReply(selective=True, input_field_placeholder="Номер позиции"),
    )


async def perform_edit(update: Update, index: int, name: str, price: float, qty: float):
    try:
        data = await call_api("POST", action="edit", index=index, name=name, price=price, qty=qty)
    except Exception:
        log.exception("Ошибка запроса к таблице")
        await update.message.reply_text(
            "Не получилось обратиться к таблице. Проверьте SHEET_API_URL и попробуйте ещё раз."
        )
        return
    if isinstance(data, dict) and data.get("error"):
        await update.message.reply_text(data["error"])
        return
    await update.message.reply_text(
        f"Изменено: позиция №{index} — {name} {fmt_number(price)} x {fmt_number(qty)}.\n\n"
        + fmt_items(data)
        + f"\n\nТаблица: {SHEET_VIEW_URL}"
    )


async def edit_item(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /edit <номер> <название> <цена> <кол-во> — меняем сразу
    if context.args:
        rest = " ".join(context.args)
        match = EDIT_PATTERN.match(rest)
        if not match:
            await update.message.reply_text(
                "Не понял формат. Напишите так: /edit 8 плита 100 50\n"
                "(номер позиции, затем название, цена за ед. и количество)"
            )
            return
        index = int(match.group(1))
        name = match.group(2).strip()
        price = float(match.group(3).replace(",", "."))
        qty = float(match.group(4).replace(",", "."))
        await perform_edit(update, index, name, price, qty)
        return

    # /edit без аргументов (или кнопка) — показываем список и просим строку ответом
    try:
        data = await call_api("GET")
    except Exception:
        log.exception("Ошибка запроса к таблице")
        await update.message.reply_text(
            "Не получилось прочитать таблицу. Проверьте SHEET_API_URL и попробуйте ещё раз."
        )
        return
    await update.message.reply_text(
        fmt_items(data) + "\n\n" + EDIT_PROMPT,
        reply_markup=ForceReply(selective=True, input_field_placeholder="8 плита 100 50"),
    )


async def table_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"Таблица: {SHEET_VIEW_URL}")


# ---- Обработка нажатий на кнопки-ярлыки (те же действия, что и команды) ----
KEYBOARD_ACTIONS = {
    BTN_START: start,
    BTN_LIST: list_items,
    BTN_DELETE: delete_item,
    BTN_EDIT: edit_item,
    BTN_TABLE: table_link,
}


async def handle_keyboard_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    action = KEYBOARD_ACTIONS.get(update.message.text)
    if action:
        context.args = []  # кнопки всегда открывают без аргументов (список/подсказку)
        await action(update, context)


# ---- Ответы на подсказки ForceReply (после нажатия "Удалить"/"Изменить") ----
async def handle_reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    replied = update.message.reply_to_message
    original = (replied.text if replied else "") or ""
    text = (update.message.text or "").strip()

    if original.endswith(DELETE_PROMPT):
        try:
            index = int(text)
        except ValueError:
            await update.message.reply_text("Номер должен быть числом. Например: 2")
            return
        await perform_delete(update, index)
        return

    if original.endswith(EDIT_PROMPT):
        match = EDIT_PATTERN.match(text)
        if not match:
            await update.message.reply_text(
                "Не понял формат. Напишите так: 8 плита 100 50\n"
                "(номер позиции, затем название, цена за ед. и количество)"
            )
            return
        index = int(match.group(1))
        name = match.group(2).strip()
        price = float(match.group(3).replace(",", "."))
        qty = float(match.group(4).replace(",", "."))
        await perform_edit(update, index, name, price, qty)
        return

    # ответ на что-то другое — на всякий случай пробуем как обычное добавление
    await add_item(update, context)


async def setup_commands(app: Application):
    # список команд, который Telegram показывает по кнопке "/" рядом с полем ввода
    await app.bot.set_my_commands(
        [
            BotCommand("start", "начать работу с ботом"),
            BotCommand("list", "показать все позиции и итог"),
            BotCommand("delete", "удалить позицию по номеру"),
            BotCommand("edit", "заменить позицию по номеру"),
            BotCommand("table", "ссылка на таблицу"),
        ]
    )


def main():
    if "ВСТАВЬТЕ" in BOT_TOKEN or "ВСТАВЬТЕ" in SHEET_API_URL:
        raise SystemExit(
            "Заполните BOT_TOKEN и SHEET_API_URL (переменные окружения или прямо в bot.py). "
            "См. README.md."
        )

    app = ApplicationBuilder().token(BOT_TOKEN).post_init(setup_commands).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", list_items))
    app.add_handler(CommandHandler("delete", delete_item))
    app.add_handler(CommandHandler("edit", edit_item))
    app.add_handler(CommandHandler("table", table_link))
    # ответы на ForceReply-подсказки — должны идти раньше общего обработчика ниже
    app.add_handler(MessageHandler(filters.TEXT & filters.REPLY, handle_reply))
    # кнопки-ярлыки — тоже раньше общего обработчика
    app.add_handler(MessageHandler(
        filters.TEXT & filters.Regex(f"^({'|'.join(re.escape(v) for v in KEYBOARD_ACTIONS)})$"),
        handle_keyboard_button,
    ))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, add_item))

    threading.Thread(target=_run_keepalive_server, daemon=True).start()

    log.info("Бот запущен")
    app.run_polling()


if __name__ == "__main__":
    main()
