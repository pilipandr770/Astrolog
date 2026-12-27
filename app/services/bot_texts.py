"""
Feste Texte des Bot-Menüs in den vier Sprachen der Website. Sie gehen nicht
durch das Übersetzungsmodell; wer noch keine Sprache gewählt hat, bekommt die
deutschen, die messaging wie andere feste Texte überträgt.
"""

# Vor der Sprachwahl; der KI-Hinweis steht schon hier (EU AI Act Art. 50)
PICK_LANGUAGE = (
    "🌐 Выберите язык · Sprache wählen · Оберіть мову · Choose your language\n\n"
    "🤖 ИИ-ассистент · KI-Assistent · ШІ-асистент · AI assistant"
)
LANGUAGE_BUTTONS = [
    ("🇷🇺 Русский", "lang:ru"), ("🇩🇪 Deutsch", "lang:de"),
    ("🇺🇦 Українська", "lang:uk"), ("🇬🇧 English", "lang:en"),
]

TEXTS = {
    "de": {
        "ai_notice": (
            "ℹ️ Du schreibst hier mit einem KI-Assistenten, nicht mit einem Menschen. Die Auswertungen "
            "entstehen mit KI auf Grundlage klassischer Quellenwerke und dienen der Unterhaltung und "
            "Selbstreflexion."
        ),
        "welcome": "Sprache: Deutsch. Unten findest du jederzeit «Menü» und «Meine Bestellungen». "
                   "Du kannst mir auch einfach eine Frage schreiben oder sprechen.",
        "menu_title": "Was interessiert dich?",
        "btn_menu": "🏠 Menü",
        "btn_orders": "📂 Meine Bestellungen",
        "btn_language": "🌐 Sprache",
        "svc_lal_kitab": "Lal Kitab",
        "svc_jyotish": "Jyotish",
        "svc_tarot": "Tarot",
        "svc_numerology": "Numerologie",
        "card_lal_kitab": "🪐 Horoskop nach dem System Lal Kitab mit konkreten Empfehlungen für den Alltag und "
                          "einem Kalender für den kommenden Monat.\n\nNötig: Geburtsdatum, -zeit und -ort.\n"
                          "Kostenlos: eine kurze Kostprobe.\nVoller Bericht als PDF: {price} €.\n{support}",
        "card_jyotish": "🌗 Vedisches Horoskop nach den Büchern Brihat Jataka und Jataka Chandrika: deine "
                        "Lebensphasen und was gerade ansteht.\n\nNötig: Geburtsdatum, -zeit und -ort.\n"
                        "Kostenlos: eine kurze Kostprobe.\nVoller Bericht als PDF: {price} €.\n{support}",
        "card_tarot": "🔮 Tarot-Legung zu deiner Frage nach A. E. Waite (1911). Du mischst und ziehst selbst, "
                      "zehn Karten im Keltischen Kreuz.\n\nNötig: nur deine Frage.\nKostenlos: die erste Karte.\n"
                      "Volle Legung als PDF: {price} €.\n{support}",
        "card_numerology": "🔢 Deine Zahlen nach Cheiro's Book of Numbers: Geburtszahl und Namenszahl.\n\n"
                           "Nötig: Name in lateinischen Buchstaben und Geburtsdatum.\n"
                           "Kostenlos: eine kurze Kostprobe.\nVoller Bericht als PDF: {price} €.\n{support}",
        "support": "Fragen zum Bericht: {days} Tage lang, bis zu {questions}.",
        "btn_start": "▶️ Starten",
        "time_unknown": "unbekannt",
        "confirm_birth": "Diese Angaben verwenden?\n📅 {date}\n🕐 {time}\n📍 {place}",
        "confirm_num": "Diese Angaben verwenden?\n👤 {name}\n📅 {date}",
        "btn_keep": "✅ Ja",
        "btn_new": "✏️ Neu eingeben",
        "ask_name": "Schreib deinen Vor- und Nachnamen in lateinischen Buchstaben, wie im Reisepass, "
                    "z. B. Anna Kovalenko. Nimm die Schreibweise, unter der man dich meist kennt.",
        "error_name": "Bitte schreib den Namen in lateinischen Buchstaben, höchstens fünf Wörter.",
        "ask_birth_date": "Und dein Geburtsdatum? Z. B. 15.05.1990.",
        "error_birth_date": "Dieses Datum konnte ich nicht lesen. Bitte so: 15.05.1990.",
        "busy": "Dein Bericht wird gerade erstellt, das dauert ein paar Minuten. Danach kannst du den "
                "nächsten bestellen.",
        "cancelled": "Die noch nicht bezahlte Bestellung habe ich abgebrochen.",
        "try_later": "Das hat gerade nicht geklappt. Bitte versuche es in einer Minute noch einmal.",
        "pay_birth": "Alles bereit!\n📅 {date}\n🕐 {time}\n📍 {place}",
        "pay_tarot": "Die Karten liegen.\n❓ {question}",
        "pay_num": "Alles bereit!\n👤 {name}\n📅 {date}",
        "pay_text": "{summary}\n\n{service}: {price} €. Sobald die Zahlung bestätigt ist, kommt dein Bericht "
                    "automatisch hierher.",
        "free": "🎁 Für dich kostenlos. Dein Bericht wird erstellt und kommt in wenigen Minuten hierher.",
        "btn_pay": "💳 Bezahlen: {price} €",
        "report_caption": "Hier ist dein Bericht. 🌙",
        "num_done": "Hast du Fragen dazu, schreib sie mir einfach.",
        "orders_title": "Deine Bestellungen (12 Monate lang hier abrufbar):",
        "orders_empty": "Hier erscheinen deine Berichte, sobald du einen bestellt hast.",
        "order_title": "{service} vom {date}\n{chat}",
        "chat_left": "Fragen offen: {left}, bis {until}.",
        "chat_closed_short": "Die Fragezeit ist abgelaufen.",
        "btn_pdf": "📄 PDF erhalten",
        "btn_gift": "🎁 Geschenk-Ausgabe",
        "btn_ask": "💬 Frage stellen",
        "btn_delete": "🗑 Löschen",
        "ask_now": "Schreib mir deine Frage zum Bericht «{service}» vom {date}.",
        "chat_closed": "Die Fragen zu diesem Bericht sind aufgebraucht. Eine neue Auswertung findest du im Menü.",
        "gift_link": "Geschenk-Ausgabe gestalten (Link 90 Tage gültig):\n{link}",
        "delete_confirm": "«{service}» vom {date} löschen? PDF und Fragen lassen sich danach nicht "
                          "wiederherstellen.",
        "btn_delete_yes": "🗑 Ja, löschen",
        "deleted": "Gelöscht.",
    },
    "ru": {
        "ai_notice": (
            "ℹ️ Здесь вам отвечает ИИ-ассистент, а не человек. Разборы создаются с помощью ИИ по "
            "классическим книгам и служат для развлечения и размышления."
        ),
        "welcome": "Язык: русский. Кнопки «Меню» и «Мои заказы» всегда внизу. Можно и просто написать "
                   "или наговорить свой вопрос.",
        "menu_title": "Что вас интересует?",
        "btn_menu": "🏠 Меню",
        "btn_orders": "📂 Мои заказы",
        "btn_language": "🌐 Язык",
        "svc_lal_kitab": "Лал Китаб",
        "svc_jyotish": "Джйотиш",
        "svc_tarot": "Таро",
        "svc_numerology": "Нумерология",
        "card_lal_kitab": "🪐 Гороскоп по системе Лал Китаб: конкретные советы на каждый день и календарь на "
                          "месяц вперёд.\n\nНужны: дата, время и место рождения.\n"
                          "Бесплатно: короткое введение.\nПолный отчёт в PDF: {price} €.\n{support}",
        "card_jyotish": "🌗 Ведический гороскоп по книгам «Брихат Джатака» и «Джатака Чандрика»: периоды "
                        "вашей жизни и что происходит сейчас.\n\nНужны: дата, время и место рождения.\n"
                        "Бесплатно: короткое введение.\nПолный отчёт в PDF: {price} €.\n{support}",
        "card_tarot": "🔮 Расклад Таро на ваш вопрос по книге Уэйта (1911). Вы сами перемешиваете и тянете "
                      "десять карт кельтского креста.\n\nНужен только ваш вопрос.\nБесплатно: первая карта.\n"
                      "Полный расклад в PDF: {price} €.\n{support}",
        "card_numerology": "🔢 Ваши числа по книге Cheiro's Book of Numbers: число рождения и число имени.\n\n"
                           "Нужны: имя латиницей и дата рождения.\nБесплатно: короткое введение.\n"
                           "Полный отчёт в PDF: {price} €.\n{support}",
        "support": "Вопросы по отчёту: {days} дн., до {questions}.",
        "btn_start": "▶️ Начать",
        "time_unknown": "неизвестно",
        "confirm_birth": "Использовать эти данные?\n📅 {date}\n🕐 {time}\n📍 {place}",
        "confirm_num": "Использовать эти данные?\n👤 {name}\n📅 {date}",
        "btn_keep": "✅ Да",
        "btn_new": "✏️ Ввести другие",
        "ask_name": "Напишите имя и фамилию латиницей, как в загранпаспорте, например Anna Kovalenko. "
                    "Берите то написание, под которым вас знают чаще всего.",
        "error_name": "Напишите, пожалуйста, имя латинскими буквами, не больше пяти слов.",
        "ask_birth_date": "Теперь дата рождения, например 15.05.1990.",
        "error_birth_date": "Не получилось прочитать дату. Напишите так: 15.05.1990.",
        "busy": "Ваш отчёт уже готовится, это займёт несколько минут. Следующий можно заказать после него.",
        "cancelled": "Неоплаченный заказ отменён.",
        "try_later": "Сейчас не получилось. Попробуйте, пожалуйста, через минуту.",
        "pay_birth": "Всё готово!\n📅 {date}\n🕐 {time}\n📍 {place}",
        "pay_tarot": "Карты разложены.\n❓ {question}",
        "pay_num": "Всё готово!\n👤 {name}\n📅 {date}",
        "pay_text": "{summary}\n\n{service}: {price} €. Как только оплата подтвердится, отчёт придёт сюда "
                    "сам.",
        "free": "🎁 Для вас бесплатно. Отчёт готовится и придёт сюда через несколько минут.",
        "btn_pay": "💳 Оплатить {price} €",
        "report_caption": "Ваш отчёт готов. 🌙",
        "num_done": "Если появятся вопросы по нему, просто напишите.",
        "orders_title": "Ваши заказы (хранятся здесь 12 месяцев):",
        "orders_empty": "Здесь появятся ваши отчёты после первого заказа.",
        "order_title": "{service} от {date}\n{chat}",
        "chat_left": "Осталось вопросов: {left}, до {until}.",
        "chat_closed_short": "Время вопросов закончилось.",
        "btn_pdf": "📄 Получить PDF",
        "btn_gift": "🎁 Подарочная версия",
        "btn_ask": "💬 Задать вопрос",
        "btn_delete": "🗑 Удалить",
        "ask_now": "Напишите ваш вопрос по отчёту «{service}» от {date}.",
        "chat_closed": "Вопросы по этому отчёту закончились. Новый разбор можно заказать в меню.",
        "gift_link": "Оформить подарочную версию (ссылка действует 90 дней):\n{link}",
        "delete_confirm": "Удалить «{service}» от {date}? PDF и вопросы восстановить будет нельзя.",
        "btn_delete_yes": "🗑 Да, удалить",
        "deleted": "Удалено.",
    },
    "uk": {
        "ai_notice": (
            "ℹ️ Тут вам відповідає ШІ-асистент, а не людина. Розбори створюються за допомогою ШІ за "
            "класичними книгами та служать для розваги й роздумів."
        ),
        "welcome": "Мова: українська. Кнопки «Меню» та «Мої замовлення» завжди внизу. Можна й просто "
                   "написати або наговорити своє запитання.",
        "menu_title": "Що вас цікавить?",
        "btn_menu": "🏠 Меню",
        "btn_orders": "📂 Мої замовлення",
        "btn_language": "🌐 Мова",
        "svc_lal_kitab": "Лал Кітаб",
        "svc_jyotish": "Джйотіш",
        "svc_tarot": "Таро",
        "svc_numerology": "Нумерологія",
        "card_lal_kitab": "🪐 Гороскоп за системою Лал Кітаб: конкретні поради на щодень і календар на "
                          "місяць наперед.\n\nПотрібні: дата, час і місце народження.\n"
                          "Безкоштовно: короткий вступ.\nПовний звіт у PDF: {price} €.\n{support}",
        "card_jyotish": "🌗 Ведичний гороскоп за книгами «Бріхат Джатака» та «Джатака Чандріка»: періоди "
                        "вашого життя і що відбувається зараз.\n\nПотрібні: дата, час і місце народження.\n"
                        "Безкоштовно: короткий вступ.\nПовний звіт у PDF: {price} €.\n{support}",
        "card_tarot": "🔮 Розклад Таро на ваше запитання за книгою Вейта (1911). Ви самі тасуєте й тягнете "
                      "десять карт кельтського хреста.\n\nПотрібне лише ваше запитання.\n"
                      "Безкоштовно: перша карта.\nПовний розклад у PDF: {price} €.\n{support}",
        "card_numerology": "🔢 Ваші числа за книгою Cheiro's Book of Numbers: число народження та число "
                           "імені.\n\nПотрібні: ім'я латиницею та дата народження.\n"
                           "Безкоштовно: короткий вступ.\nПовний звіт у PDF: {price} €.\n{support}",
        "support": "Запитання щодо звіту: {days} дн., до {questions}.",
        "btn_start": "▶️ Почати",
        "time_unknown": "невідомо",
        "confirm_birth": "Використати ці дані?\n📅 {date}\n🕐 {time}\n📍 {place}",
        "confirm_num": "Використати ці дані?\n👤 {name}\n📅 {date}",
        "btn_keep": "✅ Так",
        "btn_new": "✏️ Ввести інші",
        "ask_name": "Напишіть ім'я та прізвище латиницею, як у закордонному паспорті, наприклад "
                    "Anna Kovalenko. Беріть те написання, під яким вас знають найчастіше.",
        "error_name": "Напишіть, будь ласка, ім'я латинськими літерами, не більше п'яти слів.",
        "ask_birth_date": "Тепер дата народження, наприклад 15.05.1990.",
        "error_birth_date": "Не вдалося прочитати дату. Напишіть так: 15.05.1990.",
        "busy": "Ваш звіт уже готується, це займе кілька хвилин. Наступний можна замовити після нього.",
        "cancelled": "Неоплачене замовлення скасовано.",
        "try_later": "Зараз не вийшло. Спробуйте, будь ласка, за хвилину.",
        "pay_birth": "Все готово!\n📅 {date}\n🕐 {time}\n📍 {place}",
        "pay_tarot": "Карти розкладено.\n❓ {question}",
        "pay_num": "Все готово!\n👤 {name}\n📅 {date}",
        "pay_text": "{summary}\n\n{service}: {price} €. Щойно оплату буде підтверджено, звіт прийде сюди сам.",
        "free": "🎁 Для вас безкоштовно. Звіт готується і прийде сюди за кілька хвилин.",
        "btn_pay": "💳 Сплатити {price} €",
        "report_caption": "Ваш звіт готовий. 🌙",
        "num_done": "Якщо з'являться запитання щодо нього, просто напишіть.",
        "orders_title": "Ваші замовлення (зберігаються тут 12 місяців):",
        "orders_empty": "Тут з'являться ваші звіти після першого замовлення.",
        "order_title": "{service} від {date}\n{chat}",
        "chat_left": "Залишилося запитань: {left}, до {until}.",
        "chat_closed_short": "Час запитань минув.",
        "btn_pdf": "📄 Отримати PDF",
        "btn_gift": "🎁 Подарункова версія",
        "btn_ask": "💬 Поставити запитання",
        "btn_delete": "🗑 Видалити",
        "ask_now": "Напишіть ваше запитання щодо звіту «{service}» від {date}.",
        "chat_closed": "Запитання щодо цього звіту вичерпано. Новий розбір можна замовити в меню.",
        "gift_link": "Оформити подарункову версію (посилання діє 90 днів):\n{link}",
        "delete_confirm": "Видалити «{service}» від {date}? PDF і запитання відновити буде неможливо.",
        "btn_delete_yes": "🗑 Так, видалити",
        "deleted": "Видалено.",
    },
    "en": {
        "ai_notice": (
            "ℹ️ You are talking to an AI assistant, not a human. The readings are written with AI based on "
            "classical books and are meant for entertainment and self-reflection."
        ),
        "welcome": "Language: English. “Menu” and “My orders” are always at the bottom. You can also just "
                   "type or say your question.",
        "menu_title": "What are you interested in?",
        "btn_menu": "🏠 Menu",
        "btn_orders": "📂 My orders",
        "btn_language": "🌐 Language",
        "svc_lal_kitab": "Lal Kitab",
        "svc_jyotish": "Jyotish",
        "svc_tarot": "Tarot",
        "svc_numerology": "Numerology",
        "card_lal_kitab": "🪐 A horoscope in the Lal Kitab system with practical everyday advice and a calendar "
                          "for the month ahead.\n\nNeeded: date, time and place of birth.\n"
                          "Free: a short preview.\nFull PDF report: {price} €.\n{support}",
        "card_jyotish": "🌗 A Vedic horoscope from the books Brihat Jataka and Jataka Chandrika: the periods of "
                        "your life and what is happening now.\n\nNeeded: date, time and place of birth.\n"
                        "Free: a short preview.\nFull PDF report: {price} €.\n{support}",
        "card_tarot": "🔮 A Tarot spread for your question after A. E. Waite (1911). You shuffle and draw the "
                      "ten cards of the Celtic cross yourself.\n\nNeeded: just your question.\n"
                      "Free: the first card.\nFull PDF reading: {price} €.\n{support}",
        "card_numerology": "🔢 Your numbers after Cheiro's Book of Numbers: birth number and name number.\n\n"
                           "Needed: your name in Latin letters and your date of birth.\n"
                           "Free: a short preview.\nFull PDF report: {price} €.\n{support}",
        "support": "Questions about the report: for {days} days, up to {questions}.",
        "btn_start": "▶️ Start",
        "time_unknown": "unknown",
        "confirm_birth": "Use these details?\n📅 {date}\n🕐 {time}\n📍 {place}",
        "confirm_num": "Use these details?\n👤 {name}\n📅 {date}",
        "btn_keep": "✅ Yes",
        "btn_new": "✏️ Enter new ones",
        "ask_name": "Type your first and last name in Latin letters, as in your passport, e.g. Anna Kovalenko. "
                    "Use the spelling people know you by.",
        "error_name": "Please type the name in Latin letters, five words at most.",
        "ask_birth_date": "Now your date of birth, e.g. 15.05.1990.",
        "error_birth_date": "I could not read that date. Please write it like this: 15.05.1990.",
        "busy": "Your report is being created, this takes a few minutes. You can order the next one afterwards.",
        "cancelled": "The unpaid order has been cancelled.",
        "try_later": "That did not work just now. Please try again in a minute.",
        "pay_birth": "All set!\n📅 {date}\n🕐 {time}\n📍 {place}",
        "pay_tarot": "The cards are laid.\n❓ {question}",
        "pay_num": "All set!\n👤 {name}\n📅 {date}",
        "pay_text": "{summary}\n\n{service}: {price} €. As soon as the payment is confirmed, your report "
                    "arrives here automatically.",
        "free": "🎁 Free for you. Your report is being created and will arrive here in a few minutes.",
        "btn_pay": "💳 Pay {price} €",
        "report_caption": "Here is your report. 🌙",
        "num_done": "If you have questions about it, just write them.",
        "orders_title": "Your orders (kept here for 12 months):",
        "orders_empty": "Your reports will appear here after your first order.",
        "order_title": "{service}, {date}\n{chat}",
        "chat_left": "Questions left: {left}, until {until}.",
        "chat_closed_short": "The time for questions is over.",
        "btn_pdf": "📄 Get the PDF",
        "btn_gift": "🎁 Gift edition",
        "btn_ask": "💬 Ask a question",
        "btn_delete": "🗑 Delete",
        "ask_now": "Type your question about the report “{service}” from {date}.",
        "chat_closed": "There are no questions left for this report. You can order a new one in the menu.",
        "gift_link": "Design the gift edition (link valid for 90 days):\n{link}",
        "delete_confirm": "Delete “{service}” from {date}? The PDF and questions cannot be restored.",
        "btn_delete_yes": "🗑 Yes, delete",
        "deleted": "Deleted.",
    },
}
