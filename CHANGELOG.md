# Changelog

## 0.12.0

- DTEK Telegram bot: fewer questions. Choose **Voltage sensors of the inputs** in **Options → DTEK Telegram bot**, and the bot is asked a minute after the electricity goes off or comes back on any input, once more 10 minutes after a loss, every 30 minutes while it is off, every hour when the outage of the house is already known, and only every 12 hours while the electricity is on. Without the sensors nothing changes: every 30 minutes.
- While the electricity is on, the last answer is shown for 13 hours instead of 2.

## 0.11.0

**Breaking:** the outage of the house from the DTEK website is removed. The website kept answering with a captcha, and a pasted request worked only for a few hours. Use **Options → DTEK Telegram bot** instead: it gives the same data without a captcha.

- Removed: the item **House outage (DTEK website)** of the options and the address step of the setup, the sensors **House electricity**, **House outage start**, **House estimated restoration**, the outage of the house in the calendar, and the requests for a new cURL.
- The saved cookies of the website and these sensors are deleted at the first start.
- In automations replace **House electricity** with **House outage** of the device «DTEK: Telegram bot»: the same states and the attributes `reason`, `start`, `end`. There is no `stale`: without an answer for 2 hours the sensor is unavailable, and `unknown` means the bot named only another address or its answer was not recognised.
- The group schedule does not change. Its copy from outage-data-ua stays.

## 0.10.5

- DTEK Telegram bot: the answer «За Вашими адресами наразі не зафіксовано відключень» was taken for a service message, and the bot looked silent. **House outage** is now `normal` then.
- A done request («Статус: Виконана») has the state `done` instead of `open`, and is not asked about any more.

## 0.10.4

- DTEK Telegram bot: every section of the bot takes only its own buttons, so a question asked from the section of requests got no answer. The integration now always opens the menu first.
- The bot changes the order of the words of a street from answer to answer; the address is now recognised in any order. The house still has to match completely.
- An outage named by the bot is shown even when its question was not seen.

## 0.10.3

- **Request** of the DTEK Telegram bot has the attributes `status`, `address` and `created` from the section «Перевірити статус заявки».
- The first question after a restart was skipped: the own question from before the restart was taken for one of the user. Reading sections no longer pause the questions for 10 minutes; filing a request or entering readings still does.

## 0.10.2

- DTEK Telegram bot: after a pause the bot only returns to its menu and loses the first message, so every scheduled question failed. The question is now sent again when the bot wakes up.
- An answer that is not recognised is written to the log.

## 0.10.1

- Sensors of the next outage (type, start, end, duration, countdowns) were unavailable after a restart during emergency shutdowns, when planned outages were known too: an all-day event could not be compared with one that has an exact time.

## 0.10.0

The outage of your house without the captcha of the DTEK website: from the official Telegram bot of DTEK Kyiv grids.

- New item of the options: **DTEK Telegram bot**. Home Assistant asks `@DTEKKyivskielectromerezhibot` every 30 minutes through your own bot, connected to your Telegram account for this one chat only (Chat Automation). No access to other chats, no cURL.
- New device with **House outage** (reason, start, estimated restoration), **Outage start**, **Estimated restoration**, **Request** (state and last message of your request about no electricity), **Last message**, **Bot status** and the button **Ask the DTEK bot**.
- Only an outage of your address is shown as yours. When the bot names other addresses only, the state is unknown, not «no outage».
- Home Assistant only reads: it never files requests, and it does not write to the chat for 10 minutes after you used it.
- With the bot set up the integration does not ask for a new cURL request any more.

## 0.9.2

A request pasted from the browser was often refused with «The DTEK website does not answer», while the website worked: Imperva had shown Home Assistant a captcha page, and that was reported as no answer.

- A captcha page is retried once; the form tells it apart from a website that does not answer and says what to do.
- Re-authentication keeps the pasted request even when Imperva refuses the check: the integration asks the website again later by itself.
- Imperva cookies set by the answer of the check are kept with the request.

## 0.9.1

The options were hard to understand: five items without a word about them.

- The options menu has three items, each explained on the menu itself with its current value: **Schedule update interval**, **Yasno personal account**, **House outage (DTEK website)** (it is the only source of the outage of your very house; Yasno and the account do not have it).
- «Stop tracking the house» / «Stop tracking the account» are gone: clear the fields of the item instead.
- Setup order: group → personal account → house outage.
- **Account balance** is renamed **Amount to pay**: the `balance` of Yasno is the amount to pay, as the app shows it (the entity id is kept).

## 0.9.0

Personal account of Yasno by its number: no login, no token to renew.

- New optional step «Yasno personal account» (also in the options menu, with «Stop tracking the account»): only the number of the personal account is entered; the integration checks it and keeps its id.
- A separate device «Yasno: account …» with the sensors **Account balance** (address and flags of the account in the attributes), **Recommended amount to pay** (offered amounts in `amounts`), **Next accrual** (start; `end` in the attributes), **Last readings date** and the last meter readings of every zone of the meter (**Meter reading: day / night / …**, kWh). Updated every hour; a failed request keeps the last data.
- New action `svitlo_kyiv.submit_meter_readings` (`day`, `night`, `peak`, `half_peak`, `single`; optional `config_entry_id`): submits the meter readings to Yasno, like the YasnoMobile app, and returns its answer (`fee_id`, `balance`, `is_enrolled_later`). Readings lower than the last accepted ones or for other zones than the meter has are refused before sending.
- The account number and id are removed from the diagnostics.

## 0.8.2

The captcha of the DTEK website (Imperva) goes away by itself: it lasted from 23:20 to 10:25 and then the saved request worked again. Asking for a new request after 2 hours was too early.

- After a captcha page the next request is made in 30 minutes, then 1 hour, then every 2 hours (not every 30 minutes): the website is asked less often while it shows the captcha. A successful answer resets it.
- A `403` block page of Imperva («Request unsuccessful») is treated like a captcha page (the same back-off), not as an error asked again at every update.
- The re-authentication («Re-authentication required») is started only after a captcha for 24 hours (was 2 hours). A rejected CSRF pair (HTTP 400) still starts it at once.

## 0.8.1

The Yasno provider of Kyiv was renamed (ПРАТ «ДТЕК КИЇВСЬКІ ЕЛЕКТРОМЕРЕЖІ» -> ТОВ «ДТЕК КИЇВСЬКІ ЕЛЕКТРОМЕРЕЖІ»): the integration did not find it and stopped getting the schedule.

- The provider is found without the legal form in its name (ПРАТ, ТОВ, ...); a region with one provider takes it.
- Without Yasno data the schedule of the DTEK website copy is used: the sensors and the calendar are not `unknown`.
- While the provider is not found, the last known schedule and the second source are kept between attempts.

## 0.8.0

The DTEK website (Imperva) started to answer the address request with a captcha page from time to time.

- A captcha page is not an error of the data: the next request is made in 30 minutes (not every update), so the website is not hammered; a successful answer resets it.
- The Imperva cookies of the pasted request (`visid_incap_*`, `incap_ses_*`, ...) are saved and sent with the CSRF pair; new ones from the answers are kept - with them Imperva shows the captcha less often.
- A captcha for 2 hours starts the re-authentication («Re-authentication required»): paste a fresh request from the browser.
- Without a successful answer for 2 hours the data is stale: **House electricity** shows `normal` (no outage) with the attribute `stale: true`, the calendar has no outage of the house. New attributes: `stale`, `captcha_since`, `next_request`.
- The Imperva cookies are removed from the diagnostics.

## 0.7.1

- The state of the calendar (`on`, current event) is the group schedule again; outages of the house are only in the event list. Automations that treat a running calendar event as a planned outage are not confused by an emergency of the house.
- Outages of the house in the event list have the address in `description` (planned group outages have `Definite`, the emergency flag `Emergency`): filter planned outages by `description == 'Definite'`.

## 0.7.0

Outage of your house from the DTEK website (optional).

- Address step in the setup and in the options: paste the `ajax` request of the address form of the DTEK website (Copy as cURL), then select the house of the street.
- The address request is not behind the captcha of the website; it only needs the CSRF pair of the website (cookie `_csrf-dtek-kem` and header `X-CSRF-Token`), taken from the pasted request.
- New sensors: **House electricity** (`normal` / `emergency` / `planned` / `stabilization` / `other`, with the reason of DTEK, start and estimated restoration in the attributes), **House outage start**, **House estimated restoration**.
- The calendar shows the emergency and planned works of the house with their exact time.
- When the website stops accepting the CSRF pair, Home Assistant asks for a new request (re-authentication); the group schedule keeps working.
- Options are a menu now: settings, address of the house, stop tracking the house.
- The CSRF pair is removed from the diagnostics.

## 0.6.0

Svitlo Kyiv: Kyiv only, second schedule source.

- The integration is renamed to `svitlo_kyiv` («Svitlo Kyiv»); the setup moves an existing `svitlo` entry with the same entity ids.
- Kyiv only: other regions and the DTEK Kyiv Oblast provider are removed; the setup asks only for the group.
- Second source: copy of the DTEK website schedule (Baskerville42/outage-data-ua); the latest schedule of each day wins.
- Emergency shutdowns are only a flag: the planned schedule of the day stays (DTEK copy or the last known one, kept across restarts).
- The last schedule is kept on request errors.
- **Update schedule** button attached to the device; minimal update interval 1 minute.
- **Schedule data changed on** sensor, diagnostics, `schedule_sources` attribute.

## 0.5.3

Svitlo: fork of [ALERTua/ha-svitlo-yeah](https://github.com/ALERTua/ha-svitlo-yeah).

- **Update schedule** button (`force_update_schedule`).
- **Last schedule request** sensor.
