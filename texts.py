D = "━━━━━━━━━━━━━━━"

T = {
    "ru": {
        "choose_lang": "🌐 <b>Выберите язык</b>\nChoose your language 👇",
        "default_greeting": "👋 Добро пожаловать в магазин!\n\n🛍 Выберите нужный раздел ниже 👇",
        "default_support": "🆘 Поддержка\n\nЕсть вопрос или проблема с заказом? Напишите нам, и мы ответим как можно скорее.",
        "btn_shop": "🛒 Магазин",
        "btn_profile": "👤 Мой профиль",
        "btn_lang": "🌐 Язык",
        "btn_support": "🆘 Поддержка",
        "kb_hint": "⌨️ Меню внизу экрана",
        "btn_back": "⬅️ Назад",
        "btn_home": "🏠 В меню",
        "btn_cancel": "❌ Отмена",
        "btn_ticket": "✍️ Написать сообщение",
        "btn_write": "💬 Связаться напрямую",
        "support_prompt": (
            "✍️ <b>Сообщение в поддержку</b>\n" + D + "\n"
            "Напишите ваш вопрос одним сообщением (можно с фото или файлом).\n"
            "Ответ придёт прямо сюда, в бота."
        ),
        "support_sent": "✅ <b>Сообщение отправлено!</b>\nМы ответим вам здесь, в боте.",
        "support_fail": "❌ Не удалось отправить сообщение. Попробуйте позже.",
        "support_reply_header": "💬 <b>Ответ поддержки:</b>",
        "shop_title": "🛒 <b>Магазин</b>\n" + D + "\nВыберите товар 👇",
        "shop_empty": "🛒 <b>Магазин</b>\n" + D + "\nПока здесь пусто. Загляните позже 🙌",
        "product_card": (
            "🛍 <b>{name}</b>\n" + D + "\n{desc}"
            "💰 <b>Цена:</b> ⭐ {stars}  •  💲 {usd}\n\n"
            "👇 Выберите способ оплаты"
        ),
        "pay_stars": "⭐ Telegram Stars",
        "pay_crypto": "🪙 CryptoBot",
        "pay_ton": "💎 TON (на адрес)",
        "pay_usdt": "💵 USDT (на адрес)",
        "unavailable": "Недоступно",
        "crypto_invoice": (
            "🪙 <b>Оплата через CryptoBot</b>\n" + D + "\n"
            "🧾 Заказ: <b>#{id}</b>\n💲 К оплате: <b>${amount}</b>\n\n"
            "1️⃣ Нажмите «Оплатить»\n2️⃣ После оплаты нажмите «Проверить оплату»"
        ),
        "crypto_err": "Не удалось создать счёт. Попробуйте позже.",
        "btn_pay_link": "💳 Оплатить",
        "btn_check": "🔄 Проверить оплату",
        "btn_paid": "✅ Я оплатил",
        "not_paid_yet": "Оплата пока не найдена.",
        "manual_pay": (
            "💳 <b>Оплата {coin}</b>\n" + D + "\n"
            "🧾 Заказ: <b>#{id}</b>\n💲 Сумма: <b>${amount}</b>\n"
            "<i>Оплатите эквивалент в {coin} по текущему курсу</i>\n\n"
            "📬 Адрес{net}:\n<code>{addr}</code>\n\n"
            "После перевода нажмите «Я оплатил» и пришлите хэш транзакции или скриншот."
        ),
        "send_proof": "📎 Отправьте хэш транзакции или скриншот перевода одним сообщением.\n/cancel для отмены.",
        "proof_sent": "✅ <b>Отправлено на проверку.</b>\nМы сообщим, когда оплата будет подтверждена.",
        "order_paid": "✅ <b>Заказ #{id} оплачен!</b>\nАдминистратор скоро выдаст вам товар.",
        "order_status": "Статус заказа #{id}: {status}",
        "delivery_header": "📦 <b>Ваш заказ #{id}</b>",
        "order_rejected": "❌ Оплата заказа #{id} не подтверждена. Если это ошибка, обратитесь в поддержку.",
        "profile": (
            "👤 <b>Мой профиль</b>\n" + D + "\n"
            "🆔 ID: <code>{id}</code>\n"
            "📛 Имя: {name}\n"
            "🌐 Язык: {language}\n"
            "🛒 Оплаченных заказов: <b>{count}</b>\n\n"
            "📋 <b>Последние заказы</b>\n{orders}"
        ),
        "status": {
            "pending": "⏳ ожидает оплаты",
            "review": "🔎 на проверке",
            "paid": "💰 оплачен",
            "delivered": "✅ выдан",
            "rejected": "❌ отклонён",
        },
    },
    "en": {
        "choose_lang": "🌐 <b>Выберите язык</b>\nChoose your language 👇",
        "default_greeting": "👋 Welcome to the shop!\n\n🛍 Choose a section below 👇",
        "default_support": "🆘 Support\n\nHave a question or a problem with an order? Write to us and we will reply as soon as possible.",
        "btn_shop": "🛒 Shop",
        "btn_profile": "👤 My profile",
        "btn_lang": "🌐 Language",
        "btn_support": "🆘 Support",
        "kb_hint": "⌨️ Menu is at the bottom",
        "btn_back": "⬅️ Back",
        "btn_home": "🏠 Menu",
        "btn_cancel": "❌ Cancel",
        "btn_ticket": "✍️ Send a message",
        "btn_write": "💬 Contact directly",
        "support_prompt": (
            "✍️ <b>Message to support</b>\n" + D + "\n"
            "Write your question in one message (photo or file is fine).\n"
            "The reply will arrive right here in the bot."
        ),
        "support_sent": "✅ <b>Message sent!</b>\nWe will reply to you here in the bot.",
        "support_fail": "❌ Could not send the message. Please try later.",
        "support_reply_header": "💬 <b>Support reply:</b>",
        "shop_title": "🛒 <b>Shop</b>\n" + D + "\nChoose a product 👇",
        "shop_empty": "🛒 <b>Shop</b>\n" + D + "\nNothing here yet. Check back later 🙌",
        "product_card": (
            "🛍 <b>{name}</b>\n" + D + "\n{desc}"
            "💰 <b>Price:</b> ⭐ {stars}  •  💲 {usd}\n\n"
            "👇 Choose a payment method"
        ),
        "pay_stars": "⭐ Telegram Stars",
        "pay_crypto": "🪙 CryptoBot",
        "pay_ton": "💎 TON (to address)",
        "pay_usdt": "💵 USDT (to address)",
        "unavailable": "Unavailable",
        "crypto_invoice": (
            "🪙 <b>Pay with CryptoBot</b>\n" + D + "\n"
            "🧾 Order: <b>#{id}</b>\n💲 Amount: <b>${amount}</b>\n\n"
            "1️⃣ Press “Pay”\n2️⃣ After paying press “Check payment”"
        ),
        "crypto_err": "Could not create the invoice. Please try later.",
        "btn_pay_link": "💳 Pay",
        "btn_check": "🔄 Check payment",
        "btn_paid": "✅ I have paid",
        "not_paid_yet": "Payment not found yet.",
        "manual_pay": (
            "💳 <b>Pay with {coin}</b>\n" + D + "\n"
            "🧾 Order: <b>#{id}</b>\n💲 Amount: <b>${amount}</b>\n"
            "<i>Pay the {coin} equivalent at the current rate</i>\n\n"
            "📬 Address{net}:\n<code>{addr}</code>\n\n"
            "After the transfer press “I have paid” and send the transaction hash or a screenshot."
        ),
        "send_proof": "📎 Send the transaction hash or a screenshot in one message.\n/cancel to abort.",
        "proof_sent": "✅ <b>Sent for review.</b>\nWe will notify you once the payment is confirmed.",
        "order_paid": "✅ <b>Order #{id} is paid!</b>\nThe admin will deliver your item soon.",
        "order_status": "Order #{id} status: {status}",
        "delivery_header": "📦 <b>Your order #{id}</b>",
        "order_rejected": "❌ Payment for order #{id} was not confirmed. If this is a mistake, contact support.",
        "profile": (
            "👤 <b>My profile</b>\n" + D + "\n"
            "🆔 ID: <code>{id}</code>\n"
            "📛 Name: {name}\n"
            "🌐 Language: {language}\n"
            "🛒 Paid orders: <b>{count}</b>\n\n"
            "📋 <b>Recent orders</b>\n{orders}"
        ),
        "status": {
            "pending": "⏳ awaiting payment",
            "review": "🔎 under review",
            "paid": "💰 paid",
            "delivered": "✅ delivered",
            "rejected": "❌ rejected",
        },
    },
}


def t(lang, key, /, **kw):
    val = T.get(lang, T["ru"]).get(key, T["ru"].get(key, key))
    return val.format(**kw) if kw and isinstance(val, str) else val
