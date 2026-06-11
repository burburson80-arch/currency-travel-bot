import re
import sys
from dataclasses import dataclass, field

import telebot
from telebot import types

import database as db
from config import ACCESS_KEY, TELEGRAM_BOT_TOKEN
from countries import country_display_name, resolve_currency
from current_api import ExchangeRateError, convert_amount, get_exchange_rate

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN, parse_mode="HTML")

# --- Состояния диалога ---
STATE_IDLE = "idle"
STATE_NEW_FROM = "new_from"
STATE_NEW_TO = "new_to"
STATE_CONFIRM_RATE = "confirm_rate"
STATE_MANUAL_RATE = "manual_rate"
STATE_INITIAL_AMOUNT = "initial_amount"
STATE_SET_RATE = "set_rate"
STATE_SELECT_TRIP = "select_trip"
STATE_PENDING_EXPENSE = "pending_expense"

# Тексты кнопок главного меню (Reply Keyboard)
BTN_NEW_TRIP = "✈️ Создать новое путешествие"
BTN_MY_TRIPS = "🗺 Мои путешествия"
BTN_BALANCE = "💰 Баланс"
BTN_HISTORY = "📋 История расходов"
BTN_SET_RATE = "📈 Изменить курс"
BTN_MAIN_MENU = "📌 Главное меню"
BTN_YES = "✅ Да"
BTN_NO = "❌ Нет"
BTN_EXPENSE_YES = "✅ Учесть как расход"
BTN_EXPENSE_NO = "❌ Не учитывать"

MENU_BUTTONS = {
    BTN_NEW_TRIP,
    BTN_MY_TRIPS,
    BTN_BALANCE,
    BTN_HISTORY,
    BTN_SET_RATE,
    BTN_MAIN_MENU,
}


@dataclass
class UserSession:
    state: str = STATE_IDLE
    draft: dict = field(default_factory=dict)
    pending_expense: dict | None = None


sessions: dict[int, UserSession] = {}


def get_session(user_id: int) -> UserSession:
    if user_id not in sessions:
        sessions[user_id] = UserSession()
    return sessions[user_id]


def reset_session(user_id: int) -> None:
    sessions[user_id] = UserSession()


# --- Форматирование ---

def fmt_amount(value: float) -> str:
    if abs(value - round(value)) < 0.01:
        return f"{round(value):,}".replace(",", " ")
    return f"{value:,.2f}".replace(",", " ")


def format_balance(trip: db.Trip) -> str:
    return (
        f"Остаток: <b>{fmt_amount(trip.balance_dest)} {trip.dest_currency}</b> = "
        f"<b>{fmt_amount(trip.balance_home)} {trip.home_currency}</b>"
    )


def format_trip_info(trip: db.Trip) -> str:
    home_per_dest = 1 / trip.rate_dest_per_home if trip.rate_dest_per_home else 0
    return (
        f"🧳 <b>{trip.name}</b>\n"
        f"Маршрут: {trip.from_country} → {trip.to_country}\n"
        f"Валюты: {trip.home_currency} → {trip.dest_currency}\n"
        f"Курс: 1 {trip.dest_currency} = {fmt_amount(home_per_dest)} {trip.home_currency}\n"
        f"{format_balance(trip)}"
    )


# --- Клавиатуры (Reply Keyboard — кнопки внизу чата) ---

def main_menu_keyboard() -> types.ReplyKeyboardMarkup:
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, is_persistent=True)
    kb.row(types.KeyboardButton(BTN_NEW_TRIP))
    kb.row(types.KeyboardButton(BTN_MY_TRIPS))
    kb.row(types.KeyboardButton(BTN_BALANCE), types.KeyboardButton(BTN_HISTORY))
    kb.row(types.KeyboardButton(BTN_SET_RATE))
    return kb


def yes_no_keyboard() -> types.ReplyKeyboardMarkup:
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=False)
    kb.row(types.KeyboardButton(BTN_YES), types.KeyboardButton(BTN_NO))
    kb.row(types.KeyboardButton(BTN_MAIN_MENU))
    return kb


def expense_confirm_keyboard() -> types.ReplyKeyboardMarkup:
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=False)
    kb.row(types.KeyboardButton(BTN_EXPENSE_YES), types.KeyboardButton(BTN_EXPENSE_NO))
    kb.row(types.KeyboardButton(BTN_MAIN_MENU))
    return kb


def trips_keyboard(trips: list[db.Trip], active_id: int | None) -> types.ReplyKeyboardMarkup:
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=False)
    for trip in trips:
        marker = "✅ " if trip.id == active_id else ""
        kb.row(types.KeyboardButton(f"{marker}{trip.name}"))
    kb.row(types.KeyboardButton(BTN_MAIN_MENU))
    return kb


def survey_keyboard() -> types.ReplyKeyboardMarkup:
    """Клавиатура во время пошагового опроса — можно вернуться в меню."""
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=False)
    kb.row(types.KeyboardButton(BTN_MAIN_MENU))
    return kb


def welcome_text() -> str:
    return (
        "👋 Привет! Я — <b>кошелёк путешественника</b>.\n\n"
        "Помогу отслеживать расходы в валюте страны пребывания "
        "и показывать остаток в двух валютах одновременно.\n\n"
        "Используйте кнопки меню внизу экрана 👇"
    )


def show_main_menu(chat_id: int, text: str = "📌 Главное меню:") -> None:
    bot.send_message(chat_id, text, reply_markup=main_menu_keyboard())


def handle_main_menu_button(message: telebot.types.Message) -> bool:
    """Обработка нажатий кнопок меню. Возвращает True, если кнопка распознана."""
    text = (message.text or "").strip()
    user_id = message.from_user.id
    chat_id = message.chat.id

    if text == BTN_MAIN_MENU:
        reset_session(user_id)
        show_main_menu(chat_id)
        return True
    if text == BTN_NEW_TRIP:
        start_new_trip(chat_id, user_id)
        return True

    reset_session(user_id)
    if text == BTN_MY_TRIPS:
        show_trips(chat_id, user_id)
    elif text == BTN_BALANCE:
        show_balance(chat_id, user_id)
    elif text == BTN_HISTORY:
        show_history(chat_id, user_id)
    elif text == BTN_SET_RATE:
        start_set_rate(chat_id, user_id)
    else:
        return False
    return True


# --- Валидация ---

def parse_number(text: str) -> float | None:
    cleaned = text.strip().replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"-?\d+(\.\d+)?", cleaned):
        return None
    value = float(cleaned)
    if value < 0:
        return None
    return value


# --- Создание путешествия ---

def start_new_trip(chat_id: int, user_id: int) -> None:
    reset_session(user_id)
    session = get_session(user_id)
    session.state = STATE_NEW_FROM
    bot.send_message(
        chat_id,
        "🌍 <b>Новое путешествие</b> — шаг 1 из 4\n\n"
        "Введите <b>страну отправления</b> (откуда выезжаете).\n"
        "Например: <i>Россия</i> или <i>RUB</i>",
        reply_markup=survey_keyboard(),
    )


def handle_new_from(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    currency = resolve_currency(message.text or "")
    if not currency:
        bot.reply_to(
            message,
            "😕 Не удалось определить валюту по этой стране.\n"
            "Попробуйте другое название или введите код валюты (например, <i>RUB</i>).",
        )
        return

    session = get_session(user_id)
    session.draft = {
        "from_country": country_display_name(message.text or ""),
        "home_currency": currency,
    }
    session.state = STATE_NEW_TO
    bot.reply_to(
        message,
        f"✅ Страна отправления: <b>{session.draft['from_country']}</b> "
        f"({currency})\n\n"
        "🌍 Шаг 2 из 4 — введите <b>страну назначения</b>.\n"
        "Например: <i>Китай</i> или <i>CNY</i>",
        reply_markup=survey_keyboard(),
    )


def handle_new_to(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    session = get_session(user_id)
    currency = resolve_currency(message.text or "")

    if not currency:
        bot.reply_to(
            message,
            "😕 Не удалось определить валюту по этой стране.\n"
            "Попробуйте другое название или введите код валюты.",
        )
        return

    home = session.draft.get("home_currency")
    if currency == home:
        bot.reply_to(
            message,
            "Валюты отправления и назначения совпадают. "
            "Укажите другую страну назначения.",
        )
        return

    session.draft["to_country"] = country_display_name(message.text or "")
    session.draft["dest_currency"] = currency

    try:
        rate_dest_per_home = get_exchange_rate(home, currency)
    except ExchangeRateError as exc:
        bot.reply_to(message, f"⚠️ {exc}")
        return

    home_per_dest = 1 / rate_dest_per_home
    session.draft["rate_dest_per_home"] = rate_dest_per_home
    session.state = STATE_CONFIRM_RATE

    bot.send_message(
        message.chat.id,
        f"💱 Шаг 3 из 4 — курс от <b>api.exchangerate.host</b>:\n\n"
        f"1 {currency} = <b>{fmt_amount(home_per_dest)}</b> {home}\n"
        f"1 {home} = <b>{fmt_amount(rate_dest_per_home)}</b> {currency}\n\n"
        "Подходит этот курс? Нажмите кнопку ниже 👇",
        reply_markup=yes_no_keyboard(),
    )


def handle_confirm_rate_no(chat_id: int, user_id: int) -> None:
    session = get_session(user_id)
    session.state = STATE_MANUAL_RATE
    dest = session.draft.get("dest_currency", "")
    home = session.draft.get("home_currency", "")
    bot.send_message(
        chat_id,
        f"✏️ Введите свой курс вручную:\n"
        f"<b>сколько {home} за 1 {dest}</b>\n"
        f"(как в обменнике, например: <i>12.8</i>)",
        reply_markup=survey_keyboard(),
    )


def handle_manual_rate(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    rate = parse_number(message.text or "")
    session = get_session(user_id)

    if rate is None or rate <= 0:
        bot.reply_to(message, "Введите положительное число — курс обмена.")
        return

    dest = session.draft["dest_currency"]
    home = session.draft["home_currency"]
    session.draft["rate_dest_per_home"] = 1 / rate
    session.state = STATE_INITIAL_AMOUNT

    bot.reply_to(
        message,
        f"✅ Курс сохранён: 1 {dest} = {fmt_amount(rate)} {home}\n\n"
        f"🌍 Шаг 4 из 4 — введите <b>начальную сумму</b> в {home} "
        f"(сколько денег берёте с собой):",
        reply_markup=survey_keyboard(),
    )


def handle_confirm_rate_yes(chat_id: int, user_id: int) -> None:
    session = get_session(user_id)
    session.state = STATE_INITIAL_AMOUNT
    home = session.draft["home_currency"]
    bot.send_message(
        chat_id,
        f"🌍 Шаг 4 из 4 — введите <b>начальную сумму</b> в {home} "
        f"(сколько денег берёте с собой):",
        reply_markup=survey_keyboard(),
    )


def handle_initial_amount(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    amount = parse_number(message.text or "")
    if amount is None or amount <= 0:
        bot.reply_to(message, "Введите положительное число — начальную сумму.")
        return

    session = get_session(user_id)
    draft = session.draft
    home = draft["home_currency"]
    dest = draft["dest_currency"]
    rate = draft["rate_dest_per_home"]

    try:
        balance_dest = convert_amount(amount, home, dest)
    except ExchangeRateError as exc:
        bot.reply_to(message, f"⚠️ {exc}")
        return

    trip_name = draft["to_country"]
    trip = db.create_trip(
        user_id=user_id,
        name=trip_name,
        from_country=draft["from_country"],
        to_country=draft["to_country"],
        home_currency=home,
        dest_currency=dest,
        rate_dest_per_home=rate,
        balance_home=amount,
        balance_dest=balance_dest,
    )
    reset_session(user_id)

    bot.send_message(
        message.chat.id,
        f"🎉 Путешествие «<b>{trip.name}</b>» создано!\n\n"
        f"Стартовый баланс:\n"
        f"<b>{fmt_amount(amount)} {home}</b> = "
        f"<b>{fmt_amount(balance_dest)} {dest}</b>\n\n"
        f"{format_balance(trip)}\n\n"
        "Теперь отправляйте суммы расходов числом — например, <i>100</i>.\n"
        "Или используйте меню:",
        reply_markup=main_menu_keyboard(),
    )


# --- Расходы ---

def handle_expense_number(message: telebot.types.Message, trip: db.Trip) -> None:
    user_id = message.from_user.id
    amount_dest = parse_number(message.text or "")
    if amount_dest is None:
        bot.reply_to(
            message,
            "Не похоже на число. Отправьте сумму расхода, например: <i>250</i>",
        )
        return

    if amount_dest == 0:
        bot.reply_to(message, "Сумма должна быть больше нуля.")
        return

    amount_home = amount_dest / trip.rate_dest_per_home if trip.rate_dest_per_home else 0

    session = get_session(user_id)
    session.pending_expense = {
        "trip_id": trip.id,
        "amount_dest": amount_dest,
        "amount_home": amount_home,
    }
    session.state = STATE_PENDING_EXPENSE

    bot.send_message(
        message.chat.id,
        f"💸 <b>{fmt_amount(amount_dest)} {trip.dest_currency}</b> = "
        f"<b>{fmt_amount(amount_home)} {trip.home_currency}</b>\n\n"
        "Учесть как расход? Нажмите кнопку ниже 👇",
        reply_markup=expense_confirm_keyboard(),
    )


def confirm_expense(chat_id: int, user_id: int) -> None:
    session = get_session(user_id)
    pending = session.pending_expense
    if not pending:
        bot.send_message(chat_id, "Нет ожидающего расхода.")
        return

    trip = db.get_trip(pending["trip_id"])
    if not trip:
        session.pending_expense = None
        bot.send_message(chat_id, "Путешествие не найдено.")
        return

    amount_dest = pending["amount_dest"]
    amount_home = pending["amount_home"]

    new_dest = trip.balance_dest - amount_dest
    new_home = trip.balance_home - amount_home
    db.update_trip_balances(trip.id, new_home, new_dest)
    db.add_expense(trip.id, amount_dest, amount_home)
    session.pending_expense = None
    session.state = STATE_IDLE

    trip = db.get_trip(trip.id)
    bot.send_message(
        chat_id,
        f"✅ Расход учтён.\n\n{format_balance(trip)}",
        reply_markup=main_menu_keyboard(),
    )


def cancel_expense(chat_id: int, user_id: int) -> None:
    session = get_session(user_id)
    session.pending_expense = None
    session.state = STATE_IDLE
    bot.send_message(
        chat_id,
        "Расход не учтён. Отправьте другую сумму или выберите действие в меню.",
        reply_markup=main_menu_keyboard(),
    )


# --- Разделы меню ---

def show_balance(chat_id: int, user_id: int) -> None:
    trip = db.get_active_trip(user_id)
    if not trip:
        bot.send_message(
            chat_id,
            "У вас нет активного путешествия. Создайте новое!",
            reply_markup=main_menu_keyboard(),
        )
        return
    bot.send_message(
        chat_id,
        format_trip_info(trip),
        reply_markup=main_menu_keyboard(),
    )


def show_history(chat_id: int, user_id: int) -> None:
    trip = db.get_active_trip(user_id)
    if not trip:
        bot.send_message(
            chat_id,
            "У вас нет активного путешествия.",
            reply_markup=main_menu_keyboard(),
        )
        return

    expenses = db.get_trip_expenses(trip.id)
    if not expenses:
        bot.send_message(
            chat_id,
            f"📋 История расходов «{trip.name}» пуста.",
            reply_markup=main_menu_keyboard(),
        )
        return

    lines = [f"📋 <b>История расходов — {trip.name}</b>\n"]
    for exp in expenses:
        lines.append(
            f"• {exp.created_at}: "
            f"<b>{fmt_amount(exp.amount_dest)} {trip.dest_currency}</b> = "
            f"{fmt_amount(exp.amount_home)} {trip.home_currency}"
        )
    lines.append(f"\n{format_balance(trip)}")
    bot.send_message(chat_id, "\n".join(lines), reply_markup=main_menu_keyboard())


def show_trips(chat_id: int, user_id: int) -> None:
    trips = db.get_user_trips(user_id)
    if not trips:
        bot.send_message(
            chat_id,
            "У вас пока нет путешествий. Создайте первое!",
            reply_markup=main_menu_keyboard(),
        )
        return

    active_id = db.get_active_trip_id(user_id)
    session = get_session(user_id)
    session.state = STATE_SELECT_TRIP
    session.draft["trip_choices"] = {
        trip.name: trip.id for trip in trips
    }
    text = "🗺 <b>Мои путешествия</b>\n\nВыберите путешествие кнопкой ниже 👇"
    bot.send_message(
        chat_id,
        text,
        reply_markup=trips_keyboard(trips, active_id),
    )


def handle_trip_selection(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    session = get_session(user_id)
    text = (message.text or "").strip().removeprefix("✅ ").strip()
    trip_id = session.draft.get("trip_choices", {}).get(text)

    if trip_id is None:
        trips = db.get_user_trips(user_id)
        for trip in trips:
            if trip.name == text:
                trip_id = trip.id
                break

    if trip_id is None:
        bot.reply_to(
            message,
            "Выберите путешествие из списка кнопок или нажмите «Главное меню».",
            reply_markup=main_menu_keyboard(),
        )
        return

    trip = db.get_trip(trip_id)
    if not trip or trip.user_id != user_id:
        bot.reply_to(message, "Путешествие не найдено.", reply_markup=main_menu_keyboard())
        return

    db.set_active_trip(user_id, trip_id)
    reset_session(user_id)
    bot.send_message(
        message.chat.id,
        f"✅ Активно: <b>{trip.name}</b>\n\n{format_trip_info(trip)}",
        reply_markup=main_menu_keyboard(),
    )


def start_set_rate(chat_id: int, user_id: int) -> None:
    trip = db.get_active_trip(user_id)
    if not trip:
        bot.send_message(
            chat_id,
            "Сначала создайте или выберите путешествие.",
            reply_markup=main_menu_keyboard(),
        )
        return

    session = get_session(user_id)
    session.state = STATE_SET_RATE
    home_per_dest = 1 / trip.rate_dest_per_home
    bot.send_message(
        chat_id,
        f"📈 <b>Изменить курс</b> — {trip.name}\n\n"
        f"Текущий курс: 1 {trip.dest_currency} = "
        f"{fmt_amount(home_per_dest)} {trip.home_currency}\n\n"
        f"Введите новый курс: <b>сколько {trip.home_currency} за 1 {trip.dest_currency}</b>",
        reply_markup=survey_keyboard(),
    )


def handle_set_rate(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    trip = db.get_active_trip(user_id)
    if not trip:
        reset_session(user_id)
        bot.reply_to(message, "Активное путешествие не найдено.")
        return

    rate = parse_number(message.text or "")
    if rate is None or rate <= 0:
        bot.reply_to(message, "Введите положительное число — новый курс.")
        return

    db.update_trip_rate(trip.id, 1 / rate)
    trip = db.get_trip(trip.id)
    reset_session(user_id)

    bot.send_message(
        message.chat.id,
        f"✅ Курс обновлён: 1 {trip.dest_currency} = {fmt_amount(rate)} {trip.home_currency}\n\n"
        f"{format_balance(trip)}",
        reply_markup=main_menu_keyboard(),
    )


# --- Обработчики команд ---

@bot.message_handler(commands=["start"])
def cmd_start(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    db.ensure_user(user_id)
    reset_session(user_id)
    bot.send_message(
        message.chat.id,
        welcome_text(),
        reply_markup=main_menu_keyboard(),
    )


@bot.message_handler(commands=["newtrip"])
def cmd_newtrip(message: telebot.types.Message) -> None:
    db.ensure_user(message.from_user.id)
    start_new_trip(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["switch"])
def cmd_switch(message: telebot.types.Message) -> None:
    db.ensure_user(message.from_user.id)
    show_trips(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["balance"])
def cmd_balance(message: telebot.types.Message) -> None:
    db.ensure_user(message.from_user.id)
    show_balance(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["history"])
def cmd_history(message: telebot.types.Message) -> None:
    db.ensure_user(message.from_user.id)
    show_history(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["setrate"])
def cmd_setrate(message: telebot.types.Message) -> None:
    db.ensure_user(message.from_user.id)
    start_set_rate(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["menu"])
def cmd_menu(message: telebot.types.Message) -> None:
    reset_session(message.from_user.id)
    show_main_menu(message.chat.id)


# --- Текстовые сообщения ---

@bot.message_handler(func=lambda m: True, content_types=["text"])
def on_text(message: telebot.types.Message) -> None:
    if message.text and message.text.startswith("/"):
        return

    user_id = message.from_user.id
    db.ensure_user(user_id)
    session = get_session(user_id)
    text = (message.text or "").strip()
    state = session.state

    if text in MENU_BUTTONS:
        handle_main_menu_button(message)
        return

    if state == STATE_CONFIRM_RATE:
        if text == BTN_YES:
            handle_confirm_rate_yes(message.chat.id, user_id)
        elif text == BTN_NO:
            handle_confirm_rate_no(message.chat.id, user_id)
        else:
            bot.reply_to(
                message,
                "Нажмите «✅ Да» или «❌ Нет», подходит ли курс.",
                reply_markup=yes_no_keyboard(),
            )
        return

    if state == STATE_PENDING_EXPENSE:
        if text == BTN_EXPENSE_YES:
            confirm_expense(message.chat.id, user_id)
        elif text == BTN_EXPENSE_NO:
            cancel_expense(message.chat.id, user_id)
        else:
            bot.reply_to(
                message,
                "Нажмите кнопку «Учесть как расход» или «Не учитывать».",
                reply_markup=expense_confirm_keyboard(),
            )
        return

    if state == STATE_SELECT_TRIP:
        handle_trip_selection(message)
        return

    if state == STATE_NEW_FROM:
        handle_new_from(message)
    elif state == STATE_NEW_TO:
        handle_new_to(message)
    elif state == STATE_MANUAL_RATE:
        handle_manual_rate(message)
    elif state == STATE_INITIAL_AMOUNT:
        handle_initial_amount(message)
    elif state == STATE_SET_RATE:
        handle_set_rate(message)
    else:
        trip = db.get_active_trip(user_id)
        if trip and parse_number(text) is not None:
            handle_expense_number(message, trip)
        else:
            bot.reply_to(
                message,
                "Не понял сообщение. Отправьте сумму числом или выберите пункт меню 👇",
                reply_markup=main_menu_keyboard(),
            )


def validate_config() -> None:
    errors = []
    if not TELEGRAM_BOT_TOKEN:
        errors.append("TELEGRAM_BOT_TOKEN не задан в .env")
    if not ACCESS_KEY:
        errors.append("ACCESS_KEY не задан в .env")
    if errors:
        print("Ошибка конфигурации:")
        for err in errors:
            print(f"  - {err}")
        print("\nСкопируйте env.example в .env и заполните переменные.")
        sys.exit(1)


def main() -> None:
    validate_config()
    db.init_db()
    print("Бот запущен. Ожидание сообщений...")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)


if __name__ == "__main__":
    main()
