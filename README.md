[![Stand With Ukraine](https://raw.githubusercontent.com/vshymanskyy/StandWithUkraine/main/banner-direct-single.svg)](https://stand-with-ukraine.pp.ua)
[![Made in Ukraine](https://img.shields.io/badge/made_in-Ukraine-ffd700.svg?labelColor=0057b7)](https://stand-with-ukraine.pp.ua)
[![Stand With Ukraine](https://raw.githubusercontent.com/vshymanskyy/StandWithUkraine/main/badges/StandWithUkraine.svg)](https://stand-with-ukraine.pp.ua)
[![Russian Warship Go Fuck Yourself](https://raw.githubusercontent.com/vshymanskyy/StandWithUkraine/main/badges/RussianWarship.svg)](https://stand-with-ukraine.pp.ua)
[![hacs][hacs-image]][hacs-url]

# 💡 Svitlo Kyiv

A [Home Assistant][home-assistant] integration that tracks electricity outage schedules **of Kyiv** (DTEK Kyiv grids), providing outage calendars, countdown timers, and status updates.

> **Only Kyiv.** Other regions and the DTEK Kyiv Oblast provider were removed. For other regions use the origin project.
>
> **Renamed:** the integration domain is `svitlo_kyiv` (was `svitlo`). See [Upgrade from «Svitlo» (svitlo)](#upgrade-from-svitlo-svitlo).

Origin project https://github.com/ALERTua/ha-svitlo-yeah

## Data sources

The integration asks two sources at every update and takes the latest schedule of each day:

| Source | What it gives |
|---|---|
| [Yasno API](https://static.yasno.ua/kyiv/outages) | Schedule for today and tomorrow, the emergency shutdowns flag |
| [Baskerville42/outage-data-ua](https://github.com/Baskerville42/outage-data-ua/blob/main/data/kyiv.json) | Copy of the [DTEK website](https://www.dtek-kem.com.ua/ua/shutdowns) schedule, updated every ~5 minutes |

- The schedule of a day comes from the source that updated it later (`updatedOn` of Yasno or `fact.update` of DTEK). The DTEK website usually publishes a new schedule 10-30 minutes earlier than Yasno.
- **Emergency shutdowns are only a flag.** During `EmergencyShutdowns` Yasno sends no schedule; the integration keeps the planned schedule of the day from DTEK or, without it, the last known one. The calendar shows an all-day «Emergency outage» event and the planned outages; the **Electricity** sensor shows `emergency`.
- If a source does not answer, the last received data is used. The last known schedule survives a Home Assistant restart.
- The attribute `schedule_sources` of the **Electricity** sensor shows the source of each day: `yasno`, `dtek` or `known`.

## Settings

- **Group** - your outage group, for example `43.1`. Find it at [Yasno](https://static.yasno.ua/kyiv/outages) or on the [DTEK website](https://www.dtek-kem.com.ua/ua/shutdowns).
- **Update interval** (options) - 1-30 minutes, 2-5 minutes is a good balance. Yasno serves the schedule through a CDN that caches it up to 5 minutes.

## Entities

Names of existing entities do not change: the device is «Київ ДТЕК &lt;group&gt;», for example `sensor.kiiv_dtek_43_1_electricity`.

- **Calendar** - planned outages and the all-day emergency flag.
- **Electricity** - `normal` / `planned_outage` / `emergency`.
- **Schedule updated on** - when the source of the schedule updated it (the latest of the sources).
- **Schedule data changed on** - when the planned outages of today and later really changed. Use it for notifications about a new schedule.
- Next outage / connectivity / reconnection, duration, countdowns, today's status.
- **Update schedule** button - requests the schedule right now.

Diagnostics of the entry (**Settings → Devices & services → Svitlo Kyiv → ⋮ → Download diagnostics**) contain the raw data of both sources and the source of each day.

## Outage of your house (optional)

The group schedule and the Yasno emergency flag say nothing about one house. The [DTEK website](https://www.dtek-kem.com.ua/ua/shutdowns) knows the current outage of every house: emergency or planned works, start and estimated restoration. The integration can ask it for your address.

The pages of the website are behind a captcha, the address request is not: it only needs the CSRF pair of the website (cookie `_csrf-dtek-kem` and header `X-CSRF-Token`). You take it once from your browser:

1. Open https://www.dtek-kem.com.ua/ua/shutdowns and pass the «I am human» check.
2. Open the developer tools (F12) → **Network**.
3. On the website type your street and select it in the list.
4. In **Network** find the `ajax` request → right-click → **Copy → Copy as cURL** (any variant).
5. Paste it at the **Address** step of the setup or in **Options → House outage (DTEK website)**, then select the house. Clear both fields there to stop tracking the house.

The street is taken from the request (it must be written exactly as on the website, e.g. `вул. Прикладна`); apartments are not tracked - DTEK knows only houses. When the website stops accepting the pair, Home Assistant asks for a new request (**Settings → Devices & services**: «Re-authentication required»); the address sensors are unavailable until then, the group schedule keeps working.

Entities of the address:

- **House electricity** - `normal` / `emergency` / `planned` / `stabilization` / `other`; attributes: `reason` (text of DTEK, e.g. «Аварійні ремонтні роботи»), `start`, `end`, `groups`, `dtek_updated_on`, `last_success`.
- **House outage start**, **House estimated restoration** - timestamps.
- The calendar shows the emergency and planned works of the house with their exact time (stabilization outages are the group schedule). The state of the calendar stays the group schedule. In automations, planned group outages are the events with `description == 'Definite'`.

The CSRF pair is stored in the entry like a password and is removed from the diagnostics.

The website is behind Imperva and sometimes answers with a captcha page. Then the integration asks again in 30 minutes, 1 hour, then every 2 hours (the captcha usually goes away by itself within hours and the saved request works again); the Imperva cookies of the pasted request (`visid_incap_*`, `incap_ses_*`) are sent too, so the captcha appears less often. If the captcha lasts 24 hours, Home Assistant asks for a new request («Re-authentication required»). Without data for 2 hours **House electricity** shows `normal` with the attribute `stale: true` (the last known outage may be over long ago); attributes `captcha_since` and `next_request` show the state of the captcha.

## DTEK Telegram bot (optional)

The official bot of DTEK Kyiv grids, `@DTEKKyivskielectromerezhibot`, tells about the outage of the address of your account and about your requests. The integration asks it through **your own** bot. Telegram lets you connect a bot to your account for chosen chats only (Chat Automation, no Premium needed), so Home Assistant gets access to this one chat and stores only the token of that bot.

1. Use the bot of DTEK yourself first: your account (address) must be added there.
2. In `@BotFather` create a **new** bot (not one that another program or integration reads) and turn on **Secretary Mode** and **Bot-to-Bot Communication Mode**.
3. Telegram → **Settings → My Account → Edit → Chat Automation**: add your bot, **Only Selected Chats** → the bot of DTEK, allow **Reply to Messages** only.
4. In the chat with the bot of DTEK press «💡Можливі відключення» and wait for the answer.
5. **Options → DTEK Telegram bot**: paste the token, enter the street and the house as the bot writes them (e.g. `вул. Прикладна, 1А`). Leave both fields empty there to remove the bot.

Entities (device «DTEK: Telegram bot»):

- **House outage** - `normal` / `emergency` / `planned` / `stabilization` / `other`; attributes `reason`, `start`, `end`, `other_addresses`, `last_reply`, `last_success`. `normal` - DTEK has no recorded outage at any of your addresses. `unknown` - the bot named only another address of yours. Neither is a promise that there is electricity. Unavailable without an answer for 2 hours.
- **Outage start**, **Estimated restoration** - timestamps.
- **Request** - `open` / `done` / `none`; attributes `number`, `status` (text of DTEK), `address`, `created`, `message`, `message_date`. The news the bot sends by itself arrive at once.
- **Last message**, **Bot status** (diagnostic), button **Ask the DTEK bot**.

The questions are seen in your chat with the bot. Home Assistant only reads information and never files requests. For 10 minutes after you used the chat it writes nothing there. Telegram lets a bot write only to a chat with a message of the last 24 hours: after a longer pause (**Bot status** - no access to the chat) press «💡Можливі відключення» once yourself.

## Yasno personal account (optional)

Amount to pay and meter readings by the number of the Yasno personal account (the supplier of Kyiv) - the same data as in the YasnoMobile app. Only the number is needed: no login, nothing to renew. Enter it at the **Yasno personal account** step of the setup or in **Options → Yasno personal account** (clear the field there to stop tracking the account).

A separate device «Yasno: account …» gets the sensors:

- **Amount to pay** (UAH, `balance` of Yasno); attributes: `account_number`, `address`, `electric_meter_exists`, `has_invoice_file`, `is_paper_bill_required`, `last_success`.
- **Recommended amount to pay** (UAH); attribute `amounts`.
- **Next accrual** - start of the period; attribute `end`.
- **Last readings date**; attributes: the readings of every zone, `reading_method`, `owner`.
- **Meter reading: day / night / peak / half-peak** or **Meter reading** (single zone), kWh - only the zones of your meter.

The data is updated every hour. The account number is removed from the diagnostics.

Submit the meter readings with the action `svitlo_kyiv.submit_meter_readings` (whole kWh; all zones of the meter):

```yaml
action: svitlo_kyiv.submit_meter_readings
data:
  day: 1250
  night: 640
response_variable: result  # fee_id, balance, is_enrolled_later
```

Readings lower than the last accepted ones or for other zones than the meter has are refused before sending. With several entries add `config_entry_id`.

## Installation

The quickest way to install this integration is via [HACS][hacs-url] by clicking the button below:

[![Add to HACS via My Home Assistant][hacs-install-image]][hasc-install-url]

If it doesn't work, adding this repository to HACS manually by adding this URL:

1. Visit **HACS** → **Integrations** → **...** (in the top right) → **Custom repositories**
2. Click **Add**
3. Paste `https://github.com/uhodav/ha-svitlo` into the **URL** field
4. Chose **Integration** as a **Category**
5. **Svitlo Kyiv** will appear in the list of available integrations. Install it normally.

## Upgrade from «Svitlo» (svitlo)

Version 0.6.0 renamed the integration from `svitlo` to `svitlo_kyiv`. The entity ids (and so history, automations and dashboards) can be kept:

1. Update the integration in HACS. Delete the folder `config/custom_components/svitlo` if it is still there (or disable the old «Svitlo» entry).
2. Restart Home Assistant. The old «Svitlo» entry shows an error - that is expected.
3. **Settings → Devices & services → Add integration → Svitlo Kyiv → Move the existing «Svitlo» entry**.
4. The settings and the entities move to «Svitlo Kyiv» with the same entity ids; the old entry is removed.

If the old integration still runs, the log says which entities could not be moved; remove it, restart Home Assistant, and the move finishes at the next start.

---

# 💡 Svitlo Kyiv (українською)

Інтеграція [Home Assistant][home-assistant] з графіками відключень електроенергії **Києва** (ДТЕК Київські електромережі): календар відключень, таймери, статуси.

> **Лише Київ.** Інші регіони та провайдер ДТЕК Київська область прибрано. Для інших регіонів використовуйте оригінальний проєкт https://github.com/ALERTua/ha-svitlo-yeah
>
> **Перейменовано:** домен інтеграції - `svitlo_kyiv` (було `svitlo`).

## Перехід зі «Svitlo» (svitlo)

1. Оновіть інтеграцію в HACS. Видаліть теку `config/custom_components/svitlo`, якщо вона лишилась (або вимкніть старий запис «Svitlo»).
2. Перезапустіть Home Assistant. Старий запис «Svitlo» показує помилку - так і має бути.
3. **Налаштування → Пристрої та служби → Додати інтеграцію → Svitlo Kyiv → Перенести наявний запис «Svitlo»**.
4. Налаштування та сутності переносяться в «Svitlo Kyiv» з тими самими ідентифікаторами (історія, автоматизації, панелі зберігаються); старий запис видаляється.

## Джерела даних

При кожному оновленні інтеграція опитує два джерела і для кожного дня бере найсвіжіший графік:

- [Yasno API](https://static.yasno.ua/kyiv/outages) - графік на сьогодні й завтра, ознака екстрених відключень;
- [Baskerville42/outage-data-ua](https://github.com/Baskerville42/outage-data-ua/blob/main/data/kyiv.json) - копія графіка з [сайту ДТЕК](https://www.dtek-kem.com.ua/ua/shutdowns), оновлюється кожні ~5 хвилин. Сайт ДТЕК зазвичай публікує новий графік на 10-30 хвилин раніше за Yasno.

**Екстрені відключення - лише ознака.** Під час `EmergencyShutdowns` Yasno не надсилає графік; інтеграція зберігає плановий графік дня з ДТЕК або останній відомий. У календарі - подія «Екстрене відключення» на весь день і планові відключення; сенсор **Електрика** показує `emergency`. Якщо джерело не відповідає, використовуються останні отримані дані; останній графік зберігається і після перезапуску Home Assistant. Атрибут `schedule_sources` сенсора **Електрика** показує джерело кожного дня: `yasno`, `dtek` або `known`.

Налаштування: **група** (наприклад `43.1`) та **інтервал оновлення** в опціях (1-30 хвилин, оптимально 2-5). Назви наявних сутностей не змінюються. Сенсор **Графік змінено** - час, коли планові відключення сьогодні та далі справді змінились. Кнопка **Оновити графік** запитує графік одразу. Діагностика запису містить сирі дані обох джерел.

## Відключення вашого будинку (необов'язково)

Графік групи та ознака екстрених відключень Yasno нічого не кажуть про конкретний будинок. [Сайт ДТЕК](https://www.dtek-kem.com.ua/ua/shutdowns) знає поточне відключення кожного будинку: аварійні чи планові роботи, початок і орієнтовне відновлення. Інтеграція може запитувати його для вашої адреси.

Сторінки сайту закриті капчею, запит адреси - ні: йому потрібна лише CSRF-пара сайту (cookie `_csrf-dtek-kem` і заголовок `X-CSRF-Token`). Її беруть один раз з браузера:

1. Відкрийте https://www.dtek-kem.com.ua/ua/shutdowns і пройдіть перевірку «Я людина».
2. Відкрийте інструменти розробника (F12) → **Network**.
3. На сайті введіть свою вулицю й оберіть її зі списку.
4. У **Network** знайдіть запит `ajax` → права кнопка → **Copy → Copy as cURL** (будь-який варіант).
5. Вставте його на кроці **Адреса** під час налаштування або в **Параметри → Відключення будинку (сайт ДТЕК)** і оберіть будинок. Очистіть там обидва поля, щоб перестати відстежувати будинок.

Вулиця береться із запиту (точно як на сайті, наприклад `вул. Прикладна`); квартири не відстежуються - ДТЕК знає лише будинки. Коли сайт перестане приймати пару, Home Assistant попросить новий запит («Потрібна повторна автентифікація»); до того сенсори адреси недоступні, графік групи працює далі.

Сутності адреси: **Електрика в будинку** (`normal` / `emergency` / `planned` / `stabilization` / `other`, атрибути `reason`, `start`, `end`, `groups`, `dtek_updated_on`, `last_success`), **Початок відключення будинку**, **Орієнтовне відновлення в будинку**. Календар показує аварійні та планові роботи будинку з точним часом. CSRF-пара зберігається як пароль і прибирається з діагностики.

Сайт закритий Imperva і інколи відповідає сторінкою з капчею. Тоді інтеграція питає знову через 30 хвилин, годину, далі кожні 2 години (капча зазвичай минає сама за кілька годин, і збережений запит знову працює); cookies Imperva зі вставленого запиту (`visid_incap_*`, `incap_ses_*`) теж надсилаються, тож капча з'являється рідше. Якщо капча триває 24 години, Home Assistant попросить новий запит («Потрібна повторна автентифікація»). Без даних 2 години **Електрика в будинку** показує `normal` з атрибутом `stale: true` (останнє відоме відключення могло давно закінчитись); атрибути `captcha_since` і `next_request` показують стан капчі.

## Telegram-бот ДТЕК (необов'язково)

Офіційний бот ДТЕК Київські електромережі, `@DTEKKyivskielectromerezhibot`, повідомляє про відключення за адресою вашого рахунку та про ваші заявки. Інтеграція питає його через **вашого власного** бота. Telegram дозволяє підключити бота до акаунта лише для вибраних чатів (Автоматизація чатів, Premium не потрібен), тож Home Assistant має доступ тільки до цього чату й зберігає лише токен вашого бота.

1. Спершу скористайтеся ботом ДТЕК самі: у ньому має бути доданий ваш рахунок (адреса).
2. У `@BotFather` створіть **нового** бота (не того, якого вже читає інша програма або інтеграція) й увімкніть **Secretary Mode** та **Bot-to-Bot Communication Mode**.
3. Telegram → **Налаштування → Мій акаунт → Змінити → Автоматизація чатів**: додайте свого бота, **лише вибрані чати** → бот ДТЕК, дозвольте тільки **Reply to Messages**.
4. У чаті з ботом ДТЕК натисніть «💡Можливі відключення» і дочекайтеся відповіді.
5. **Параметри → Telegram-бот ДТЕК**: вставте токен, вкажіть вулицю й будинок так, як їх пише бот (наприклад `вул. Прикладна, 1А`). Щоб прибрати бота, залиште там обидва поля порожніми.

Пристрій «ДТЕК: Telegram-бот»: **Відключення будинку** (`normal` / `emergency` / `planned` / `stabilization` / `other`, атрибути `reason`, `start`, `end`, `other_addresses`, `last_reply`, `last_success`; `normal` - ДТЕК не зафіксував відключень за жодною вашою адресою, `unknown` - бот назвав лише іншу вашу адресу; жоден із них не гарантує, що світло є; без відповіді 2 години - недоступний), **Початок відключення**, **Орієнтовне відновлення**, **Заявка** (`open` / `done` / `none`, атрибути `number`, `status` (текст ДТЕК), `address`, `created`, `message`, `message_date`), **Останнє повідомлення**, **Стан бота**, кнопка **Запитати бота ДТЕК**.

Запити видно у вашому чаті з ботом. Home Assistant лише читає інформацію й ніколи не подає заявок. Протягом 10 хвилин після того, як ви користувалися чатом, він туди не пише. Telegram дозволяє боту писати лише в чат, де було повідомлення за останні 24 години: після довшої перерви (**Стан бота** - немає доступу до чату) один раз натисніть «💡Можливі відключення» самі.

## Особовий рахунок Yasno (необов'язково)

Сума до сплати й показники лічильника за номером особового рахунку Yasno - ті самі дані, що в застосунку YasnoMobile. Потрібен лише номер: без входу, нічого не треба оновлювати. Вкажіть його на кроці **Особовий рахунок Yasno** або в **Параметри → Особовий рахунок Yasno** (очистіть поле, щоб перестати відстежувати рахунок).

Окремий пристрій «Yasno: рахунок …»: **До сплати** (адреса й ознаки рахунку в атрибутах), **Рекомендована сума до сплати** (варіанти в `amounts`), **Наступне нарахування** (кінець - `end`), **Дата останніх показників**, **Показник: день / ніч / …** (кВт·год, лише зони вашого лічильника). Оновлення щогодини; номер рахунку прибирається з діагностики.

Передати показники - дія `svitlo_kyiv.submit_meter_readings` (`day`, `night`, `peak`, `half_peak`, `single`, цілі кВт·год, усі зони лічильника); повертає `fee_id`, `balance`, `is_enrolled_later`. Показники, менші за останні прийняті, або зони, яких немає в лічильнику, відхиляються ще до відправки.

<!-- Badges -->

[gh-release-url]: https://github.com/uhodav/ha-svitlo/releases/latest
[gh-downloads-url]: https://github.com/uhodav/ha-svitlo/releases
[hacs-url]: https://github.com/hacs/integration
[hacs-image]: https://img.shields.io/badge/hacs-default-orange.svg?style=flat-square

<!-- References -->

[home-assistant]: https://www.home-assistant.io/
[hasc-install-url]: https://my.home-assistant.io/redirect/hacs_repository/?owner=uhodav&repository=ha-svitlo&category=integration
[hacs-install-image]: https://my.home-assistant.io/badges/hacs_repository.svg
[calendar-card]: https://www.home-assistant.io/dashboards/calendar/
