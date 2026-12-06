# -*- coding: utf-8 -*-
import os, threading, logging, time, random, sqlite3, hashlib, asyncio, socket
import requests
import concurrent.futures
from datetime import datetime, timedelta
from flask import Flask
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice
from telegram.ext import (ApplicationBuilder, CommandHandler, MessageHandler,
                          filters, CallbackQueryHandler, ContextTypes,
                          PreCheckoutQueryHandler)
from telegram.constants import ParseMode

# ==================== КОНФИГ ====================
TOKEN = os.environ.get("TELEGRAM_TOKEN") or "ВСТАВЬ_ТОКЕН"
DEV_PASSWORD = "K7X9M2P5R8Q4W6N3T1Y7L8C9V2B5D0E3"
BASE_DIR = os.path.dirname(os.path.abspath(__file__)) or os.getcwd()
DB_NAME = os.path.join(BASE_DIR, "helper_bot.db")

app = Flask(__name__)
@app.route('/')
def home(): return "OSINT Pro Engine"
@app.route('/health')
def health(): return "OK", 200

logging.basicConfig(format='%(asctime)s - %(levelname)s - %(message)s', level=logging.INFO, handlers=[logging.StreamHandler()])
logger = logging.getLogger(__name__)

# ==================== БАЗА ДАННЫХ ====================
class Database:
    def __init__(self): self.init_db()
    def get_connection(self): return sqlite3.connect(DB_NAME)

    def init_db(self):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('''CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, last_name TEXT,
            language TEXT DEFAULT 'ru', theme TEXT DEFAULT 'hacker',
            is_dev INTEGER DEFAULT 0, is_vip INTEGER DEFAULT 0, vip_until TEXT,
            is_banned INTEGER DEFAULT 0, requests_balance INTEGER DEFAULT 5,
            registered_at TIMESTAMP, last_active TIMESTAMP
        )''')
        conn.commit(); conn.close()

    def add_user(self, uid, uname, fname, lname, lang='ru'):
        conn = self.get_connection(); cur = conn.cursor(); now = datetime.now()
        cur.execute('INSERT OR IGNORE INTO users (user_id, username, first_name, last_name, language, registered_at, last_active) VALUES (?,?,?,?,?,?,?)',
                    (uid, uname, fname, lname, lang, now, now))
        cur.execute('UPDATE users SET last_active=? WHERE user_id=?', (now, uid))
        conn.commit(); conn.close()

    def get_user_info(self, uid):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('SELECT requests_balance, is_vip, is_dev FROM users WHERE user_id=?', (uid,))
        r = cur.fetchone(); conn.close()
        return r if r else (5, 0, 0)

    def get_requests_balance(self, uid):
        return self.get_user_info(uid)[0]

    def add_requests(self, uid, cnt):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('UPDATE users SET requests_balance=requests_balance+? WHERE user_id=?', (cnt, uid))
        conn.commit(); conn.close()

    def spend_request(self, uid):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('UPDATE users SET requests_balance=requests_balance-1 WHERE user_id=?', (uid,))
        conn.commit(); conn.close()

    def is_vip(self, uid):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('SELECT is_vip, vip_until FROM users WHERE user_id=?', (uid,))
        r = cur.fetchone(); conn.close()
        if r and r[0] == 1:
            if r[1] and datetime.strptime(r[1], '%Y-%m-%d %H:%M:%S') > datetime.now(): return True
            self.set_vip(uid, 0)
        return False

    def set_vip(self, uid, status, until=None):
        conn = self.get_connection(); cur = conn.cursor()
        if until: cur.execute('UPDATE users SET is_vip=?, vip_until=? WHERE user_id=?', (status, until, uid))
        else: cur.execute('UPDATE users SET is_vip=?, vip_until=NULL WHERE user_id=?', (status, uid))
        conn.commit(); conn.close()

    def get_language(self, uid):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('SELECT language FROM users WHERE user_id=?', (uid,))
        r = cur.fetchone(); conn.close(); return r[0] if r else 'ru'

    def update_language(self, uid, lang):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('UPDATE users SET language=? WHERE user_id=?', (lang, uid))
        conn.commit(); conn.close()

    def is_dev(self, uid):
        return bool(self.get_user_info(uid)[2] == 1)

    def set_dev_mode(self, uid, val):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('UPDATE users SET is_dev=? WHERE user_id=?', (val, uid))
        conn.commit(); conn.close()

    def is_banned(self, uid):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('SELECT is_banned FROM users WHERE user_id=?', (uid,))
        r = cur.fetchone(); conn.close(); return bool(r and r[0] == 1)

    def ban_user(self, uid):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('UPDATE users SET is_banned=1 WHERE user_id=?', (uid,))
        conn.commit(); conn.close()

    def unban_user(self, uid):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('UPDATE users SET is_banned=0 WHERE user_id=?', (uid,))
        conn.commit(); conn.close()

    def get_stats(self):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('SELECT COUNT(*), SUM(is_vip), SUM(is_dev), SUM(is_banned) FROM users')
        r = cur.fetchone(); conn.close()
        return r if r else (0, 0, 0, 0)

    def get_all_users(self):
        conn = self.get_connection(); cur = conn.cursor()
        cur.execute('SELECT user_id, username, first_name, is_banned FROM users ORDER BY registered_at DESC')
        r = cur.fetchall(); conn.close(); return r

    def search_users(self, q):
        conn = self.get_connection(); cur = conn.cursor(); p = f"%{q}%"
        cur.execute('SELECT user_id, username, first_name, is_banned FROM users WHERE username LIKE ? OR user_id LIKE ?', (p, p))
        r = cur.fetchall(); conn.close(); return r

db = Database()

# ==================== ГЛОБАЛЬНЫЕ ФУНКЦИИ ====================
global_functions = {
    "deep_scan": True, "nick_search": True, "ip_search": True,
    "email_search": True, "phone_search": True, "domain_search": True, "payments": True
}

# ==================== OSINT (УСКОРЕННЫЙ) ====================
class OSINTEngine:
    def check_social(self, username):
        results = []
        links = {
            "Telegram": f"https://t.me/{username}", "VK": f"https://vk.com/{username}",
            "Instagram": f"https://www.instagram.com/{username}/", "YouTube": f"https://www.youtube.com/@{username}",
            "GitHub": f"https://github.com/{username}", "Twitter/X": f"https://twitter.com/{username}",
            "Reddit": f"https://www.reddit.com/user/{username}", "Steam": f"https://steamcommunity.com/id/{username}"
        }
        def check_url(item):
            platform, url = item
            try:
                r = requests.get(url, timeout=1.5, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
                if r.status_code == 200:
                    txt = r.text.lower()
                    if "page not found" in txt or "не найдено" in txt or "couldn't find" in txt: return {"platform": platform, "url": url, "status": "❌"}
                    return {"platform": platform, "url": url, "status": "✅"}
                return {"platform": platform, "url": url, "status": "❌"}
            except: return {"platform": platform, "url": url, "status": "⚠️"}

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(check_url, item) for item in links.items()]
            for future in concurrent.futures.as_completed(futures):
                results.append(future.result())
        results.sort(key=lambda x: list(links.keys()).index(x["platform"]))
        return results

    def get_geo_ip(self, ip):
        try:
            r = requests.get(f"http://ip-api.com/json/{ip}?fields=status,country,city,isp,timezone,lat,lon,query", timeout=4)
            d = r.json()
            if d.get('status') == 'success':
                return {'ip': d.get('query'), 'country': d.get('country'), 'city': d.get('city'),
                        'isp': d.get('isp'), 'timezone': d.get('timezone'), 'lat': d.get('lat'), 'lon': d.get('lon')}
        except: pass
        return None

    def check_email(self, email):
        h = hashlib.md5(email.lower().strip().encode()).hexdigest()
        url = f"https://www.gravatar.com/avatar/{h}?d=404"
        try:
            r = requests.get(url, timeout=2)
            return {"avatar_url": f"https://www.gravatar.com/avatar/{h}", "exists": r.status_code == 200}
        except: return {"avatar_url": "", "exists": False}

osint = OSINTEngine()

# ==================== АНИМАЦИИ ====================
async def matrix_rain(update, title):
    msg = await update.message.reply_text("```\n[!] INITIALIZING SECURE CONNECTION...\n```", parse_mode=ParseMode.MARKDOWN)
    sym = "01アイウエオ"
    for _ in range(3):
        line1 = "".join(random.choice(sym) for _ in range(20))
        line2 = "".join(random.choice(sym) for _ in range(20))
        await msg.edit_text(f"```\n{line1}\n[ {title} ]\n{line2}\n```", parse_mode=ParseMode.MARKDOWN)
        await asyncio.sleep(0.05)
    await msg.delete()

async def hacking_animation(update, title):
    msg = await update.message.reply_text(f"```\n[{title}] CONNECTING... 0%\n```", parse_mode=ParseMode.MARKDOWN)
    for i in range(1, 11):
        bar = "█" * i + "░" * (10 - i)
        status = random.choice(["BYPASSING", "INJECTING", "DECRYPTING", "TRACING", "DONE"])
        await msg.edit_text(f"```\n[{title}] {bar} {i*10}%\n> {status}...\n```", parse_mode=ParseMode.MARKDOWN)
        await asyncio.sleep(0.04)
    await msg.delete()

async def port_scan_animation(update, title):
    msg = await update.message.reply_text("```\n[NETWORK SCAN] START...\n```", parse_mode=ParseMode.MARKDOWN)
    for _ in range(5):
        t = f"192.168.{random.randint(1, 254)}.{random.randint(1, 254)}"
        p = random.randint(20, 9999)
        res = random.choice(["OPEN", "CLOSED", "FILTERED", "VULNERABLE"])
        em = "🟢" if res == "OPEN" else "🔴" if res == "CLOSED" else "🟡"
        await msg.edit_text(f"```\n[NETWORK SCAN]\nTarget: {t}\nPort: {p} -> {res} {em}\n```", parse_mode=ParseMode.MARKDOWN)
        await asyncio.sleep(0.06)
    await msg.delete()

# ==================== ЯЗЫК ====================
LANG = {
    "ru": {"main": "📋 Главное меню", "deep_scan": "🕵️ DEEP SCAN", "nick_search": "👤 ПОИСК ПО НИКУ",
           "ip_search": "🌍 ПОИСК ПО IP", "email_search": "📧 ПОИСК ПО EMAIL", "phone_search": "📱 ПОИСК ПО ТЕЛЕФОНУ",
           "domain_search": "🌐 АНАЛИЗ ДОМЕНА", "settings": "⚙️ НАСТРОЙКИ", "dev_menu": "🛠️ АДМИН ПАНЕЛЬ", 
           "back": "🔙 НАЗАД", "language": "🌐 ЯЗЫК", "theme": "🎨 ТЕМА", "dev_mode": "👨‍💻 РЕЖИМ АДМИНА",
           "funcs": "🛠️ УПРАВЛЕНИЕ ФУНКЦИЯМИ", "exit_dev": "🔙 ВЫЙТИ ИЗ АДМИНА"},
    "en": {"main": "📋 Main Menu", "deep_scan": "🕵️ DEEP SCAN", "nick_search": "👤 NICK SEARCH",
           "ip_search": "🌍 IP SEARCH", "email_search": "📧 EMAIL SEARCH", "phone_search": "📱 PHONE SEARCH",
           "domain_search": "🌐 DOMAIN SCAN", "settings": "⚙️ SETTINGS", "dev_menu": "🛠️ ADMIN PANEL", 
           "back": "🔙 BACK", "language": "🌐 LANGUAGE", "theme": "🎨 THEME", "dev_mode": "👨‍💻 ADMIN MODE",
           "funcs": "🛠️ FUNCTION CONTROL", "exit_dev": "🔙 EXIT ADMIN"}
}

def get_lang(uid): return LANG.get(db.get_language(uid), LANG["ru"])

def get_main_menu(uid):
    l = get_lang(uid)
    btns = [[KeyboardButton(l["deep_scan"])], [KeyboardButton(l["nick_search"])],
            [KeyboardButton(l["ip_search"])], [KeyboardButton(l["email_search"])],
            [KeyboardButton(l["phone_search"])], [KeyboardButton(l["domain_search"])]]
    if db.is_dev(uid): btns.append([KeyboardButton(l["dev_menu"])])
    btns.append([KeyboardButton(l["settings"])]); btns.append([KeyboardButton(l["back"])])
    return ReplyKeyboardMarkup(btns, resize_keyboard=True)

def get_settings_menu(uid):
    l = get_lang(uid)
    return ReplyKeyboardMarkup([[KeyboardButton(l["language"]), KeyboardButton(l["theme"])],
                                [KeyboardButton(l["dev_mode"])], [KeyboardButton(l["back"])]], resize_keyboard=True)

def get_dev_menu(uid):
    l = get_lang(uid)
    return ReplyKeyboardMarkup([
        [KeyboardButton("📊 STATS"), KeyboardButton("👥 ALL USERS")],
        [KeyboardButton("🔍 SEARCH USER"), KeyboardButton("🚫 BAN")],
        [KeyboardButton("✅ UNBAN"), KeyboardButton("➕ GIVE REQUESTS")],
        [KeyboardButton("👑 GIVE VIP"), KeyboardButton("🕵️ PROBIV INFO")],
        [KeyboardButton("👻 GHOST TRAIL"), KeyboardButton(l["funcs"])],
        [KeyboardButton(l["exit_dev"])]
    ], resize_keyboard=True)

def get_payment_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚡ 15 ⭐ (10 запросов)", callback_data="pay_15")],
        [InlineKeyboardButton("🔥 100 ⭐ (VIP 30 дней)", callback_data="pay_100")],
        [InlineKeyboardButton("👑 1000 ⭐ (VIP 365 дней)", callback_data="pay_1000")]
    ])

# ==================== СТАРТ И ПРИВЕТСТВИЕ ====================
async def start(update, context):
    u = update.effective_user
    db.add_user(u.id, u.username or "", u.first_name or "User", u.last_name or "")
    
    bal, is_vip, is_dev = db.get_user_info(u.id)
    status = "👑 ADMIN" if is_dev else ("💎 VIP" if is_vip else "👤 USER")
    
    # Красивое приветствие
    text = (
        "🔥 *OSINT PRO SYSTEM*\n"
        "═══════════════════════════\n\n"
        f"👋 Привет, *{u.first_name}*!\n"
        f"🆔 Твой ID: `{u.id}`\n"
        f"📊 Статус: {status}\n"
        f"⚡ Баланс: *{bal}* запросов\n\n"
        "Система готова к работе. Выберите операцию из меню ниже:\n"
        "───────────────────────────"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=get_main_menu(u.id))

async def buy(update, context):
    await update.message.reply_text("⚡ Выберите тариф:", reply_markup=get_payment_menu())

# ==================== ОБРАБОТКА ТЕКСТА ====================
async def handle_message(update, context):
    uid = update.effective_user.id
    text = update.message.text
    l = get_lang(uid)

    if db.is_banned(uid):
        await update.message.reply_text("🚫 Вы забанены."); return

    if text == DEV_PASSWORD:
        db.set_dev_mode(uid, 1)
        await update.message.reply_text("✅ *ADMIN MODE АКТИВИРОВАН!*", parse_mode=ParseMode.MARKDOWN, reply_markup=get_main_menu(uid)); return

    if text == l["back"]:
        await update.message.reply_text(l["main"], reply_markup=get_main_menu(uid)); return

    if text == l["settings"]:
        await update.message.reply_text("⚙️ *НАСТРОЙКИ*", parse_mode=ParseMode.MARKDOWN, reply_markup=get_settings_menu(uid)); return

    if text == l["language"]:
        await update.message.reply_text("📌 *Выберите язык:*", parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🇷🇺 Русский", callback_data="lang_ru")],
                                               [InlineKeyboardButton("🇬🇧 English", callback_data="lang_en")]])); return

    if text == l["dev_mode"]:
        if db.is_dev(uid):
            await update.message.reply_text("✅ Уже активен!", reply_markup=get_main_menu(uid)); return
        await update.message.reply_text("🔑 *Введите пароль:*", parse_mode=ParseMode.MARKDOWN)
        context.user_data['state'] = 'dev_password'; return

    if context.user_data.get('state') == 'dev_password':
        if text == DEV_PASSWORD:
            db.set_dev_mode(uid, 1)
            await update.message.reply_text("✅ *ADMIN MODE АКТИВИРОВАН!*", parse_mode=ParseMode.MARKDOWN, reply_markup=get_main_menu(uid))
        else:
            await update.message.reply_text("❌ Неверный пароль!")
        context.user_data['state'] = 'main'; return

    # --- АДМИН ПАНЕЛЬ ---
    if text == l["dev_menu"]:
        if not db.is_dev(uid): await update.message.reply_text("❌ Доступ запрещён!"); return
        await update.message.reply_text("🛠️ *ADMIN PANEL*", parse_mode=ParseMode.MARKDOWN, reply_markup=get_dev_menu(uid)); return

    if db.is_dev(uid):
        if text == "📊 STATS":
            total, vips, devs, bans = db.get_stats()
            rep = (f"📊 *СТАТИСТИКА СИСТЕМЫ*\n═══════════════════════════\n"
                   f"👥 Всего юзеров: *{total}*\n"
                   f"💎 VIP: *{vips or 0}*\n"
                   f"👑 Админов: *{devs or 0}*\n"
                   f"🚫 В бане: *{bans or 0}*\n")
            await update.message.reply_text(rep, parse_mode=ParseMode.MARKDOWN, reply_markup=get_dev_menu(uid)); return
            
        if text == "👥 ALL USERS":
            users = db.get_all_users()
            if not users: await update.message.reply_text("Пусто"); return
            rep = "\n".join([f"├ @{u[1]} | {u[2]} | ID: {u[0]} | {'🚫' if u[3] else '✅'}" for u in users[:20]])
            await update.message.reply_text(f"📋 *ПОСЛЕДНИЕ 20 ЮЗЕРОВ*\n{rep}", parse_mode=ParseMode.MARKDOWN, reply_markup=get_dev_menu(uid)); return
            
        if text == "🔍 SEARCH USER":
            await update.message.reply_text("Введите ID или юзернейм:")
            context.user_data['state'] = 'dev_search'; return
        if text == "🚫 BAN":
            await update.message.reply_text("Введите ID для бана:")
            context.user_data['state'] = 'dev_ban'; return
        if text == "✅ UNBAN":
            await update.message.reply_text("Введите ID для разбана:")
            context.user_data['state'] = 'dev_unban'; return
        if text == "➕ GIVE REQUESTS":
            await update.message.reply_text("Введите ID:")
            context.user_data['state'] = 'dev_add_requests'; return
        if text == "👑 GIVE VIP":
            await update.message.reply_text("Введите ID:")
            context.user_data['state'] = 'dev_vip'; return
        if text == "🕵️ PROBIV INFO":
            await update.message.reply_text("Введите данные для пробива:")
            context.user_data['state'] = 'probiv'; return
        if text == "👻 GHOST TRAIL":
            await update.message.reply_text("Введите ник/email:")
            context.user_data['state'] = 'ghost_trail'; return
        if text == l["exit_dev"]:
            db.set_dev_mode(uid, 0)
            await update.message.reply_text("🔙 Вы вышли из админа.", reply_markup=get_main_menu(uid))
            context.user_data['state'] = 'main'; return

    # --- АДМИН ДЕЙСТВИЯ ---
    if context.user_data.get('state') == 'dev_search':
        us = db.search_users(text)
        if not us: await update.message.reply_text("Не найдено", reply_markup=get_dev_menu(uid))
        else:
            rep = "\n".join([f"├ @{u[1]} ID: {u[0]} {'🚫' if u[3] else '✅'}" for u in us[:10]])
            await update.message.reply_text(f"🔍 *РЕЗУЛЬТАТЫ:*\n{rep}", parse_mode=ParseMode.MARKDOWN, reply_markup=get_dev_menu(uid))
        context.user_data['state'] = 'dev'; return

    if context.user_data.get('state') == 'dev_ban':
        try: db.ban_user(int(text)); await update.message.reply_text("✅ Забанен!", reply_markup=get_dev_menu(uid))
        except: await update.message.reply_text("❌ Неверный ID!", reply_markup=get_dev_menu(uid))
        context.user_data['state'] = 'dev'; return

    if context.user_data.get('state') == 'dev_unban':
        try: db.unban_user(int(text)); await update.message.reply_text("✅ Разбанен!", reply_markup=get_dev_menu(uid))
        except: await update.message.reply_text("❌ Неверный ID!", reply_markup=get_dev_menu(uid))
        context.user_data['state'] = 'dev'; return

    if context.user_data.get('state') == 'dev_add_requests':
        try:
            context.user_data['target_user'] = int(text)
            await update.message.reply_text("Введите количество:")
            context.user_data['state'] = 'dev_add_requests_count'
        except:
            await update.message.reply_text("❌ Неверный ID!", reply_markup=get_dev_menu(uid)); context.user_data['state'] = 'dev'
        return

    if context.user_data.get('state') == 'dev_add_requests_count':
        try:
            db.add_requests(context.user_data['target_user'], int(text))
            await update.message.reply_text("✅ Запросы выданы!", reply_markup=get_dev_menu(uid))
        except: await update.message.reply_text("❌ Ошибка!", reply_markup=get_dev_menu(uid))
        context.user_data['state'] = 'dev'; return

    if context.user_data.get('state') == 'dev_vip':
        try:
            db.set_vip(int(text), 1, (datetime.now() + timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S'))
            await update.message.reply_text("✅ VIP на 30 дней!", reply_markup=get_dev_menu(uid))
        except: await update.message.reply_text("❌ Неверный ID!", reply_markup=get_dev_menu(uid))
        context.user_data['state'] = 'dev'; return

    if context.user_data.get('state') == 'probiv':
        target = text.strip()
        await matrix_rain(update, "PROBIV")
        soc = osint.check_social(target.replace("@", ""))
        await update.message.reply_text(
            f"🕵️ *ПРОБИВ: {target}*\n═══════════════════\n\n"
            f"🌐 Соцсети:\n" + "\n".join([f"├ {r['platform']}: {r['status']} {r.get('url','')}" for r in soc]),
            parse_mode=ParseMode.MARKDOWN, reply_markup=get_dev_menu(uid), disable_web_page_preview=True)
        context.user_data['state'] = 'dev'; return

    if context.user_data.get('state') == 'ghost_trail':
        target = text.strip()
        await matrix_rain(update, "GHOST TRAIL")
        report = f"👻 *ЦИФРОВОЙ СЛЕД: {target}*\n═══════════════════\n\n"
        report += f"🔍 [Google](https://www.google.com/search?q={target}) | [Yandex](https://yandex.ru/search/?text={target})\n"
        report += f"🕵️ [LeakCheck](https://leakcheck.io/) | [HIBP](https://haveibeenpwned.com/)\n"
        await update.message.reply_text(report, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True, reply_markup=get_dev_menu(uid))
        context.user_data['state'] = 'dev'; return

    # --- ЛИМИТЫ ---
    def check_limit():
        if not db.is_vip(uid) and not db.is_dev(uid):
            if db.get_requests_balance(uid) <= 0: return False
            db.spend_request(uid)
        return True

    # --- ВЫЗОВ ФУНКЦИЙ ---
    if text == l["deep_scan"]:
        if not global_functions["deep_scan"]: await update.message.reply_text("❌ Отключено!"); return
        if not check_limit(): await update.message.reply_text("❌ Баланс 0!", reply_markup=get_payment_menu()); return
        await update.message.reply_text("Введите никнейм:"); context.user_data['state'] = 'deep_scan'; return

    if text == l["nick_search"]:
        if not global_functions["nick_search"]: await update.message.reply_text("❌ Отключено!"); return
        if not check_limit(): await update.message.reply_text("❌ Баланс 0!", reply_markup=get_payment_menu()); return
        await update.message.reply_text("Введите никнейм:"); context.user_data['state'] = 'nick'; return

    if text == l["ip_search"]:
        if not global_functions["ip_search"]: await update.message.reply_text("❌ Отключено!"); return
        if not check_limit(): await update.message.reply_text("❌ Баланс 0!", reply_markup=get_payment_menu()); return
        await update.message.reply_text("Введите IP:"); context.user_data['state'] = 'ip'; return

    if text == l["email_search"]:
        if not global_functions["email_search"]: await update.message.reply_text("❌ Отключено!"); return
        if not check_limit(): await update.message.reply_text("❌ Баланс 0!", reply_markup=get_payment_menu()); return
        await update.message.reply_text("Введите email:"); context.user_data['state'] = 'email'; return

    if text == l["phone_search"]:
        if not global_functions["phone_search"]: await update.message.reply_text("❌ Отключено!"); return
        if not check_limit(): await update.message.reply_text("❌ Баланс 0!", reply_markup=get_payment_menu()); return
        await update.message.reply_text("Введите телефон:"); context.user_data['state'] = 'phone'; return

    if text == l["domain_search"]:
        if not global_functions.get("domain_search", True): await update.message.reply_text("❌ Отключено!"); return
        if not check_limit(): await update.message.reply_text("❌ Баланс 0!", reply_markup=get_payment_menu()); return
        await update.message.reply_text("Введите домен:"); context.user_data['state'] = 'domain'; return

    # --- ВЫПОЛНЕНИЕ OSINT ---
    if context.user_data.get('state') == 'deep_scan':
        t = text.strip().replace("@", "")
        await matrix_rain(update, "DEEP SCAN"); await hacking_animation(update, "BREACH"); await port_scan_animation(update, "SCAN")
        soc = osint.check_social(t)
        report = f"🕵️ *DEEP SCAN: @{t}*\n═══════════════════\n\n👤 *ПРОФИЛЬ*\n└ Риск: {random.randint(10,95)}%\n\n🌐 *СОЦСЕТИ*\n"
        for r in soc: report += f"├ {r['platform']}: {r['status']} {r.get('url','')}\n"
        await update.message.reply_text(report, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)
        await update.message.reply_text(l["main"], reply_markup=get_main_menu(uid)); context.user_data['state'] = 'main'; return

    if context.user_data.get('state') == 'nick':
        t = text.strip().replace("@", "")
        await hacking_animation(update, "SCAN")
        soc = osint.check_social(t)
        report = f"👤 *ПРОФИЛЬ: @{t}*\n═══════════════════\n\n"
        for r in soc: report += f"├ {r['platform']}: {r['status']} {r.get('url','')}\n"
        await update.message.reply_text(report, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)
        await update.message.reply_text(l["main"], reply_markup=get_main_menu(uid)); context.user_data['state'] = 'main'; return

    if context.user_data.get('state') == 'ip':
        await matrix_rain(update, "GEO TRACK")
        info = osint.get_geo_ip(text.strip())
        if info:
            lat, lon = info['lat'], info['lon']
            report = f"🌍 *ГЕО IP: {info['ip']}*\n═══════════════════\n\n📍 Страна: {info['country']}\n🏙️ Город: {info['city']}\n🏢 ISP: {info['isp']}\n🛰️ Коорд: `{lat}, {lon}`\n\n"
            report += f"🔗 [Maps](https://www.google.com/maps?q={lat},{lon})"
            await update.message.reply_text(report, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)
        else: await update.message.reply_text("❌ Неверный IP")
        await update.message.reply_text(l["main"], reply_markup=get_main_menu(uid)); context.user_data['state'] = 'main'; return

    if context.user_data.get('state') == 'email':
        await hacking_animation(update, "LEAK CHECK")
        email = text.strip()
        info = osint.check_email(email)
        try:
            r = requests.get(f"https://haveibeenpwned.com/api/v3/breachedaccount/{email}", headers={"User-Agent": "OSINT-Bot"}, timeout=3)
            leak = f"⚠️ УТЕЧКИ" if r.status_code == 200 else ("✅ Чисто" if r.status_code == 404 else "⚠️ Лимит API")
        except: leak = "⚠️ Ошибка"
        report = f"📧 *EMAIL ОТЧЕТ*\n═══════════════════\n\n📧 `{email}`\n🖼️ Gravatar: {'✅' if info['exists'] else '❌'}\n"
        if info['exists']: report += f"🔗 [Аватар]({info['avatar_url']})\n"
        report += f"\n🛡️ *Утечки:* {leak}"
        await update.message.reply_text(report, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)
        await update.message.reply_text(l["main"], reply_markup=get_main_menu(uid)); context.user_data['state'] = 'main'; return

    if context.user_data.get('state') == 'phone':
        await port_scan_animation(update, "PHONE LOOKUP")
        phone = text.strip().replace("+", "").replace(" ", "").replace("-", "")
        ops = {"900":"МегаФон","901":"МТС","902":"МТС","903":"МТС","910":"МТС","916":"МТС","920":"МегаФон","921":"МегаФон","930":"МегаФон","950":"Билайн","960":"Билайн","977":"Билайн","980":"Tele2","981":"Tele2","999":"МТС"}
        op = "Неизвестно"
        if len(phone) == 11 and phone.startswith("7"): op = ops.get(phone[1:4], "Неизвестно")
        report = f"📱 *ТЕЛЕФОН*\n═══════════════════\n\n📞 `+{phone}`\n📡 Оператор: {op}\n\n📌 [TG](https://t.me/+{phone}) | [WA](https://wa.me/{phone})"
        await update.message.reply_text(report, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)
        await update.message.reply_text(l["main"], reply_markup=get_main_menu(uid)); context.user_data['state'] = 'main'; return

    if context.user_data.get('state') == 'domain':
        domain = text.strip().replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0]
        await port_scan_animation(update, "DOMAIN SCAN")
        try: ip = socket.gethostbyname(domain)
        except: ip = "Не определен"
        report = f"🌐 *ДОМЕН: {domain}*\n═══════════════════════════\n\n📡 IP: `{ip}`\n\n🔗 [WHOIS](https://who.is/whois/{domain}) | [VT](https://www.virustotal.com/gui/domain/{domain})"
        await update.message.reply_text(report, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)
        await update.message.reply_text(l["main"], reply_markup=get_main_menu(uid)); context.user_data['state'] = 'main'; return

# ==================== ИНЛАЙН КНОПКИ (УПРАВЛЕНИЕ ФУНКЦИЯМИ) ====================
async def handle_callback(update, context):
    q = update.callback_query; await q.answer()
    uid = q.from_user.id; d = q.data
    
    if d == "lang_ru": db.update_language(uid, "ru")
    elif d == "lang_en": db.update_language(uid, "en")
    elif d.startswith("pay_"): await process_payment(update, context); return
    
    elif d == "toggle_menu":
        if not db.is_dev(uid): return
        kb = []
        for k, v in global_functions.items():
            status = "✅" if v else "❌"
            kb.append([InlineKeyboardButton(f"{status} {k}", callback_data=f"toggle_{k}")])
        await q.edit_message_text("🛠️ *Управление функциями*\nНажмите на функцию, чтобы переключить:", 
                                  parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(kb))
        return

    elif d.startswith("toggle_"):
        if not db.is_dev(uid): return
        fn = d.replace("toggle_", "")
        if fn in global_functions:
            global_functions[fn] = not global_functions[fn]
        kb = []
        for k, v in global_functions.items():
            status = "✅" if v else "❌"
            kb.append([InlineKeyboardButton(f"{status} {k}", callback_data=f"toggle_{k}")])
        await q.edit_message_text("🛠️ *Управление функциями*\nНажмите на функцию, чтобы переключить:", 
                                  parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(kb))
        return

    await q.edit_message_text("✅ Обновлено!", parse_mode=ParseMode.MARKDOWN)
    await q.message.reply_text("📋 Меню", reply_markup=get_main_menu(uid))

# ==================== ПЛАТЕЖИ ====================
async def process_payment(update, context):
    q = update.callback_query
    p = q.data
    if p == "pay_15": amount, label = 15, "10 запросов"
    elif p == "pay_100": amount, label = 100, "VIP 30 дней"
    else: amount, label = 1000, "VIP 365 дней"
    await q.message.delete()
    await context.bot.send_invoice(
        chat_id=q.message.chat.id, title=f"⚡ {label}", description=f"Подписка: {label}",
        payload=p, provider_token="", currency="XTR",
        prices=[LabeledPrice(label=label, amount=amount)])

async def pre_checkout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.pre_checkout_query.answer(ok=True)

async def successful_payment(update, context):
    uid = update.effective_user.id
    p = update.message.successful_payment.invoice_payload
    if p == "pay_15": db.add_requests(uid, 10)
    elif p == "pay_100": db.set_vip(uid, 1, (datetime.now()+timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S'))
    elif p == "pay_1000": db.set_vip(uid, 1, (datetime.now()+timedelta(days=365)).strftime('%Y-%m-%d %H:%M:%S'))
    await update.message.reply_text("✅ Оплата прошла!", reply_markup=get_main_menu(uid))

# ==================== ЗАПУСК ====================
def run_flask():
    try: app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 10000)), debug=False, use_reloader=False)
    except Exception as e: logger.error(f"Flask: {e}")

def run_bot():
    while True:
        try:
            app_bot = ApplicationBuilder().token(TOKEN).build()
            app_bot.add_handler(CommandHandler('start', start))
            app_bot.add_handler(CommandHandler('buy', buy))
            app_bot.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
            app_bot.add_handler(CallbackQueryHandler(handle_callback))
            app_bot.add_handler(PreCheckoutQueryHandler(pre_checkout))
            app_bot.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment))
            app_bot.run_polling()
        except Exception as e:
            logger.error(f"Bot: {e}"); time.sleep(3)

if __name__ == '__main__':
    threading.Thread(target=run_flask, daemon=True).start()
    run_bot()
