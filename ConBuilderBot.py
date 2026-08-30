import asyncio
import os
import sqlite3
import re
import time
import aiohttp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from aiogram.filters import CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.exceptions import TelegramUnauthorizedError, TelegramConflictError
import yt_dlp

# ==================== SOZLAMALAR ====================
TOKEN = "8620119035:AAGuZA2-_zyBTqNRCsVRlfgIipCJHAOhvJ4"
ADMIN_ID = 5874144878

main_bot = Bot(token=TOKEN)
dp = Dispatcher()
active_child_tasks = {}

DOWNLOAD_DIR = "downloads"
if not os.path.exists(DOWNLOAD_DIR):
    os.makedirs(DOWNLOAD_DIR)

# ==================== BAZA (DATABASE) ====================
conn = sqlite3.connect("database.db", check_same_thread=False)
cursor = conn.cursor()

cursor.execute('''CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, balance INTEGER DEFAULT 0)''')
cursor.execute('''CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)''')
cursor.execute('''CREATE TABLE IF NOT EXISTS bots 
                  (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, token TEXT, bot_username TEXT, bot_type TEXT, status TEXT, trial_end INTEGER DEFAULT 0, paid_until INTEGER DEFAULT 0)''')
cursor.execute('''CREATE TABLE IF NOT EXISTS child_settings 
                  (bot_token TEXT PRIMARY KEY, card TEXT DEFAULT 'Kiritilmagan', card_owner TEXT DEFAULT '-', 
                   sub_channel TEXT DEFAULT 'yoq', news_channel TEXT DEFAULT 'yoq', api_key TEXT DEFAULT 'yoq', menu_image TEXT DEFAULT 'yoq',
                   commission INTEGER DEFAULT 52, price_stars INTEGER DEFAULT 300, price_prem_3 INTEGER DEFAULT 140000, price_prem_6 INTEGER DEFAULT 200000, price_prem_12 INTEGER DEFAULT 350000, ref_bonus INTEGER DEFAULT 0)''')
cursor.execute('''CREATE TABLE IF NOT EXISTS child_users 
                  (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_token TEXT, user_id INTEGER, balance INTEGER DEFAULT 0, referrer_id INTEGER)''')
conn.commit()

# Nomer botlarni bazadan tozalash
cursor.execute("DELETE FROM bots WHERE bot_type = 'Nomer Bot'")
conn.commit()

cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('pay_card', '5614681857176279')")
cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('pay_owner', 'Raxmatillayev Dilshod')")
cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('sub_channel', 'yoq')")
conn.commit()

# Migratsiyalar
try: cursor.execute("ALTER TABLE child_settings ADD COLUMN price_stars INTEGER DEFAULT 300")
except: pass
try: cursor.execute("ALTER TABLE child_settings ADD COLUMN price_prem_3 INTEGER DEFAULT 140000")
except: pass
try: cursor.execute("ALTER TABLE child_settings ADD COLUMN price_prem_6 INTEGER DEFAULT 200000")
except: pass
try: cursor.execute("ALTER TABLE child_settings ADD COLUMN price_prem_12 INTEGER DEFAULT 350000")
except: pass
conn.commit()

# ==================== ASOSIY MENYULAR ====================
def get_main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🤖 Bot yaratish", callback_data="open_create_bot_menu"), InlineKeyboardButton(text="📂 Mening botlarim", callback_data="my_bots")],
        [InlineKeyboardButton(text="💳 Hisobni to'ldirish", callback_data="add_balance"), InlineKeyboardButton(text="📞 Yordam", callback_data="help_guide")]
    ])

def get_admin_menu():
    cursor.execute("SELECT value FROM settings WHERE key = 'pay_card'")
    card = cursor.fetchone()[0] or 'Kiritilmagan'
    cursor.execute("SELECT value FROM settings WHERE key = 'sub_channel'")
    sub = cursor.fetchone()[0] or 'yoq'
    
    text = (
        f"🛠 **Asosiy Admin Boshqaruv Paneli**\n\n"
        f"💳 Karta: <code>{card}</code>\n"
        f"📢 Obuna kanali: <code>{sub}</code>"
    )
    return text, InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Statistika", callback_data="admin_stats"), InlineKeyboardButton(text="📢 Xabar yuborish", callback_data="admin_news")],
        [InlineKeyboardButton(text="💳 Karta sozlash", callback_data="admin_set_card"), InlineKeyboardButton(text="🖼 Rasm o'zgartirish", callback_data="admin_change_image")],
        [InlineKeyboardButton(text="🔗 Majburiy obuna", callback_data="admin_sub"), InlineKeyboardButton(text="⚙️ Balans boshqarish", callback_data="admin_manage_balance")],
        [InlineKeyboardButton(text="👁 Mijoz menyusi", callback_data="admin_to_user")]
    ])

def get_bot_types_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐️ Stars & Premium Bot (30,000 so'm/oy)", callback_data="create_stars")],
        [InlineKeyboardButton(text="💬 Aloqa Bot (15,000 so'm/oy)", callback_data="create_aloqa")],
        [InlineKeyboardButton(text="📥 Save Bot (25,000 so'm/oy)", callback_data="create_save")],
        [InlineKeyboardButton(text="🔙 Bekor qilish", callback_data="cancel_action")]
    ])

def get_cancel_menu():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Orqaga / Bekor qilish", callback_data="cancel_action")]])

# ==================== FSM HOLATLAR ====================
class PaymentState(StatesGroup):
    waiting_for_amount, waiting_for_receipt = State(), State()

class BotCreateState(StatesGroup):
    waiting_for_token = State()

class AdminState(StatesGroup):
    waiting_for_image, waiting_for_sub_channel = State(), State()
    waiting_for_broadcast = State()
    waiting_for_user_id, waiting_for_user_balance = State(), State()
    waiting_for_card_number, waiting_for_card_owner = State(), State()

class ChildAdminState(StatesGroup):
    waiting_for_card, waiting_for_card_owner = State(), State()
    waiting_for_sub, waiting_for_news, waiting_for_api = State(), State(), State()
    waiting_for_menu_image = State()
    waiting_for_price_stars = State()
    waiting_for_prem_3, waiting_for_prem_6, waiting_for_prem_12 = State(), State(), State()

class ChildUserActionState(StatesGroup):
    waiting_for_stars_amount = State()
    waiting_for_stars_username = State()
    waiting_for_prem_username = State()
    waiting_for_aloqa_msg = State()
    waiting_for_admin_reply = State()

class ChildTopupState(StatesGroup):
    waiting_for_amount, waiting_for_receipt = State(), State()

# ==================== BOLA BOT MENYULARI (ZAMONAVIY) ====================
def get_child_main_menu(b_type):
    if b_type == "Stars/Premium":
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⭐️ Telegram Stars sotib olish", callback_data="buy_stars")],
            [InlineKeyboardButton(text="💎 Telegram Premium olish", callback_data="buy_premium")],
            [InlineKeyboardButton(text="👤 Kabinet", callback_data="ch_cabinet"), InlineKeyboardButton(text="💳 Hisobni to'ldirish", callback_data="ch_topup")],
            [InlineKeyboardButton(text="👨‍💻 Adminga bog'lanish", callback_data="contact_admin")]
        ])
    elif b_type == "Aloqa Bot":
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💬 Murojaat yuborish", callback_data="start_aloqa")],
            [InlineKeyboardButton(text="👨‍💻 Adminga bog'lanish", callback_data="contact_admin")]
        ])
    else: # Save Bot
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📥 Video yuklab olish bo'yicha yo'riqnoma", callback_data="save_guide")],
            [InlineKeyboardButton(text="👨‍💻 Adminga bog'lanish", callback_data="contact_admin")]
        ])

def get_child_admin_menu(bot_token, b_type):
    cursor.execute("SELECT card, sub_channel, api_key, price_stars, price_prem_3, price_prem_6, price_prem_12 FROM child_settings WHERE bot_token = ?", (bot_token,))
    set_row = cursor.fetchone()
    card, sub, api, p_star, p3, p6, p12 = (set_row if set_row else ('Kiritilmagan', 'yoq', 'yoq', 300, 140000, 200000, 350000))

    if b_type == "Stars/Premium":
        text = (
            f"🛠 **{b_type} — Boshqaruv Paneli**\n\n"
            f"🔑 API Kalit: <code>{'Ulangan ✅' if api != 'yoq' else 'Ulanmagan ❌'}</code>\n"
            f"⭐️ 1 Star narxi: <code>{p_star:,} so'm</code>\n"
            f"💎 3/6/12 Oy Premium: <code>{p3:,} / {p6:,} / {p12:,} so'm</code>\n"
            f"💳 Karta: <code>{card}</code>\n"
            f"📢 Obuna kanali: <code>{sub}</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔑 API Kalit ulash", callback_data="ch_set_pixy_api")],
            [InlineKeyboardButton(text="⭐️ Star narxini o'zgartirish", callback_data="ch_set_price_stars")],
            [InlineKeyboardButton(text="💎 Premium narxlarini o'zgartirish", callback_data="ch_set_price_prem")],
            [InlineKeyboardButton(text="💳 Karta sozlash", callback_data="ch_set_card"), InlineKeyboardButton(text="📢 Majburiy obuna", callback_data="ch_set_sub")],
            [InlineKeyboardButton(text="🖼 Menyu rasmi", callback_data="ch_set_menu_image"), InlineKeyboardButton(text="👁 Mijoz menyusi", callback_data="ch_view_user")]
        ])
    elif b_type == "Aloqa Bot":
        text = (
            f"🛠 **{b_type} — Boshqaruv Paneli**\n\n"
            f"💳 Karta: <code>{card}</code>\n"
            f"📢 Obuna kanali: <code>{sub}</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Karta sozlash", callback_data="ch_set_card"), InlineKeyboardButton(text="📢 Majburiy obuna", callback_data="ch_set_sub")],
            [InlineKeyboardButton(text="👁 Mijoz menyusi", callback_data="ch_view_user")]
        ])
    else: # Save Bot
        text = (
            f"🛠 **{b_type} — Boshqaruv Paneli**\n\n"
            f"📢 Obuna kanali: <code>{sub}</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📢 Majburiy obuna", callback_data="ch_set_sub")],
            [InlineKeyboardButton(text="👁 Mijoz menyusi", callback_data="ch_view_user")]
        ])
    return text, kb

def get_child_cancel_menu():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Bekor qilish", callback_data="ch_cancel")]])

# ==================== BOLA BOT ROUTERI ====================
def create_child_router():
    router = Router()

    async def send_child_start_menu(message: Message, bot: Bot, is_admin: bool):
        cursor.execute("SELECT sub_channel, menu_image FROM child_settings WHERE bot_token = ?", (bot.token,))
        settings = cursor.fetchone()
        if not settings:
            cursor.execute("INSERT OR IGNORE INTO child_settings (bot_token) VALUES (?)", (bot.token,))
            conn.commit()
            settings = ('yoq', 'yoq')
            
        sub_channel, menu_img = settings[0], settings[1]
        cursor.execute("SELECT bot_type FROM bots WHERE token = ?", (bot.token,))
        b_type_row = cursor.fetchone()
        b_type = b_type_row[0] if b_type_row else "Stars/Premium"

        if is_admin:
            text, kb = get_child_admin_menu(bot.token, b_type)
            await message.answer(text, reply_markup=kb, parse_mode="HTML")
        else:
            if sub_channel and sub_channel.lower() != 'yoq':
                try:
                    member = await bot.get_chat_member(chat_id=sub_channel, user_id=message.from_user.id)
                    if member.status not in ['member', 'administrator', 'creator']:
                        return await message.answer(
                            "🛑 <b>Majburiy obuna!</b>\nBotdan foydalanish uchun quyidagi kanalga obuna bo'ling:",
                            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                [InlineKeyboardButton(text="📢 Kanalga obuna bo'lish", url=f"https://t.me/{sub_channel.replace('@', '')}")],
                                [InlineKeyboardButton(text="✅ Obunani tekshirish", callback_data="ch_check_sub")]
                            ]), parse_mode="HTML"
                        )
                except: pass
            
            if b_type == "Save Bot":
                await message.answer("✨ **Assalomu alaykum!**\n\n📥 Instagram, YouTube yoki TikTok havolasini yuboring, uni eng yuqori sifatda tezkor yuklab beraman!", reply_markup=get_child_main_menu(b_type), parse_mode="HTML")
            elif b_type == "Aloqa Bot":
                await message.answer("✨ **Assalomu alaykum!**\n\n💬 Savol va takliflaringizni yuborish uchun quyidagi tugmani bosing:", reply_markup=get_child_main_menu(b_type), parse_mode="HTML")
            else:
                caption = "✨ **Assalomu alaykum! Telegram Stars va Premium xizmatlari botiga xush kelibsiz.**\n\nKerakli xizmat turini quyidagilardan tanlang:"
                if menu_img and menu_img != 'yoq': await message.answer_photo(photo=menu_img, caption=caption, reply_markup=get_child_main_menu(b_type), parse_mode="HTML")
                else: await message.answer(caption, reply_markup=get_child_main_menu(b_type), parse_mode="HTML")

    @router.message(CommandStart())
    async def child_start(message: Message, bot: Bot, state: FSMContext, command: CommandObject):
        await state.clear()
        cursor.execute("SELECT user_id FROM bots WHERE token = ?", (bot.token,))
        owner = cursor.fetchone()
        is_admin = owner and message.from_user.id == owner[0]
        cursor.execute("SELECT id FROM child_users WHERE bot_token = ? AND user_id = ?", (bot.token, message.from_user.id))
        
        if not cursor.fetchone() and not is_admin:
            referrer_id = int(command.args) if command.args and command.args.isdigit() and int(command.args) != message.from_user.id else None
            cursor.execute("INSERT INTO child_users (bot_token, user_id, balance, referrer_id) VALUES (?, ?, 0, ?)", (bot.token, message.from_user.id, referrer_id))
            conn.commit()
        await send_child_start_menu(message, bot, is_admin)

    @router.callback_query(F.data == "ch_view_user")
    async def ch_view_user_handler(call: CallbackQuery, bot: Bot):
        try: await call.message.delete()
        except: pass
        cursor.execute("SELECT bot_type FROM bots WHERE token = ?", (bot.token,))
        b_type = cursor.fetchone()[0]
        await call.message.answer("👁 **Mijoz menyusi ko'rinishi:**", reply_markup=get_child_main_menu(b_type), parse_mode="HTML")

    @router.callback_query(F.data == "contact_admin")
    async def contact_admin_handler(call: CallbackQuery, bot: Bot):
        cursor.execute("SELECT user_id FROM bots WHERE token = ?", (bot.token,))
        res = cursor.fetchone()
        owner_id = res[0] if res else None
        try: await call.message.delete()
        except: pass

        if owner_id:
            username = None
            try:
                chat = await bot.get_chat(owner_id)
                username = chat.username
            except: pass

            if username:
                kb = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="👨‍💻 Adminga yozish", url=f"https://t.me/{username}")],
                    [InlineKeyboardButton(text="🔙 Orqaga", callback_data="ch_cancel")]
                ])
            else:
                kb = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="👨‍💻 Adminga yozish", url=f"tg://user?id={owner_id}")],
                    [InlineKeyboardButton(text="🔙 Orqaga", callback_data="ch_cancel")]
                ])
            await call.message.answer("👨‍💻 **Bot administratori bilan bog'lanish uchun quyidagi tugmani bosing:**", reply_markup=kb, parse_mode="HTML")
        else:
            await call.answer("Admin topilmadi.", show_alert=True)

    @router.callback_query(F.data == "buy_stars")
    async def buy_stars_handler(call: CallbackQuery, state: FSMContext, bot: Bot):
        cursor.execute("SELECT price_stars FROM child_settings WHERE bot_token = ?", (bot.token,))
        res = cursor.fetchone()
        price_per_star = res[0] if res and res[0] else 300

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="50 ⭐️", callback_data="buy_stars_50"), InlineKeyboardButton(text="100 ⭐️", callback_data="buy_stars_100")],
            [InlineKeyboardButton(text="250 ⭐️", callback_data="buy_stars_250"), InlineKeyboardButton(text="500 ⭐️", callback_data="buy_stars_500")],
            [InlineKeyboardButton(text="1000 ⭐️", callback_data="buy_stars_1000"), InlineKeyboardButton(text="✍️ Boshqa miqdor", callback_data="buy_stars_custom")],
            [InlineKeyboardButton(text="🔙 Orqaga", callback_data="ch_cancel")]
        ])
        try: await call.message.delete()
        except: pass
        await call.message.answer(f"⭐️ **Telegram Stars sotib olish**\n1 dona Star narxi: <code>{price_per_star:,} so'm</code>.\n\nKerakli miqdorni tanlang:", reply_markup=kb, parse_mode="HTML")

    @router.callback_query(F.data.startswith("buy_stars_"))
    async def process_stars_purchase(call: CallbackQuery, state: FSMContext, bot: Bot):
        val = call.data.split("_")[2]
        if val == "custom":
            try: await call.message.delete()
            except: pass
            await call.message.answer("✍️ Nechta Telegram Stars sotib olmoqchisiz? Miqdorni raqamda kiriting:", reply_markup=get_child_cancel_menu())
            return await state.set_state(ChildUserActionState.waiting_for_stars_amount)

        count = int(val)
        await state.update_data(stars_count=count)
        try: await call.message.delete()
        except: pass
        await call.message.answer("👤 Stars yuborilishi kerak bo'lgan akkauntning **Telegram username**'ini yuboring (masalan: `@username`):", reply_markup=get_child_cancel_menu(), parse_mode="HTML")
        await state.set_state(ChildUserActionState.waiting_for_stars_username)

    @router.message(ChildUserActionState.waiting_for_stars_amount)
    async def custom_stars_amount(message: Message, state: FSMContext, bot: Bot):
        if not message.text.isdigit(): return await message.answer("Faqat raqam kiriting!")
        count = int(message.text)
        if count <= 0: return await message.answer("Musbat raqam kiriting!")
        await state.update_data(stars_count=count)
        await message.answer("👤 Stars yuborilishi kerak bo'lgan akkauntning **Telegram username**'ini yuboring (masalan: `@username`):", reply_markup=get_child_cancel_menu(), parse_mode="HTML")
        await state.set_state(ChildUserActionState.waiting_for_stars_username)

    @router.message(ChildUserActionState.waiting_for_stars_username)
    async def finish_stars_purchase(message: Message, state: FSMContext, bot: Bot):
        username = message.text.strip()
        data = await state.get_data()
        count = data.get("stars_count")

        cursor.execute("SELECT price_stars, api_key FROM child_settings WHERE bot_token = ?", (bot.token,))
        res = cursor.fetchone()
        price_per_star = res[0] if res and res[0] else 300
        api_key = res[1] if res else 'yoq'
        total_price = count * price_per_star

        cursor.execute("SELECT balance FROM child_users WHERE bot_token = ? AND user_id = ?", (bot.token, message.from_user.id))
        balance = cursor.fetchone()[0] or 0

        if balance < total_price:
            await message.answer(f"❌ Balansingiz yetarli emas!\nKerakli summa: {total_price:,} so'm.\nBalansingiz: {balance:,} so'm.")
            return await state.clear()

        api_success = False
        if api_key and api_key != 'yoq':
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post("http://api.pixy.uz/v2/stars", json={"key": api_key, "username": username, "count": count}, timeout=10) as resp:
                        if resp.status == 200:
                            res_json = await resp.json()
                            if res_json.get("success"): api_success = True
            except: pass

        cursor.execute("UPDATE child_users SET balance = balance - ? WHERE bot_token = ? AND user_id = ?", (total_price, bot.token, message.from_user.id))
        conn.commit()

        await message.answer(
            f"✅ **Telegram Stars muvaffaqiyatli buyurtma qilindi!**\n\n"
            f"👤 Akkaunt: {username}\n"
            f"⭐️ Miqdor: {count} Stars\n"
            f"💰 Narxi: {total_price:,} so'm\n"
            f"🚀 Holat: {'Avtomatik bajarildi (Pixy API)' if api_success else 'Admin ko‘rib chiqishi uchun yuborildi'}",
            parse_mode="HTML"
        )

        if not api_success:
            cursor.execute("SELECT user_id FROM bots WHERE token = ?", (bot.token,))
            owner_id = cursor.fetchone()[0]
            await bot.send_message(owner_id, f"⭐️ **Yangi Stars Buyurtmasi!**\n\n👤 Xaridor: ID <code>{message.from_user.id}</code>\n🎯 Akkaunt: {username}\n⭐️ Miqdor: {count}\n💰 Yechilgan: {total_price:,} so'm", parse_mode="HTML")

        await state.clear()

    @router.callback_query(F.data == "buy_premium")
    async def buy_premium_handler(call: CallbackQuery, state: FSMContext, bot: Bot):
        cursor.execute("SELECT price_prem_3, price_prem_6, price_prem_12 FROM child_settings WHERE bot_token = ?", (bot.token,))
        res = cursor.fetchone()
        p3, p6, p12 = (res[0] or 140000), (res[1] or 200000), (res[2] or 350000)

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"💎 3 Oylik — {p3:,} so'm", callback_data="buy_prem_3")],
            [InlineKeyboardButton(text=f"💎 6 Oylik — {p6:,} so'm", callback_data="buy_prem_6")],
            [InlineKeyboardButton(text=f"💎 12 Oylik — {p12:,} so'm", callback_data="buy_prem_12")],
            [InlineKeyboardButton(text="🔙 Orqaga", callback_data="ch_cancel")]
        ])
        try: await call.message.delete()
        except: pass
        await call.message.answer("💎 **Telegram Premium obuna muddatini tanlang:**", reply_markup=kb, parse_mode="HTML")

    @router.callback_query(F.data.startswith("buy_prem_"))
    async def process_prem_selection(call: CallbackQuery, state: FSMContext):
        months = int(call.data.split("_")[2])
        await state.update_data(prem_months=months)
        try: await call.message.delete()
        except: pass
        await call.message.answer(f"👤 Telegram Premium ulanishi kerak bo'lgan akkauntning **username**'ini yuboring (masalan: `@username`):", reply_markup=get_child_cancel_menu(), parse_mode="HTML")
        await state.set_state(ChildUserActionState.waiting_for_prem_username)

    @router.message(ChildUserActionState.waiting_for_prem_username)
    async def finish_prem_purchase(message: Message, state: FSMContext, bot: Bot):
        username = message.text.strip()
        data = await state.get_data()
        months = data.get("prem_months")

        cursor.execute("SELECT price_prem_3, price_prem_6, price_prem_12, api_key FROM child_settings WHERE bot_token = ?", (bot.token,))
        res = cursor.fetchone()
        price = res[0] if months == 3 else (res[1] if months == 6 else res[2])
        api_key = res[3] if res else 'yoq'

        cursor.execute("SELECT balance FROM child_users WHERE bot_token = ? AND user_id = ?", (bot.token, message.from_user.id))
        balance = cursor.fetchone()[0] or 0

        if balance < price:
            await message.answer(f"❌ Balansingiz yetarli emas!\nKerakli summa: {price:,} so'm.")
            return await state.clear()

        api_success = False
        if api_key and api_key != 'yoq':
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post("http://api.pixy.uz/v2/premium", json={"key": api_key, "username": username, "months": months}, timeout=10) as resp:
                        if resp.status == 200:
                            res_json = await resp.json()
                            if res_json.get("success"): api_success = True
            except: pass

        cursor.execute("UPDATE child_users SET balance = balance - ? WHERE bot_token = ? AND user_id = ?", (price, bot.token, message.from_user.id))
        conn.commit()

        await message.answer(
            f"✅ **Telegram Premium ({months} Oylik) buyurtma qilindi!**\n\n"
            f"👤 Akkaunt: {username}\n"
            f"💰 Narxi: {price:,} so'm\n"
            f"🚀 Holat: {'Avtomatik bajarildi (Pixy API)' if api_success else 'Admin ko‘rib chiqishi uchun yuborildi'}",
            parse_mode="HTML"
        )

        if not api_success:
            cursor.execute("SELECT user_id FROM bots WHERE token = ?", (bot.token,))
            owner_id = cursor.fetchone()[0]
            await bot.send_message(owner_id, f"💎 **Yangi Premium Buyurtmasi!**\n\n👤 Xaridor: ID <code>{message.from_user.id}</code>\n🎯 Akkaunt: {username}\n⏱ Muddat: {months} Oy\n💰 Yechilgan: {price:,} so'm", parse_mode="HTML")

        await state.clear()

    @router.callback_query(F.data == "ch_set_price_stars")
    async def ch_set_price_stars(call: CallbackQuery, state: FSMContext):
        try: await call.message.delete()
        except: pass
        await call.message.answer("⭐️ 1 dona Star narxini so'mda kiriting (faqat raqam):", reply_markup=get_child_cancel_menu())
        await state.set_state(ChildAdminState.waiting_for_price_stars)

    @router.message(ChildAdminState.waiting_for_price_stars)
    async def save_price_stars(message: Message, state: FSMContext, bot: Bot):
        if not message.text.isdigit(): return await message.answer("Faqat raqam kiriting!")
        cursor.execute("UPDATE child_settings SET price_stars = ? WHERE bot_token = ?", (int(message.text), bot.token))
        conn.commit()
        await message.answer("✅ Star narxi saqlandi!", reply_markup=get_child_cancel_menu())
        await state.clear()

    @router.callback_query(F.data == "ch_set_price_prem")
    async def ch_set_price_prem(call: CallbackQuery, state: FSMContext):
        try: await call.message.delete()
        except: pass
        await call.message.answer("💎 **3 Oylik** Telegram Premium narxini so'mda kiriting:", reply_markup=get_child_cancel_menu(), parse_mode="HTML")
        await state.set_state(ChildAdminState.waiting_for_prem_3)

    @router.message(ChildAdminState.waiting_for_prem_3)
    async def save_prem_3(message: Message, state: FSMContext):
        if not message.text.isdigit(): return await message.answer("Faqat raqam kiriting!")
        await state.update_data(p3=int(message.text))
        await message.answer("💎 **6 Oylik** Telegram Premium narxini so'mda kiriting:", reply_markup=get_child_cancel_menu(), parse_mode="HTML")
        await state.set_state(ChildAdminState.waiting_for_prem_6)

    @router.message(ChildAdminState.waiting_for_prem_6)
    async def save_prem_6(message: Message, state: FSMContext):
        if not message.text.isdigit(): return await message.answer("Faqat raqam kiriting!")
        await state.update_data(p6=int(message.text))
        await message.answer("💎 **12 Oylik** Telegram Premium narxini so'mda kiriting:", reply_markup=get_child_cancel_menu(), parse_mode="HTML")
        await state.set_state(ChildAdminState.waiting_for_prem_12)

    @router.message(ChildAdminState.waiting_for_prem_12)
    async def save_prem_12(message: Message, state: FSMContext, bot: Bot):
        if not message.text.isdigit(): return await message.answer("Faqat raqam kiriting!")
        p12 = int(message.text)
        data = await state.get_data()
        p3, p6 = data.get("p3"), data.get("p6")

        cursor.execute("UPDATE child_settings SET price_prem_3 = ?, price_prem_6 = ?, price_prem_12 = ? WHERE bot_token = ?", (p3, p6, p12, bot.token))
        conn.commit()
        await message.answer("✅ Barcha Telegram Premium narxlari muvaffaqiyatli saqlandi!", reply_markup=get_child_cancel_menu())
        await state.clear()

    @router.callback_query(F.data == "ch_set_pixy_api")
    async def ch_set_pixy_api(call: CallbackQuery, state: FSMContext):
        try: await call.message.delete()
        except: pass
        text = "🔑 API kalitni ulash uchun quyidagi manzil orqali oling:\n🔗 Manzil: api.pixy.uz/v2\n\nBerilgan API kalitingizni shu yerga yuboring:"
        await call.message.answer(text, reply_markup=get_child_cancel_menu())
        await state.set_state(ChildAdminState.waiting_for_api)

    @router.message(ChildAdminState.waiting_for_api)
    async def ch_save_api(message: Message, state: FSMContext, bot: Bot):
        cursor.execute("UPDATE child_settings SET api_key = ? WHERE bot_token = ?", (message.text.strip(), bot.token))
        conn.commit()
        await message.answer("✅ Pixy API kalit muvaffaqiyatli saqlandi!", reply_markup=get_child_cancel_menu())
        await state.clear()

    @router.callback_query(F.data == "ch_set_card")
    async def ch_set_card(call: CallbackQuery, state: FSMContext):
        try: await call.message.delete()
        except: pass
        await call.message.answer("💳 Karta raqamini kiriting:", reply_markup=get_child_cancel_menu())
        await state.set_state(ChildAdminState.waiting_for_card)

    @router.message(ChildAdminState.waiting_for_card)
    async def ch_save_card(message: Message, state: FSMContext):
        await state.update_data(card=message.text.strip())
        await message.answer("💳 Karta egasining to'liq ismini kiriting:", reply_markup=get_child_cancel_menu())
        await state.set_state(ChildAdminState.waiting_for_card_owner)

    @router.message(ChildAdminState.waiting_for_card_owner)
    async def ch_save_card_owner(message: Message, state: FSMContext, bot: Bot):
        data = await state.get_data()
        cursor.execute("UPDATE child_settings SET card = ?, card_owner = ? WHERE bot_token = ?", (data['card'], message.text.strip(), bot.token))
        conn.commit()
        await message.answer("✅ Karta ma'lumotlari muvaffaqiyatli saqlandi!", reply_markup=get_child_cancel_menu())
        await state.clear()

    @router.callback_query(F.data == "ch_set_sub")
    async def ch_set_sub(call: CallbackQuery, state: FSMContext):
        try: await call.message.delete()
        except: pass
        await call.message.answer("📢 Majburiy obuna kanali (@username yoki 'yoq'):", reply_markup=get_child_cancel_menu())
        await state.set_state(ChildAdminState.waiting_for_sub)

    @router.message(ChildAdminState.waiting_for_sub)
    async def ch_save_sub(message: Message, state: FSMContext, bot: Bot):
        cursor.execute("UPDATE child_settings SET sub_channel = ? WHERE bot_token = ?", (message.text.strip(), bot.token))
        conn.commit()
        await message.answer("✅ Majburiy obuna kanali saqlandi!", reply_markup=get_child_cancel_menu())
        await state.clear()

    @router.callback_query(F.data == "ch_set_menu_image")
    async def ch_set_menu_image(call: CallbackQuery, state: FSMContext):
        try: await call.message.delete()
        except: pass
        await call.message.answer("🖼 Menyu uchun yangi rasm yuboring:", reply_markup=get_child_cancel_menu())
        await state.set_state(ChildAdminState.waiting_for_menu_image)

    @router.message(ChildAdminState.waiting_for_menu_image, F.photo)
    async def ch_save_menu_image(message: Message, state: FSMContext, bot: Bot):
        cursor.execute("UPDATE child_settings SET menu_image = ? WHERE bot_token = ?", (message.photo[-1].file_id, bot.token))
        conn.commit()
        await message.answer("✅ Menyu rasmi yangilandi!", reply_markup=get_child_cancel_menu())
        await state.clear()

    @router.callback_query(F.data == "save_guide")
    async def save_guide_handler(call: CallbackQuery):
        await call.answer(
            "📥 Instagram, YouTube yoki TikTok post havolasini shu botga yuboring va darhol videoni yuklab oling!", 
            show_alert=True
        )

    @router.callback_query(F.data == "start_aloqa")
    async def start_aloqa_handler(call: CallbackQuery, state: FSMContext):
        try: await call.message.delete()
        except: pass
        await call.message.answer("💬 Murojaatingizni yozing yoki fayl/rasm yuboring, adminga yetkazamiz:", reply_markup=get_child_cancel_menu())
        await state.set_state(ChildUserActionState.waiting_for_aloqa_msg)

    @router.message(ChildUserActionState.waiting_for_aloqa_msg)
    async def forward_aloqa_to_admin(message: Message, state: FSMContext, bot: Bot):
        cursor.execute("SELECT user_id FROM bots WHERE token = ?", (bot.token,))
        owner_id = cursor.fetchone()[0]
        await message.answer("✅ Murojaatingiz adminga yetkazildi!")
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✍️ Javob berish", callback_data=f"reply_user_{message.from_user.id}")]])
        await bot.send_message(owner_id, f"📩 **Yangi Murojaat!**\nKimdan: ID <code>{message.from_user.id}</code>", parse_mode="HTML")
        await message.copy_to(chat_id=owner_id, reply_markup=kb)
        await state.clear()

    @router.callback_query(F.data.startswith("reply_user_"))
    async def reply_user_start(call: CallbackQuery, state: FSMContext):
        target_uid = int(call.data.split("_")[2])
        await state.update_data(target_uid=target_uid)
        await call.message.answer("✍️ Mijozga yuboriladigan javob matnini yozing:")
        await state.set_state(ChildUserActionState.waiting_for_admin_reply)

    @router.message(ChildUserActionState.waiting_for_admin_reply)
    async def send_reply_to_user(message: Message, state: FSMContext, bot: Bot):
        data = await state.get_data()
        try:
            await message.copy_to(chat_id=data.get("target_uid"))
            await message.answer("✅ Javobingiz mijozga yuborildi!")
        except Exception as e:
            await message.answer(f"❌ Xatolik: {e}")
        await state.clear()

    @router.message(F.text.regexp(r'https?://[^\s]+'))
    async def download_media_handler(message: Message, bot: Bot):
        cursor.execute("SELECT bot_type FROM bots WHERE token = ?", (bot.token,))
        b_type = cursor.fetchone()[0] if cursor.fetchone() else ""
        if b_type != "Save Bot": return

        url = message.text.strip()
        wait_msg = await message.answer("⚡️ O'ta tezkor yuklab olinmoqda...")
        output_template = os.path.join(DOWNLOAD_DIR, f"{message.from_user.id}_%(id)s.%(ext)s")
        ydl_opts = {'outtmpl': output_template, 'format': 'best[ext=mp4]/best', 'max_filesize': 50 * 1024 * 1024, 'quiet': True, 'socket_timeout': 10}

        filename = None
        try:
            loop = asyncio.get_running_loop()
            def download():
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    return ydl.prepare_filename(info)

            filename = await loop.run_in_executor(None, download)
            await message.answer_video(video=FSInputFile(filename), caption="✅ Marhamat, siz so'ragan video!\n\nBu bot @ConBuilder_Bot orqali yaratilgan")
            await wait_msg.delete()
        except Exception:
            await wait_msg.edit_text("❌ Videoni yuklab bo'lmadi. Havolani tekshiring.")
        finally:
            if filename and os.path.exists(filename):
                try: os.remove(filename)
                except: pass

    @router.callback_query(F.data == "ch_cabinet")
    async def ch_cabinet(call: CallbackQuery, bot: Bot):
        cursor.execute("SELECT balance FROM child_users WHERE bot_token = ? AND user_id = ?", (bot.token, call.from_user.id))
        balance = cursor.fetchone()[0] or 0
        text = f"👤 <b>Shaxsiy Kabinet</b>\n\n🆔 ID: <code>{call.from_user.id}</code>\n💰 Balans: <b>{balance:,} so'm</b>"
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💳 Hisobni to'ldirish", callback_data="ch_topup")], [InlineKeyboardButton(text="🔙 Orqaga", callback_data="ch_cancel")]])
        try: await call.message.delete()
        except: pass
        await call.message.answer(text, reply_markup=kb, parse_mode="HTML")

    @router.callback_query(F.data == "ch_topup")
    async def ch_topup(call: CallbackQuery, state: FSMContext):
        try: await call.message.delete()
        except: pass
        await call.message.answer("💳 Hisobni to'ldirish uchun summani raqamlarda kiriting:", reply_markup=get_child_cancel_menu())
        await state.set_state(ChildTopupState.waiting_for_amount)

    @router.message(ChildTopupState.waiting_for_amount)
    async def ch_topup_amount(message: Message, state: FSMContext, bot: Bot):
        if not message.text.isdigit(): return await message.answer("Faqat raqam kiriting!")
        amount = int(message.text)
        await state.update_data(amount=amount)
        cursor.execute("SELECT card, card_owner FROM child_settings WHERE bot_token = ?", (bot.token,))
        res_card = cursor.fetchone()
        card, owner = (res_card[0], res_card[1]) if res_card else ('Kiritilmagan', '-')
        await message.answer(f"💳 Karta: <code>{card}</code> ({owner})\nSumma: <b>{amount:,} so'm</b>\n\nTo'lov chekini rasm ko'rinishida yuboring.", reply_markup=get_child_cancel_menu(), parse_mode="HTML")
        await state.set_state(ChildTopupState.waiting_for_receipt)

    @router.message(ChildTopupState.waiting_for_receipt, F.photo)
    async def ch_topup_receipt(message: Message, state: FSMContext, bot: Bot):
        data = await state.get_data()
        cursor.execute("SELECT user_id FROM bots WHERE token = ?", (bot.token,))
        owner_id = cursor.fetchone()[0]
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"ch_t_app_{message.from_user.id}_{data['amount']}"), InlineKeyboardButton(text="❌ Rad", callback_data=f"ch_t_rej_{message.from_user.id}")]])
        await bot.send_photo(owner_id, message.photo[-1].file_id, caption=f"🧾 Yangi to'lov!\nFoydalanuvchi ID: <code>{message.from_user.id}</code>\nSumma: {data['amount']:,} so'm", reply_markup=kb, parse_mode="HTML")
        await message.answer("⏳ Chekingiz adminga yuborildi. Tasdiqlanishini kuting.")
        await state.clear()

    @router.callback_query(F.data.startswith("ch_t_app_"))
    async def approve_child_topup(call: CallbackQuery, bot: Bot):
        _, _, _, uid, amount = call.data.split("_")
        cursor.execute("UPDATE child_users SET balance = balance + ? WHERE bot_token = ? AND user_id = ?", (int(amount), bot.token, int(uid)))
        conn.commit()
        await call.message.edit_caption(caption=f"{call.message.caption}\n\n✅ Tasdiqlandi!")
        try: await bot.send_message(int(uid), f"✅ Balansingizga {int(amount):,} so'm qo'shildi!")
        except: pass

    @router.callback_query(F.data.startswith("ch_t_rej_"))
    async def reject_child_topup(call: CallbackQuery, bot: Bot):
        _, _, _, uid = call.data.split("_")
        await call.message.edit_caption(caption=f"{call.message.caption}\n\n❌ Rad etildi!")
        try: await bot.send_message(int(uid), "❌ To'lov rad etildi.")
        except: pass

    @router.callback_query(F.data == "ch_cancel")
    async def ch_cancel(call: CallbackQuery, state: FSMContext, bot: Bot):
        await state.clear()
        try: await call.message.delete()
        except: pass
        cursor.execute("SELECT user_id FROM bots WHERE token = ?", (bot.token,))
        is_admin = (call.from_user.id == cursor.fetchone()[0])
        await send_child_start_menu(call.message, bot, is_admin)

    return router

async def run_child_bot(token: str):
    child_bot = Bot(token=token)
    child_dp = Dispatcher()
    child_dp.include_router(create_child_router())
    backoff = 1.0
    while True:
        try:
            await child_bot.delete_webhook(drop_pending_updates=True)
            await child_dp.start_polling(child_bot, handle_signals=False)
            break
        except TelegramConflictError:
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.5, 60.0)
        except Exception:
            await asyncio.sleep(5)

# ==================== ASOSIY BUILDER BOT ROUTERI ====================
async def is_subscribed(user_id: int):
    cursor.execute("SELECT value FROM settings WHERE key = 'sub_channel'")
    row = cursor.fetchone()
    channel = row[0] if row else 'yoq'
    if channel.lower() == 'yoq': return True 
    try:
        member = await main_bot.get_chat_member(chat_id=channel, user_id=user_id)
        return member.status in ['member', 'administrator', 'creator']
    except: return False

async def send_main_menu_to_user(message: Message):
    cursor.execute("SELECT value FROM settings WHERE key = 'menu_image'")
    row = cursor.fetchone()
    caption = "✨ **Assalomu alaykum! Bot konstruktoriga xush kelibsiz.**\n\nO'z botingizni yaratish yoki boshqarish uchun quyidagi menyudan foydalaning:"
    if row and row[0]: await message.answer_photo(photo=row[0], caption=caption, reply_markup=get_main_menu(), parse_mode="HTML")
    elif os.path.exists("image.png"): await message.answer_photo(photo=FSInputFile("image.png"), caption=caption, reply_markup=get_main_menu(), parse_mode="HTML")
    else: await message.answer(caption, reply_markup=get_main_menu(), parse_mode="HTML")

@dp.message(CommandStart())
async def start_command(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    cursor.execute("INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, ?)", (user_id, 0))
    conn.commit()
    if user_id == ADMIN_ID: 
        text, kb = get_admin_menu()
        return await message.answer(text, reply_markup=kb, parse_mode="HTML")
    if not await is_subscribed(user_id):
        cursor.execute("SELECT value FROM settings WHERE key = 'sub_channel'")
        row_sub = cursor.fetchone()
        channel = row_sub[0] if row_sub else 'yoq'
        return await message.answer("🛑 Botdan foydalanish uchun quyidagi kanalga obuna bo'ling:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📢 Kanalga obuna bo'lish", url=f"https://t.me/{channel.replace('@', '')}")],
            [InlineKeyboardButton(text="✅ Obunani tekshirish", callback_data="check_sub")]
        ]), parse_mode="HTML")
    await send_main_menu_to_user(message)

@dp.callback_query(F.data == "admin_stats")
async def admin_stats_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    cursor.execute("SELECT COUNT(*) FROM users")
    total_users = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM bots")
    total_bots = cursor.fetchone()[0]
    text = f"📊 **Statistika:**\n\n👤 Jami foydalanuvchilar: <b>{total_users}</b>\n🤖 Jami yaratilgan botlar: <b>{total_bots}</b>"
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Orqaga", callback_data="cancel_action")]]), parse_mode="HTML")

@dp.callback_query(F.data == "admin_news")
async def admin_news_handler(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID: return
    try: await call.message.delete()
    except: pass
    await call.message.answer("📢 Barcha foydalanuvchilarga yuboriladigan xabar matnini kiriting:", reply_markup=get_cancel_menu())
    await state.set_state(AdminState.waiting_for_broadcast)

@dp.message(AdminState.waiting_for_broadcast)
async def process_broadcast(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    cursor.execute("SELECT user_id FROM users")
    users = cursor.fetchall()
    await message.answer(f"📤 Xabar yuborish boshlandi ({len(users)} ta foydalanuvchi)...")
    success = 0
    for (uid,) in users:
        try:
            await main_bot.copy_message(chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id)
            success += 1
            await asyncio.sleep(0.05)
        except: pass
    await message.answer(f"✅ Xabar muvaffaqiyatli yuborildi! (Yetib bordi: {success} ta)")
    await state.clear()

@dp.callback_query(F.data == "admin_set_card")
async def admin_set_card_handler(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID: return
    try: await call.message.delete()
    except: pass
    await call.message.answer("💳 Yangi karta raqamini kiriting:", reply_markup=get_cancel_menu())
    await state.set_state(AdminState.waiting_for_card_number)

@dp.message(AdminState.waiting_for_card_number)
async def process_admin_card(message: Message, state: FSMContext):
    cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('pay_card', ?)", (message.text.strip(),))
    conn.commit()
    await message.answer("💳 Karta egasining ismini kiriting:")
    await state.set_state(AdminState.waiting_for_card_owner)

@dp.message(AdminState.waiting_for_card_owner)
async def process_admin_card_owner(message: Message, state: FSMContext):
    cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('pay_owner', ?)", (message.text.strip(),))
    conn.commit()
    await message.answer("✅ To'lov kartasi muvaffaqiyatli yangilandi!", reply_markup=get_cancel_menu())
    await state.clear()

@dp.callback_query(F.data == "admin_change_image")
async def admin_change_image(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID: return
    try: await call.message.delete()
    except: pass
    await call.message.answer("🖼 Asosiy menyu uchun yangi rasm yuboring:", reply_markup=get_cancel_menu())
    await state.set_state(AdminState.waiting_for_image)

@dp.message(AdminState.waiting_for_image, F.photo)
async def process_admin_image(message: Message, state: FSMContext):
    cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('menu_image', ?)", (message.photo[-1].file_id,))
    conn.commit()
    await message.answer("✅ Menyu rasmi saqlandi!", reply_markup=get_cancel_menu())
    await state.clear()

@dp.callback_query(F.data == "admin_sub")
async def admin_sub_handler(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID: return
    try: await call.message.delete()
    except: pass
    await call.message.answer("🔗 Majburiy obuna kanali (@username yoki 'yoq'):", reply_markup=get_cancel_menu())
    await state.set_state(AdminState.waiting_for_sub_channel)

@dp.message(AdminState.waiting_for_sub_channel)
async def process_admin_sub(message: Message, state: FSMContext):
    cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('sub_channel', ?)", (message.text.strip(),))
    conn.commit()
    await message.answer("✅ Majburiy obuna sozlandi!", reply_markup=get_cancel_menu())
    await state.clear()

@dp.callback_query(F.data == "admin_manage_balance")
async def admin_manage_balance(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID: return
    try: await call.message.delete()
    except: pass
    await call.message.answer("👤 Foydalanuvchi Telegram ID raqamini kiriting:", reply_markup=get_cancel_menu())
    await state.set_state(AdminState.waiting_for_user_id)

@dp.message(AdminState.waiting_for_user_id)
async def process_manage_uid(message: Message, state: FSMContext):
    if not message.text.isdigit(): return await message.answer("Faqat raqam kiriting!")
    await state.update_data(target_uid=int(message.text))
    await message.answer("💰 Qo'shiladigan yoki ayiriladigan summani kiriting (masalan: <code>50000</code> yoki <code>-20000</code>):", reply_markup=get_cancel_menu(), parse_mode="HTML")
    await state.set_state(AdminState.waiting_for_user_balance)

@dp.message(AdminState.waiting_for_user_balance)
async def process_manage_balance_final(message: Message, state: FSMContext):
    try:
        val = int(message.text)
        data = await state.get_data()
        uid = data.get("target_uid")
        cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (val, uid))
        conn.commit()
        await message.answer(f"✅ Foydalanuvchi (ID: {uid}) balansi muvaffaqiyatli yangilandi!", reply_markup=get_cancel_menu())
    except Exception as e:
        await message.answer(f"❌ Xatolik: {e}")
    await state.clear()

@dp.callback_query(F.data == "admin_to_user")
async def admin_to_user_handler(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    try: await call.message.delete()
    except: pass
    await send_main_menu_to_user(call.message)

@dp.callback_query(F.data == "open_create_bot_menu")
async def open_create_bot_menu(call: CallbackQuery):
    try: await call.message.delete()
    except: pass
    await call.message.answer("🤖 Bot turini tanlang:", reply_markup=get_bot_types_menu())

@dp.callback_query(F.data == "create_stars")
async def create_stars_handler(call: CallbackQuery, state: FSMContext):
    try: await call.message.delete()
    except: pass
    await call.message.answer("⭐️ Stars & Premium bot uchun token yuboring (Narxi: 30,000 so'm/oy):", reply_markup=get_cancel_menu())
    await state.update_data(creating_bot_type="Stars/Premium")
    await state.set_state(BotCreateState.waiting_for_token)

@dp.callback_query(F.data == "create_aloqa")
async def create_aloqa_handler(call: CallbackQuery, state: FSMContext):
    try: await call.message.delete()
    except: pass
    await call.message.answer("💬 Aloqa bot uchun token yuboring (Narxi: 15,000 so'm/oy):", reply_markup=get_cancel_menu())
    await state.update_data(creating_bot_type="Aloqa Bot")
    await state.set_state(BotCreateState.waiting_for_token)

@dp.callback_query(F.data == "create_save")
async def create_save_handler(call: CallbackQuery, state: FSMContext):
    try: await call.message.delete()
    except: pass
    await call.message.answer("📥 Save Bot uchun token yuboring (Narxi: 25,000 so'm/oy):", reply_markup=get_cancel_menu())
    await state.update_data(creating_bot_type="Save Bot")
    await state.set_state(BotCreateState.waiting_for_token)

@dp.message(BotCreateState.waiting_for_token)
async def process_new_bot_token(message: Message, state: FSMContext):
    token = message.text.strip()
    if not re.match(r"^\d+:[A-Za-z0-9_-]{35,}$", token): return await message.answer("❌ Xato token!")
    wait = await message.answer("⏳ Tekshirilmoqda...")
    try:
        temp = Bot(token=token)
        username = (await temp.get_me()).username
        await temp.session.close()
        data = await state.get_data()
        b_type = data.get("creating_bot_type", "Stars/Premium")
        trial = int(time.time()) + 86400
        cursor.execute("INSERT INTO bots (user_id, token, bot_username, bot_type, status, trial_end) VALUES (?, ?, ?, ?, ?, ?)", 
                       (message.from_user.id, token, username, b_type, "Sinov", trial))
        cursor.execute("INSERT OR IGNORE INTO child_settings (bot_token) VALUES (?)", (token,))
        conn.commit()
        if token in active_child_tasks: active_child_tasks[token].cancel()
        active_child_tasks[token] = asyncio.create_task(run_child_bot(token))
        await wait.edit_text(f"✅ Bot muvaffaqiyatli ishga tushdi: @{username}", reply_markup=get_cancel_menu())
        await state.clear()
    except Exception as e: await wait.edit_text(f"❌ Xatolik: {e}")

@dp.callback_query(F.data == "my_bots")
async def my_bots_handler(call: CallbackQuery):
    try: await call.message.delete()
    except: pass
    cursor.execute("SELECT id, bot_username, bot_type, status FROM bots WHERE user_id = ?", (call.from_user.id,))
    bots = cursor.fetchall()
    if not bots: return await call.message.answer("Sizda hali botlar yo'q.", reply_markup=get_cancel_menu())
    kb = [[InlineKeyboardButton(text=f"@{b[1]} ({b[2]})", url=f"https://t.me/{b[1]}")] for b in bots]
    kb.append([InlineKeyboardButton(text="🔙 Orqaga", callback_data="cancel_action")])
    await call.message.answer("📂 Sizning botlaringiz:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

@dp.callback_query(F.data == "add_balance")
async def add_balance_start(call: CallbackQuery, state: FSMContext):
    try: await call.message.delete()
    except: pass
    await call.message.answer("💳 Hisobni to'ldirish uchun summani kiriting:", reply_markup=get_cancel_menu())
    await state.set_state(PaymentState.waiting_for_amount)

@dp.message(PaymentState.waiting_for_amount)
async def process_payment_amount(message: Message, state: FSMContext):
    if not message.text.isdigit(): return await message.answer("Faqat raqam kiriting!")
    await state.update_data(amount=int(message.text))
    cursor.execute("SELECT value FROM settings WHERE key = 'pay_card'")
    card = cursor.fetchone()[0] or ''
    cursor.execute("SELECT value FROM settings WHERE key = 'pay_owner'")
    owner = cursor.fetchone()[0] or ''
    await message.answer(f"💳 Karta: <code>{card} ({owner})</code>\n\nTo'lov chekini rasm ko'rinishida yuboring.", reply_markup=get_cancel_menu(), parse_mode="HTML")
    await state.set_state(PaymentState.waiting_for_receipt)

@dp.message(PaymentState.waiting_for_receipt, F.photo)
async def process_payment_receipt(message: Message, state: FSMContext):
    data = await state.get_data()
    amount, uid = data.get("amount"), message.from_user.id
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"approve_{uid}_{amount}"), InlineKeyboardButton(text="❌ Rad", callback_data=f"reject_{uid}")]])
    await main_bot.send_photo(ADMIN_ID, message.photo[-1].file_id, caption=f"🧾 To'lov! ID: <code>{uid}</code>\nSumma: {amount:,} so'm", reply_markup=kb, parse_mode="HTML")
    await message.answer("⏳ Chek adminga yuborildi.")
    await state.clear()

@dp.callback_query(F.data.startswith("approve_"))
async def approve_payment(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    _, uid, amount = call.data.split("_")
    cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (int(amount), int(uid)))
    conn.commit()
    try: await call.message.edit_caption(caption=f"{call.message.caption}\n\n✅ Tasdiqlandi!")
    except: pass
    try: await main_bot.send_message(int(uid), f"✅ Balansingizga {int(amount):,} so'm qo'shildi!")
    except: pass

@dp.callback_query(F.data.startswith("reject_"))
async def reject_payment(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    _, uid = call.data.split("_")
    try: await call.message.edit_caption(caption=f"{call.message.caption}\n\n❌ Rad etildi!")
    except: pass
    try: await main_bot.send_message(int(uid), "❌ To'lov rad etildi.")
    except: pass

@dp.callback_query(F.data == "help_guide")
async def help_guide_handler(call: CallbackQuery):
    try: await call.message.delete()
    except: pass
    await call.message.answer("📞 Yordam va savollar bo'yicha @xlemann ga murojaat qiling.", reply_markup=get_cancel_menu())

@dp.callback_query(F.data == "cancel_action")
async def cancel(call: CallbackQuery, state: FSMContext):
    await state.clear()
    try: await call.message.delete()
    except: pass
    if call.from_user.id == ADMIN_ID: 
        text, kb = get_admin_menu()
        await call.message.answer(text, reply_markup=kb, parse_mode="HTML")
    else: await send_main_menu_to_user(call.message)

async def check_bots_status():
    while True:
        await asyncio.sleep(60)

async def main():
    print("ConBuilder (Bot Konstruktori) ishga tushmoqda...")
    await main_bot.delete_webhook(drop_pending_updates=True)
    asyncio.create_task(check_bots_status())
    cursor.execute("SELECT token FROM bots WHERE status IN ('Faol', 'Sinov')")
    for (t,) in cursor.fetchall():
        if t not in active_child_tasks:
            active_child_tasks[t] = asyncio.create_task(run_child_bot(t))
    print("Barcha botlar va zamonaviy menyular muvaffaqiyatli ishga tushirildi!")
    await dp.start_polling(main_bot, handle_signals=False)

if __name__ == "__main__":
    try: asyncio.run(main())
    except KeyboardInterrupt: print("To'xtatildi.")
