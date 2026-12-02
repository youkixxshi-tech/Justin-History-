import asyncio
import datetime
import os
import sqlite3
import threading
import time
import urllib.request
from flask import Flask
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

BOT_TOKEN = os.getenv("BOT_TOKEN", "9270456981:AAH5ax70qJDZqOYszwv7ThU-QLhO7JMUlds")
PORT = int(os.getenv("PORT", "10000"))
APP_URL = (os.getenv("APP_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
DB_PATH = os.getenv("DB_PATH", "orders.db")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer TEXT NOT NULL,
            amount REAL NOT NULL,
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def add_order_db(customer: str, amount: float, note: str = ""):
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO orders (customer, amount, note, created_at) VALUES (?, ?, ?, ?)",
        (customer.strip(), amount, note.strip(), now_str),
    )
    conn.commit()
    order_id = cur.lastrowid
    conn.close()
    return order_id, now_str


def get_customer_orders(customer: str, limit: int = 10):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, customer, amount, note, created_at
        FROM orders
        WHERE LOWER(customer) LIKE LOWER(?)
        ORDER BY id DESC
        LIMIT ?
        """,
        (f"%{customer.strip()}%", limit),
    )
    rows = cur.fetchall()
    conn.close()
    return rows


def get_today_summary():
    today_prefix = datetime.datetime.now().strftime("%Y-%m-%d")
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT COUNT(*), COALESCE(SUM(amount), 0)
        FROM orders
        WHERE created_at LIKE ?
        """,
        (f"{today_prefix}%",),
    )
    count, total = cur.fetchone()
    conn.close()
    return count or 0, total or 0.0


def fmt_num(val: float) -> str:
    return f"{int(val):,}" if float(val).is_integer() else f"{val:,.2f}"


# --- Keep-Alive Web Server + Self-Ping ---
web_app = Flask(__name__)


@web_app.route("/")
@web_app.route("/health")
def home():
    return "Order Log Bot is alive", 200


def run_web_server():
    web_app.run(host="0.0.0.0", port=PORT)


def self_ping_loop(interval_seconds: int = 600):
    if not APP_URL:
        print("APP_URL / RENDER_EXTERNAL_URL not set; relying on external Uptime monitor.")
        return

    ping_url = f"{APP_URL}/health"
    time.sleep(20)
    while True:
        try:
            with urllib.request.urlopen(ping_url, timeout=15) as resp:
                print(f"Self-ping {ping_url} -> {resp.status}")
        except Exception as e:
            print(f"Self-ping failed: {e}")
        time.sleep(interval_seconds)


# --- Telegram Bot Commands ---
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📒 *Order Log Bot Ready!*\n"
        "• `/add 1041044002 600` (သို့ `/add 1041044002 600 86dia`)\n"
        "• `/check 1041044002` — ဝယ်သူမှတ်တမ်း ကြည့်ရန်\n"
        "• `/today` — ဒီနေ့ စုစုပေါင်း ကြည့်ရန်",
        parse_mode="Markdown",
    )


async def add_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    args = context.args or []
    if len(args) < 2:
        await update.message.reply_text(
            "အသုံးပြုပုံ: `/add <customer/id> <amount> [note]`\nဥပမာ: `/add 1041044002 34400`",
            parse_mode="Markdown",
        )
        return

    customer = args[0]
    try:
        amount = float(args[1].replace(",", ""))
    except ValueError:
        await update.message.reply_text("❌ ပမာဏကို ဂဏန်းနဲ့ ထည့်ပါ (ဥပမာ - `600` သို့ `34400`)။", parse_mode="Markdown")
        return

    note = " ".join(args[2:]) if len(args) > 2 else ""
    order_id, now_str = add_order_db(customer, amount, note)
    note_line = f"\nNote: {note}" if note else ""
    await update.message.reply_text(
        f"✅ *Saved #{order_id}*\n"
        f"Customer: `{customer}`\n"
        f"Amount: *{fmt_num(amount)}*{note_line}\n"
        f"Time: `{now_str}`",
        parse_mode="Markdown",
    )


async def check_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    if not context.args:
        await update.message.reply_text("အသုံးပြုပုံ: `/check <customer/id>`", parse_mode="Markdown")
        return

    query = " ".join(context.args)
    rows = get_customer_orders(query)
    if not rows:
        await update.message.reply_text(f"🔍 `{query}` အတွက် မှတ်တမ်း မတွေ့ပါ။", parse_mode="Markdown")
        return

    lines = [f"📋 *History: `{query}`* (နောက်ဆုံး {len(rows)} ခု)"]
    for oid, cust, amt, note, dt in rows:
        note_part = f" ({note})" if note else ""
        lines.append(f"• `#{oid}` | *{fmt_num(amt)}*{note_part} | `{dt}`")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def today_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    count, total = get_today_summary()
    await update.message.reply_text(
        f"📊 *Today Summary*\n"
        f"Orders: *{count}* ခု\n"
        f"Total Amount: *{fmt_num(total)}*",
        parse_mode="Markdown",
    )


def main():
    init_db()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    threading.Thread(target=run_web_server, daemon=True).start()
    threading.Thread(target=self_ping_loop, daemon=True).start()

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("add", add_cmd))
    app.add_handler(CommandHandler("check", check_cmd))
    app.add_handler(CommandHandler("today", today_cmd))

    print("Order Log Bot running...")
    app.run_polling()


if __name__ == "__main__":
    main()
