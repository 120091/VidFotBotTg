"""Дополнительные строки интерфейса (ru/en; остальные языки берут en).

install() вызывается в конце services/i18n.py и дополняет словари STRINGS.
Оформление: <b>жирный</b> — заголовки и значения, <i>курсив</i> — пояснения,
<code>моно</code> — ID и ссылки, <u>подчёркнутый</u> — важное, <s>зачёркнутый</s> — старое,
<tg-spoiler>спойлер</tg-spoiler> — скрытое, <blockquote> — цитаты/описания.
"""

RU = {
    "btn_shop": "🛍 Магазин",
    "feat_off": "🚧 Извините, эта функция сейчас недоступна.",
    "shop_page": ("🛍 <b>Магазин NEXORA</b>\n"
                  "━━━━━━━━━━━━━━\n"
                  "{role}"
                  "🪙 Баланс: <b>{balance} NC</b>\n"
                  "💎 VIP: {vip}\n"
                  "━━━━━━━━━━━━━━\n"
                  "<i>Монеты, VIP и поддержка — оплата звёздами через Nexora Pay или криптой прямо здесь.</i>"),
    "shop_vip_on": "<b>активен до {until}</b>",
    "shop_vip_off": "не активен",
    "btn_shop_nc": "🪙 Пополнить монеты",
    "btn_shop_vip": "💎 VIP на {days} дн. — {stars} ⭐",
    "btn_shop_donate": "❤️ Поддержать проект",
    "shop_nc_page": ("🪙 <b>Пополнение монет</b>\n\n"
                     "Баланс: <b>{balance} NC</b>\n"
                     "<i>Оплата Telegram Stars в боте Nexora Pay. Монеты придут сразу после оплаты.</i>"),
    "shop_nc_empty": "Пакетов пока нет.",
    "shop_soon_card": "",
}
EN = {
    "btn_shop": "🛍 Shop",
    "feat_off": "🚧 Sorry, this feature is currently unavailable.",
    "shop_page": ("🛍 <b>NEXORA Shop</b>\n"
                  "━━━━━━━━━━━━━━\n"
                  "{role}"
                  "🪙 Balance: <b>{balance} NC</b>\n"
                  "💎 VIP: {vip}\n"
                  "━━━━━━━━━━━━━━\n"
                  "<i>Coins, VIP and support — pay with Stars via Nexora Pay or with crypto right here.</i>"),
    "shop_vip_on": "<b>active until {until}</b>",
    "shop_vip_off": "inactive",
    "btn_shop_nc": "🪙 Top up coins",
    "btn_shop_vip": "💎 VIP for {days} days — {stars} ⭐",
    "btn_shop_donate": "❤️ Support the project",
    "shop_nc_page": ("🪙 <b>Top up coins</b>\n\n"
                     "Balance: <b>{balance} NC</b>\n"
                     "<i>Pay with Telegram Stars in the Nexora Pay bot. Coins arrive right after payment.</i>"),
    "shop_nc_empty": "No packages yet.",
    "shop_soon_card": "",
}


def install(strings):
    strings["ru"].update(RU)
    strings.setdefault("en", {}).update(EN)
