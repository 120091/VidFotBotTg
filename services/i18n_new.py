"""Новые строки (профиль 2.0, рефералы-цели, топы, команды, японский)."""

RU = {
    "btn_games": "🎮 Игры", "cmd_games": "Игры на монеты",
    "mirrors_page": "🪞 <b>Зеркала Nexora</b>\n\nЕсли основной бот недоступен, платформа продолжает работать через зеркала: база, баланс и контент общие.\n\n{list}\n\n🚀 Создай <b>своё зеркало</b>: пришли токен своего бота — и он станет точной копией NEXORA. Ты получаешь монеты за каждого пользователя и за оплаты в нём.",
    "btn_mirror_submit": "🪞 Создать своё зеркало",
    "profile2": (
        "👤 <b>{name}</b>{badge}\n<code>{uid}</code>\n\n"
        "⭐ Уровень <b>{level}</b> · <i>{title}</i>\n{bar}\n"
        "🏆 Место в топе опыта: <b>{rank}</b>\n\n"
        "🪙 Баланс: <b>{balance} NC</b>\n"
        "👀 Просмотрено: <u>{views}</u> · 📸 {pv} · 🎬 {vv}\n"
        "📤 Загружено: <u>{up}</u> · принято <b>{ap}</b>\n"
        "👥 Друзей: <u>{friends}</u> · заработано с рефералов <b>{refnc} NC</b>\n"
        "{vip}\n"
        "🗓 С нами: <b>{days}</b> дн.\n\n"
        "🔗 <code>{link}</code>"),
    "lvl_titles": "Новичок|Зритель|Знаток|Ценитель|Эксперт|Мастер|Легенда",
    "btn_profile_refs": "👥 Мои рефералы",
    "top_xp": "⭐ Опыт",
    "top_rich": "💰 Богатые",
    "top_vip_viewers_note": "\n\n💎 Топ-{n} зрителей недели получают VIP на {days} дн.",
    "refs_goals_title": "\n🎯 <b>Цели по друзьям</b>",
    "refs_goal_done": "✅ {n} друзей — <s>+{reward} NC</s>",
    "refs_goal_todo": "▫️ {n} друзей — <b>+{reward} NC</b>",
    "refs_goal_next": "\n➡️ До следующей цели: <b>{left}</b> (+{reward} NC)",
    "refs_goal_all": "\n🏁 Все цели выполнены!",
    "refs_goal_note": "<i>Активный друг — тот, кто посмотрел {n} материала(ов).</i>",
    "refs_page2": (
        "👥 <b>Рефералы</b>\n\n🔗 Твоя ссылка:\n<code>{link}</code>\n\n"
        "👤 Приглашено: <b>{total}</b> · активных: <b>{active}</b>\n"
        "💰 Заработано: <b>{earned} NC</b>\n"
        "🎁 За каждого друга: <b>+{reward} NC</b>, друг получает +1 NC{event}\n{goals}"),
    "support_page2": "🆘 <b>Поддержка</b>\n\nНажми кнопку и опиши проблему одним сообщением — ответим здесь.",
    "btn_support_write": "✍️ Описать проблему",
    "complaint_by": "🚩 Жалоба на материал #{cid}\n👤 Пожаловался: {who} (<code>{rid}</code>)\n📝 Всего жалоб: {total}",
    "reports_off": "Жалобы сейчас отключены.",
    "cmd_start": "Перезапуск / главное меню", "cmd_menu": "☰ Меню: показать / убрать панель",
    "cmd_cancel": "Отменить текущее действие", "cmd_profile": "Мой профиль",
    "cmd_watch": "Смотреть контент", "cmd_upload": "Отправить контент",
    "cmd_shop": "Магазин", "cmd_refs": "Рефералы", "cmd_tops": "Топы",
    "cmd_tasks": "Задания", "cmd_promo": "Ввести промокод", "cmd_lang": "Сменить язык",
    "cmd_support": "Поддержка", "cmd_vip": "VIP",
    "cmd_admin": "Панель управления", "cmd_queue": "Очередь модерации",
    "cmd_stats": "Статистика", "cmd_emoji": "Анимированные эмодзи", "cmd_addadmin": "Добавить админа",
    "cmd_mybots": "Моё зеркало (свой бот)", "cmd_help": "Что умеет бот", "cmd_chat": "Режим просмотра в чате",
}
EN = {
    "btn_games": "🎮 Games", "cmd_games": "Coin games",
    "mirrors_page": "🪞 <b>Nexora mirrors</b>\n\nIf the main bot is unavailable, the platform keeps working through mirrors: database, balance and content are shared.\n\n{list}\n\n🚀 Create <b>your own mirror</b>: send your bot's token and it becomes an exact copy of NEXORA. You earn coins for every user and every payment in it.",
    "btn_mirror_submit": "🪞 Create your mirror",
    "profile2": (
        "👤 <b>{name}</b>{badge}\n<code>{uid}</code>\n\n"
        "⭐ Level <b>{level}</b> · <i>{title}</i>\n{bar}\n"
        "🏆 XP rank: <b>{rank}</b>\n\n"
        "🪙 Balance: <b>{balance} NC</b>\n"
        "👀 Viewed: <u>{views}</u> · 📸 {pv} · 🎬 {vv}\n"
        "📤 Uploaded: <u>{up}</u> · approved <b>{ap}</b>\n"
        "👥 Friends: <u>{friends}</u> · earned from referrals <b>{refnc} NC</b>\n"
        "{vip}\n"
        "🗓 With us: <b>{days}</b> days\n\n"
        "🔗 <code>{link}</code>"),
    "lvl_titles": "Newcomer|Viewer|Connoisseur|Fan|Expert|Master|Legend",
    "btn_profile_refs": "👥 My referrals",
    "top_xp": "⭐ XP",
    "top_rich": "💰 Richest",
    "top_vip_viewers_note": "\n\n💎 The top {n} viewers of the week get VIP for {days} days.",
    "refs_goals_title": "\n🎯 <b>Friend goals</b>",
    "refs_goal_done": "✅ {n} friends — <s>+{reward} NC</s>",
    "refs_goal_todo": "▫️ {n} friends — <b>+{reward} NC</b>",
    "refs_goal_next": "\n➡️ To the next goal: <b>{left}</b> (+{reward} NC)",
    "refs_goal_all": "\n🏁 All goals completed!",
    "refs_goal_note": "<i>An active friend has viewed {n} item(s).</i>",
    "refs_page2": (
        "👥 <b>Referrals</b>\n\n🔗 Your link:\n<code>{link}</code>\n\n"
        "👤 Invited: <b>{total}</b> · active: <b>{active}</b>\n"
        "💰 Earned: <b>{earned} NC</b>\n"
        "🎁 For each friend: <b>+{reward} NC</b>, your friend gets +1 NC{event}\n{goals}"),
    "support_page2": "🆘 <b>Support</b>\n\nTap the button and describe the problem in one message — we'll reply here.",
    "btn_support_write": "✍️ Describe the problem",
    "complaint_by": "🚩 Complaint about item #{cid}\n👤 Reported by: {who} (<code>{rid}</code>)\n📝 Total complaints: {total}",
    "reports_off": "Reports are currently disabled.",
    "cmd_start": "Restart / main menu", "cmd_menu": "☰ Menu: show / hide panel",
    "cmd_cancel": "Cancel current action", "cmd_profile": "My profile",
    "cmd_watch": "Watch content", "cmd_upload": "Upload content",
    "cmd_shop": "Shop", "cmd_refs": "Referrals", "cmd_tops": "Top charts",
    "cmd_tasks": "Tasks", "cmd_promo": "Enter promo code", "cmd_lang": "Change language",
    "cmd_support": "Support", "cmd_vip": "VIP",
    "cmd_admin": "Control panel", "cmd_queue": "Moderation queue",
    "cmd_stats": "Statistics", "cmd_emoji": "Animated emoji", "cmd_addadmin": "Add admin",
    "cmd_mybots": "My mirror (own bot)", "cmd_help": "What the bot can do", "cmd_chat": "Watch mode in a chat",
}

JA = {
    "btn_watch": "👀 見る", "btn_upload": "📤 投稿する", "btn_tasks": "📋 タスク",
    "btn_refs": "👥 紹介", "btn_tops": "🏆 ランキング", "btn_vip": "💎 VIP",
    "btn_buy": "💰 NCを購入", "btn_shop": "🛍 ショップ", "btn_donate": "❤️ 応援する",
    "btn_profile": "👤 プロフィール", "btn_support": "🆘 サポート", "btn_admin": "👑 GOD PANEL",
    "btn_menu": "🏠 メニュー", "btn_back": "⬅️ 戻る", "btn_cancel": "✖️ キャンセル",
    "btn_yes": "✅ はい", "btn_no": "✖️ いいえ", "btn_next": "⏭ 次へ", "btn_report": "🚩 通報",
    "btn_hide": "🙈 非表示", "btn_delete": "🗑 削除", "btn_restore": "♻️ 戻す",
    "btn_promo": "🎁 プロモコード", "btn_lang": "🌐 言語", "btn_mirrors": "🪞 ミラー",
    "btn_history": "🧾 取引履歴", "btn_check": "🔎 確認",
    "btn_ref_share": "📤 リンクを共有", "btn_ref_list": "👤 招待した友達",
    "btn_upload_finish": "✅ 送信を完了", "btn_upload_cancel": "🗑 送信を取消",
    "btn_watch_photo": "📸 写真 — {price} NC", "btn_watch_video": "🎬 動画 — {price} NC",
    "btn_watch_photo_free": "📸 写真 — 無料 ({left})", "btn_watch_video_free": "🎬 動画 — 無料 ({left})",
    "btn_shop_nc": "🪙 コインをチャージ", "btn_shop_vip": "💎 VIP {days}日 — {stars} ⭐",
    "btn_shop_donate": "❤️ プロジェクトを応援", "btn_vip_buy": "💎 VIPを購入 — {stars} ⭐",
    "menu": "メインメニュー 👇", "cancelled": "キャンセルしました。",
    "lang_set": "✅ 言語を変更しました。",
    "welcome_new": "🎉 <b>Nexoraへようこそ！</b>\n\n登録ボーナスとして <b>{bonus} NC</b> を受け取りました。\n写真や動画を見たり、投稿してコインを稼ごう。",
    "welcome_back": "👋 おかえりなさい！",
    "welcome_admin": "👑 Nexoraへようこそ！\n\n管理者は無料で閲覧できます。管理パネル: /admin",
    "blocked": "⛔ Nexoraへのアクセスが制限されています。誤りだと思う場合は管理者に連絡してください。",
    "feat_off": "🚧 申し訳ありません。この機能は現在ご利用いただけません。",
    "feature_off": "⏸ この機能は一時的に無効です。",
    "watch_choose": "何を見ますか？\n🪙 残高: <b>{balance} NC</b>",
    "no_content": "😔 まだコンテンツがありません。後でもう一度確認してください！",
    "view_free": "🎁 無料閲覧 · 今日の残り: {left}", "view_paid": "−{price} NC · 残高 {balance} NC",
    "send_failed": "⚠️ 送信できませんでした。NCは返金されました。",
    "view_off": "⏸ 閲覧は一時的に無効です。", "upload_off": "⏸ 新しい投稿は一時的に無効です。",
    "upload_got": "✅ 受信しました！\n📦 合計: {total} (📸 {photos} · 🎬 {videos})",
    "upload_empty": "📭 まだ何も送信していません。",
    "upload_cancelled": "投稿を取り消しました。",
    "content_approved": "🎉 あなたの投稿 #{id} が承認されました！\n💰 報酬: <b>+{reward} NC</b>",
    "content_rejected": "❌ 投稿 #{id} は却下されました。{reason}",
    "tasks_empty": "📋 まだタスクがありません。", "tasks_off": "⏸ タスクは一時的に無効です。",
    "task_ok": "🎉 <b>タスク完了！</b>\n+{reward} NC · 残高 {balance} NC",
    "task_already": "このタスクはすでに完了しています。",
    "promo_ask": "🎁 プロモコードをメッセージで送ってください:",
    "promo_ok": "🎉 プロモコードが有効になりました！{nc}{vip}",
    "promo_nc": "\n🪙 +{n} NC", "promo_vip": "\n💎 VIP +{d}日",
    "promo_invalid": "❌ そのプロモコードは存在しません。", "promo_expired": "⌛ このプロモコードは期限切れです。",
    "promo_exhausted": "😔 このプロモコードは使い切られました。", "promo_used": "すでに使用済みです。",
    "tops_title": "🏆 <b>ランキング</b>\nランキングを選択:", "top_authors": "✍️ 投稿者",
    "top_photos": "📸 写真", "top_videos": "🎬 動画", "top_referrals": "👥 招待",
    "top_activity": "🔥 アクティビティ", "top_xp": "⭐ 経験値", "top_rich": "💰 お金持ち",
    "top_empty": "まだ空です — 一番乗りになろう！",
    "period_week": "週間", "period_month": "月間", "period_all": "全期間",
    "support_page2": "🆘 <b>サポート</b>\n\nボタンを押して、問題を1通のメッセージで説明してください。ここで返信します。",
    "btn_support_write": "✍️ 問題を説明する",
    "support_created": "✅ リクエスト <b>#{id}</b> を作成しました。返信はこのチャットに届きます。",
    "vip_badge": " 💎 VIP", "vip_line_off": "💎 VIP: なし",
    "profile2": (
        "👤 <b>{name}</b>{badge}\n<code>{uid}</code>\n\n"
        "⭐ レベル <b>{level}</b> · <i>{title}</i>\n{bar}\n"
        "🏆 経験値ランキング: <b>{rank}</b>\n\n"
        "🪙 残高: <b>{balance} NC</b>\n"
        "👀 閲覧: <u>{views}</u> · 📸 {pv} · 🎬 {vv}\n"
        "📤 投稿: <u>{up}</u> · 承認 <b>{ap}</b>\n"
        "👥 友達: <u>{friends}</u> · 紹介収益 <b>{refnc} NC</b>\n"
        "{vip}\n🗓 利用日数: <b>{days}</b>日\n\n🔗 <code>{link}</code>"),
    "lvl_titles": "ビギナー|ビューア|通|愛好家|エキスパート|マスター|レジェンド",
    "btn_profile_refs": "👥 紹介した友達",
    "refs_goals_title": "\n🎯 <b>友達目標</b>", "refs_goal_done": "✅ {n}人 — <s>+{reward} NC</s>",
    "refs_goal_todo": "▫️ {n}人 — <b>+{reward} NC</b>",
    "refs_goal_next": "\n➡️ 次の目標まで: <b>{left}</b> (+{reward} NC)", "refs_goal_all": "\n🏁 すべての目標を達成！",
    "refs_goal_note": "<i>アクティブな友達とは {n} 件閲覧した人です。</i>",
    "refs_page2": (
        "👥 <b>紹介</b>\n\n🔗 あなたのリンク:\n<code>{link}</code>\n\n"
        "👤 招待: <b>{total}</b> · アクティブ: <b>{active}</b>\n💰 獲得: <b>{earned} NC</b>\n"
        "🎁 友達1人につき <b>+{reward} NC</b>、友達は +1 NC{event}\n{goals}"),
    "cmd_start": "再起動 / メインメニュー", "cmd_menu": "メインメニュー", "cmd_cancel": "操作をキャンセル",
    "cmd_profile": "プロフィール", "cmd_watch": "コンテンツを見る", "cmd_upload": "投稿する",
    "cmd_shop": "ショップ", "cmd_refs": "紹介", "cmd_tops": "ランキング", "cmd_tasks": "タスク",
    "cmd_promo": "プロモコード入力", "cmd_lang": "言語を変更", "cmd_support": "サポート", "cmd_vip": "VIP",
    "cmd_admin": "管理パネル", "cmd_queue": "審査キュー", "cmd_stats": "統計",
    "cmd_emoji": "アニメ絵文字", "cmd_addadmin": "管理者を追加",
    "cmd_mybots": "マイミラー", "cmd_help": "ボットの機能", "cmd_chat": "チャット閲覧モード",
    "choose_lang": "🌐 Выбери язык / Choose your language / 言語を選択",
    "shop_page": "🛍 <b>ショップ</b>\n\n🪙 残高: <b>{balance} NC</b>\n💎 VIP: {vip}\n\n<i>項目を選択してください:</i>",
    "shop_vip_on": "<b>{until} まで有効</b>", "shop_vip_off": "無効",
}

POLISH_RU = {
    "welcome_new": "✨ <b>Добро пожаловать в Nexora</b>\n\n🎁 Стартовый бонус: <b>{bonus} NC</b>\n\n<b>Что здесь можно:</b>\n▫️ смотреть фото и видео\n▫️ загружать своё — и получать NC\n▫️ заходить каждый день: с 3-го дня подряд растёт 🔥 серия\n\n<i>Нажми «Смотреть» и начни.</i>",
    "welcome_back": "👋 <b>С возвращением!</b>\n<i>Выбери действие в меню ниже.</i>",
    "no_funds": "🪙 <b>Не хватает NexCoins</b>\n\nНужно: <u>{price} NC</u> · у тебя: <u>{balance} NC</u>\n\n<b>Как получить NC:</b>\n▫️ заходить каждый день — 🔥 серия\n▫️ задания и промокоды\n▫️ приглашать друзей\n▫️ загружать контент\n▫️ или пополнить баланс",
    "view_paid": "−{price} NC · баланс {balance} NC",
    "upload_on": "📤 <b>Отправка включена</b>\n\nПрисылай фото и видео — по одному или альбомом.\n📦 Собрано: <u>{total}</u>\n\n▫️ Каждый материал проверяет модератор\n▫️ За принятые: фото <b>{pr} NC</b>, видео <b>{vr} NC</b>\n\n<i>Закончишь — нажми «✅ Завершить отправку».</i>",
    "upload_got": "✅ <b>Получено</b>\n📦 Всего: <u>{total}</u> · 📸 {photos} · 🎬 {videos}",
    "upload_done": "🎉 <b>Отправка завершена</b>\n\n📦 На модерации: <u>{n}</u>{dups}\n\n<i>Сообщу о результате.</i>",
    "tasks_title": "📋 <b>Задания</b>\n\nВыполнено: <u>{done}/{total}</u>\n<i>Выбери задание:</i>",
    "vip_page": "💎 <b>NEXORA VIP</b>\n\n{status}\n\n<b>Что даёт VIP</b>\n▫️ 🎁 <b>{free}</b> бесплатных фото в день\n▫️ ✨ награда за контент <b>×{mc}</b>\n▫️ 👥 награда за рефералов <b>×{mr}</b>\n▫️ 🎯 бонусы активности друзей <b>×{ma}</b>\n▫️ 💎 значок и расширенная статистика\n\n💰 <b>{stars} ⭐</b> за <b>{days} дн.</b>{top}",
    "buy_page": "💰 <b>Купить NexCoins</b>\n\n🪙 Баланс: <u>{balance} NC</u>\n<i>Оплата Telegram Stars через Nexora Pay.</i>\n\nВыбери пакет:",
    "history_title": "🧾 <b>Последние операции</b>\n\n{rows}",
}
POLISH_EN = {
    "welcome_new": "✨ <b>Welcome to Nexora</b>\n\n🎁 Starter bonus: <b>{bonus} NC</b>\n\n<b>What you can do:</b>\n▫️ watch photos and videos\n▫️ upload your own — and earn NC\n▫️ come back daily: from day 3 your 🔥 streak starts paying\n\n<i>Tap “Watch” to begin.</i>",
    "welcome_back": "👋 <b>Welcome back!</b>\n<i>Pick an action in the menu below.</i>",
    "no_funds": "🪙 <b>Not enough NexCoins</b>\n\nNeeded: <u>{price} NC</u> · you have: <u>{balance} NC</u>\n\n<b>Ways to get NC:</b>\n▫️ visit daily — 🔥 streak\n▫️ tasks and promo codes\n▫️ invite friends\n▫️ upload content\n▫️ or top up",
    "upload_on": "📤 <b>Upload is on</b>\n\nSend photos and videos — one by one or as an album.\n📦 Collected: <u>{total}</u>\n\n▫️ A moderator checks every item\n▫️ Approved: photo <b>{pr} NC</b>, video <b>{vr} NC</b>\n\n<i>When done, tap “✅ Finish upload”.</i>",
    "upload_got": "✅ <b>Received</b>\n📦 Total: <u>{total}</u> · 📸 {photos} · 🎬 {videos}",
    "upload_done": "🎉 <b>Upload finished</b>\n\n📦 In moderation: <u>{n}</u>{dups}\n\n<i>I'll tell you the result.</i>",
    "tasks_title": "📋 <b>Tasks</b>\n\nCompleted: <u>{done}/{total}</u>\n<i>Choose a task:</i>",
    "vip_page": "💎 <b>NEXORA VIP</b>\n\n{status}\n\n<b>VIP perks</b>\n▫️ 🎁 <b>{free}</b> free photos per day\n▫️ ✨ content rewards <b>×{mc}</b>\n▫️ 👥 referral rewards <b>×{mr}</b>\n▫️ 🎯 friend activity bonuses <b>×{ma}</b>\n▫️ 💎 badge and extended stats\n\n💰 <b>{stars} ⭐</b> for <b>{days} days</b>{top}",
    "buy_page": "💰 <b>Buy NexCoins</b>\n\n🪙 Balance: <u>{balance} NC</u>\n<i>Pay with Telegram Stars via Nexora Pay.</i>\n\nChoose a package:",
}


def install(strings):
    strings["ru"].update(RU)
    strings["ru"].update(POLISH_RU)
    strings.setdefault("en", {}).update(EN)
    strings["en"].update(POLISH_EN)
    strings.setdefault("ja", {}).update(JA)
    # остальные языки: команды и новые экраны берут английский через fallback
