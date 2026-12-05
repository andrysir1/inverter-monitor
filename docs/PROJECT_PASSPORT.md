


Автоматизація та моніторинг інверторів
Технічний паспорт • редакція 1.3 • 05.12.2026 (Київ)

01. Архітектура і правила роботи
Мета: багатокористувацький сервіс моніторингу, статистики та керування різними інверторами через штатні Wi-Fi адаптери. Mobile First PWA, українська мова, сервер FastAPI, PostgreSQL. Шари: transport → cloud/gateway → protocol → profile → device → collector → storage → energy → API → UI. Окремі модулі користувачів, секретів, розкладів і сповіщень. Хмара необов'язкова для майбутніх локальних підключень.
Статуси цього паспорта: «перевірено» означає повідомлений результат тесту, а не незалежний аудит репозиторію; «реалізовано» — за історією роботи; «план» — не введено в експлуатацію. Версії, яких немає в історії, не вигадуються. Перед кодом узгодити структуру, формули, інтерфейс, залежності; повні файли з шляхом і версією; один крок за раз; + означає підтвердження. Не переписувати робочі модулі без потреби. Не видаляти історію. Налаштування користувача лише через додаток.

02. Реєстр файлів і залежностей
Шляхи наведено за історією розробки, не за актуальним деревом GitHub. Невідомі версії потребують звірки.

Файл / група	Призначення і стан
app/main.py	v0.21.0, FastAPI, запуск модулів, тимчасові API, energy router; звірити актуальний код
app/database.py	asyncpg pool min1/max2, legacy measurements, connect/save/count/close
app/poller.py	Робочий старий збирач, не змінювати; інтервал ≥10 с, backoff 30/60 с
app/dess.py; app/modbus.py	Робочий DESS клієнт і читання SMG2, окремі від універсальних модулів
app/statistics.py	Стара статистика, інтеграція трапеціями, today; обмеження описані нижче
app/dashboard.py; app/security.py	Тимчасова мобільна панель, HTTP Basic, не остаточний UI
app/users.py; app/settings.py	Облікові записи, історія тарифів; публічні сесії ще не готові
app/core/transactions.py	Спільні транзакції, ContextVar, вкладені savepoints, контроль задачі-власника
app/vault/base.py; encryption.py; storage.py; service.py	AES-256-GCM, AAD, CAS, авторизація ресурсів; storage v1.1.0
app/cloud_accounts/base.py; storage.py; service.py	Облікові записи хмар, Vault, атомарна реєстрація; storage v1.1.0
app/clouds/base.py; dessmonitor.py; loader.py; registry	Провайдери, автентифікація, exchange, реєстр
app/protocols/base.py; Modbus RTU adapter	Контракти команд, перевірка, декодування; тільки читання
app/profiles/anenji/4_2kw_24v.json	profile_version 1.0.0; anenji_4_2kw_24v
app/profiles/registry.json; profile loader/verifier	Підбір, верифікація профілів; точні шляхи loader/verifier звірити
transport / gateway modules	HTTP transport, CloudGateway, спільний провайдер; точне дерево звірити
app/devices/base.py; profiled.py	DeviceInfo/Connection/Measurement; ProfiledDevice v1.0.0, виправлено profile_version
app/devices/registry.py; loader.py; manager.py	Фабрика адаптерів, власність, internal_test, менеджер і блокування
app/devices/storage.py; restore.py	Реєстрація, конфігурації, відновлення; restore v1.1.0
app/discovery/base.py; registry; loader; service; matcher; verifier	Пошук, кандидат, перевірка; verifier v1.1.0
app/discovery/adapters/dessmonitor.py; registration.py	Пошук через хмару, реєстрація v1.0.0, за замовчуванням disabled
app/energy/integration.py; quality.py; balance.py; samples.py	Інтеграція, покриття, баланс, лічильники зразків
app/energy/history.py; aggregation.py	v1.1.0 обидва; агрегати schema 2
app/energy/storage.py; worker.py	Агрегати, checkpoint, backfill і rollup
app/energy/reader.py; api.py	reader v1.0.0; API доби/місяця, Basic auth
app/collector/base.py; storage.py	DeviceKey/PollPolicy/PollResult, одиночне сховище v1.0.0
app/collector/batch_storage.py	v1.0.0, експериментальний атомарний пакетний запис, не активовано
app/tests/collector_batch_load_test.py	v1.0.0, три PASS на тимчасових таблицях; у пізніше наданому вихідному файлі ліміт 5000, версія 1.0.0; текст помилки ще 1–1000; коміт звірити
app/tests/collector_batch_wal_test.py	v1.0.1, постійні ізольовані таблиці, 4 короткі PASS і 2 FAIL за чергою; додатково 600 с PASS
app/collector/idempotency.py	v1.0.0, атомарні квитанції UUID/SHA-256, не активовано
app/tests/collector_idempotency_test.py	v1.0.0, 23/23 PASS
app/tests/collector_idempotency_load_test.py	v1.0.0, WAL 1000/90 с PASS
app/collector/buffer.py	v1.0.0, RAM FIFO, незмінні пакети, явне підтвердження, не активовано
app/tests/collector_buffer_test.py	v1.0.0, 67/67 PASS
app/tests/collector_database_load_test.py	v1.0.1, постійні ізольовані таблиці; одиночний запис
app/tests/collector_service_test.py; collector_load_test.py; collector_timing_test.py	Сервіс, синтетичне навантаження, таймінги; timing v1.0.0
app/tests/registry.json; runner.py	runner v1.2.0; реєстр тестів, пізніші тести не всі інтегровані
app/tests/restore_test.py; restore_integration_test.py; restore_live_test.py	Відновлення, інтеграція, реальний інвертор
app/tests/registration_storage_test.py; app/devices/storage_test.py	Перевірка реєстрації та сховища
Код.gs; inverter.gs; automation.gs; mail.gs	Окрема робоча GAS автоматизація
03. База даних і статистика зберігання
PostgreSQL 16, 6 GB NVMe, 0.2 vCPU/512 MB, приватне TLS з'єднання, одна репліка, без підтвердженого резервування. Legacy measurements: id BIGSERIAL, measured_at TIMESTAMPTZ, response_ms, operating_mode, grid_voltage/frequency/power, output_voltage/frequency, load_power/percent, battery_voltage/current/power/charge_power/discharge_power, solar_voltage/current/power, dc_temperature, inverter_temperature, balance_power; індекс measured_at. Немає device_id у legacy, не видаляти сирі дані.
users: id, username/email unique, password_hash, is_active, email_verified, created_at,last_login. user_settings: user_id,tz,language,currency,updated_at. tariff_history: user_id,тип, ставки, day/night start, tz,currency,effective_from; історія ставок. registered_devices/device_connections: складений ключ user_id/device_id, власність. cloud_accounts/cloud_account_credential_refs, vault_secrets: версії CAS і перевірка власності. collector_measurements: user_id/device_id/measured_at, last_confirmed_at, values_json, response_ms, record_type, confirmation_count, gap_before; унікальність часу для пристрою. Точну DDL звірити.
energy_aggregates: ключ user_id/device_id/resolution/configuration_key/period_start, period_end, schema_version, payload JSONB, source_cutoff, finalized, revision, timestamps. energy_aggregation_state: checkpoint, CAS/advisory lock. schema 2 містить day/night, coverage, sample counts; schema 1 не видалено. План зберігання: 24 год — 5 хв; 1–7 діб — годинні; 7 діб–рік — добові. Не виконувати очищення сирих даних до окремого погодження. Відсутність даних не є нулем.

04. Інфраструктура
Приватний GitHub andrysir1/inverter-monitor, main, Northflank CI/CD, сервіс inverter-monitor, project default, Europe-West London. Один інстанс 0.1 vCPU/256 MB. URL: https://site--inverter-monitor--99g5qfbytdxp.code.run . Dashboard: https://app.northflank.com/t/okriss-team/project/default/services/inverter-monitor . Procfile: web: uvicorn app.main:app --host 0.0.0.0 --port $PORT; порт 8080. requirements: fastapi, uvicorn, httpx, asyncpg, cryptography. Env: DESS_USER, DESS_PASSWORD_HASH, DESS_PN, DESS_SN, DESS_DEVCODE, DESS_DEVADDR, DATABASE_URL, WEB_USER, WEB_PASSWORD. Значення секретів не включати. VAULT_ACTIVE_KEY_ID/VAULT_KEYS_JSON ще не налаштовано постійно. Не підвищувати тариф до тестів. Користувацький ПК історично Windows 7 32-bit, Chrome, RAM 2 GB; уникати зайвих дій, давати повний код.

05. Протоколи і пристрої
ANENJI 4.2 кВт/24 В, штатний Wi-Fi, DESSMonitor, devcode 2376, devaddr 1. Дві FLD 12 В 60 А·год послідовно = 24 В 60 А·год. SBU=2, SUB=3. Контроль через bse_eybond_ctrl_49, перевірка sy_eybond_read_49; Modbus запис не перевірений. DESS public API https://web.dessmonitor.com/public/; authSource, source=1, company-key; SHA1(salt+SHA1(password)+'&'+encoded params), після входу SHA1(salt+secret+token+'&'+encoded params), urlencode safe='@', порядок параметрів важливий. TTL 432000 с, refresh за годину. sendCmdToDevice з pn/sn/devcode/devaddr, hex uppercase. Не публікувати секрети. Старий querySPDeviceLastData кешувався близько 292 с; пряме хмарне опитування SMG2 близько 2 с.
Modbus RTU read-only команда 01 03 00 C9 00 1F D4 3C, регістри 201–231, CRC FFFF/A001 little-endian, відповідь 67 байт. 201 mode 0 poweron/1 standby/2 mains/3 offgrid/4 bypass/5 charging/6 fault; 202 grid V/10; 203 Hz/100; 204 signed grid W; 205 inverter V/10; 206 signed A/10; 207 Hz/100; 208 inverter W; 210 output V/10; 211 signed A/10; 212 Hz/100; 213 signed load W; 215 battery V/10; 216 signed A/10; 217 signed battery W (+ charge, − discharge); 219 PV V/10; 220 PV A/10; 223 PV W; 225 load%; 226 DC temp; 227 inverter temp. 209/224 не підтверджено; SOC недостовірний, лічильники енергії не підтверджені. 201 не є Output priority. Signed16: ≥32768 відняти 65536.
Профіль anenji_4_2kw_24v, profile_version 1.0.0, modbus_rtu/smg2, verified on one device. Автовибір за provider/code/model, code сам по собі не доводить модель; ручне підтвердження. Discovery queryPlants → webQueryCollectorsEs → queryCollectorDevices; queryDeviceInfo не вдався. Верифікація ≥3 зразків, реєстрація не старше 15 хв, deterministic device ID, disabled/read-only. Restore використовує спільний провайдер на account, перевіряє ownership, profile_version, enabled, code/address. Відключення одного gateway не закриває спільний provider.
План: 15–20 експериментальних профілів Eybond, Voltronic PI30/PI18, MUST, Solarman/Deye, Growatt; ліцензії та штатні свистки; 5–10 потім 20 бета-пристроїв. Рівні 0–4: профіль, підключення, моніторинг, керування, повна підтримка. Нові профілі read-only до перевірки команд. Окремий локальний сканер: локальний пошук → дозволена хмарна ідентифікація → бібліотека → повторна локальна перевірка; порівняти показники із затримкою, використати авторизовані дані сервера. Пряме локальне підключення ще не підтверджено.

06. Безпека
PBKDF2 SHA256 600000, random salt 32 bytes, constant-time, asyncio.to_thread. Vault AES-256-GCM key32 nonce12, AAD identity/version/key/algorithm; CAS, авторизація ресурсів fail closed. CloudAccountService(encryption) атомарно реєструє account і credential refs, read_credential внутрішній, перевірка active/enabled. Парольний hash хмари також секрет. Поки тимчасові ключі, немає готових публічних сесій, email verification/reset/rate limit. Тимчасовий HTTP Basic WEB_USER/WEB_PASSWORD, 503 якщо відсутні, 401 якщо неправильні, no-store. Потрібні постійні ключі, резервні копії та аудит SSRF/доступу/відновлення; HTTP transport HTTPS, без redirects/trust_env, але не повністю SSRF-safe. Не вмикати користувачам неперевірені адаптери.

07. Збір даних і пакетний запис
Ціль: опитування 5 с за наявності свіжих даних; поточна модель активний 10 с, неактивний 20–30 с (тести 30). Незалежне опитування пристроїв, shared cloud account, ізоляція помилок. Change-only із heartbeat, last_confirmed_at, confirmation_count, gap_before. Не прирівнювати втрату зв'язку до незмінності. Старий poller працює окремо.
Одиночний запис: транзакція на вимірювання, два тайм-аути, advisory lock, ownership, latest, insert/update. Пакетний модуль v1.0.0: нормалізація, групування ключів, сортування за пристроєм/часом, пакетні блокування, перевірка, latest, insert/update через JSONB recordset; атомарність. Підтвердження незмінності об'єднуються; initial/changed/heartbeat/recovered/sample; конфлікт відхиляє пакет. Ідемпотентність перевірено із симуляцією втрати підтвердження; реальна мережева аварія та конкурентні записувачі ще не перевірені.
Погоджено 05.12 13:58: max batch 50, flush 1 с, один записувач, неповний пакет за таймером, буферизація коротких перевантажень, контроль черги. RAM-буфер не є гарантією збереження при аварії. Повторні спроби, backpressure, відновлення і постійне сховище ще перевірити. Не активовано у production.

07.1. Ідемпотентність та аварійна черга
CollectorIdempotency v1.0.0: UUID4, канонічний JSON format_version=1, SHA-256 нормалізованого пакета, незмінний snapshot. Одна коренева транзакція з synchronous_commit=on, statement_timeout 10 с, lock_timeout 5 с; вкладений пакетний запис. Повтор UUID з тим самим hash/count повертає попередній результат, з іншим — помилка. Відхилення неповної квитанції та виклику всередині чужої транзакції. Таблиця collector_batch_receipts: batch_id UUID PK, payload_hash TEXT (64), measurement_count INTEGER >0, result_json JSONB, created_at TIMESTAMPTZ, committed_at TIMESTAMPTZ; result_json і committed_at одночасно NULL або NOT NULL. Запис квитанції і вимірювань атомарний. Очищення ще не реалізовано.

Погоджена схема: RAM → SQLite → PostgreSQL. RAM 2000 вимірювань, оцінковий бюджет 16 МіБ, batch 50, flush 1 с, один споживач. SQLite бюджет 1 ГіБ конфігурований; повтори 1, 2, 5, 10, 30 с, далі 30 с. Не видаляти незбережені пакети за віком; не перезаписувати старі дані. При вичерпанні ресурсів — явний backpressure, призупинення приймання, діагностика і позначення пропусків. Хронологія кожного пристрою забезпечується збирачем. RAM звільняти тільки після стійкого commit SQLite; SQLite видаляє пакет тільки після підтвердження PostgreSQL. Постійний диск Northflank ще не підключено: ephemeral storage не гарантує відновлення після redeploy. RAM до commit SQLite також не захищена від аварії.

Буфер v1.0.0: bytes JSON + оцінкові 256 байтів overhead на запис; asyncio.Condition, deque, один inflight пакет, UUID незмінний при retry, acknowledge звільняє місткість, close дозволяє drain. Пороги warning 75%, critical 90%; inflight враховується у лімітах. wait_for_capacity не резервує місце. FIFO за порядком приймання, не сортування за часом. Перевірити спільну валідацію зі storage (зокрема заборонені поля), паралельне приймання, backpressure і повний RSS; поки автономний модуль.

07.2. Погоджена політика очищення квитанцій
Після стійкого видалення/позначення пакета у SQLite — окреме пакетне підтвердження PostgreSQL, лише потім резервні 24 год і дозвіл очищення. Непідтверджені квитанції не видаляти за віком. Інтервал очищення 15 хв, до 1000 квитанцій за транзакцію; warning 512 МіБ, critical 1 ГіБ, конфігуровані. Контроль обсягу, кількості, віку найстарішої; збір триває до вичерпання ресурсів. Очищення не зачіпає вимірювання. Оцінка при 2 пакетах/с: 195 МіБ/добу, 1.33 ГіБ/тиждень, 5.71 ГіБ/30 діб, 69.5 ГіБ/рік без очищення; фізичний розмір залежить від VACUUM/індексів. Потрібен захист від старих резервних копій SQLite після видалення квитанцій: контрольні послідовності пакетів і стійка межа повтору; конкретна схема writer ID/sequence/watermark, fencing та обробка пропусків ще потребує погодження. UUID сам по собі після видалення квитанції недостатній. Не активувати очищення до перевірки цього механізму.

08. Енергія, формули та тарифи
Метрики: PV, load, grid import/export, battery charge/discharge. Інтеграція трапеціями між фактичними зразками, точний перетин нуля, clipping, UTC aware; max gap 30 с, пропуски не нуль. Якість expected/covered/missing seconds, coverage %, sample counts, missing/partial/complete/not_applicable. kWh є розрахунковою оцінкою з виміряної потужності, не показом лічильника. Загальний фізичний residual = PV + grid import + battery discharge − load − grid export − battery charge, тільки спільне покриття. Не називати residual доведеними втратами. Battery delta = charge − discharge. UI: charge +, discharge −; PV/import +, export/load −. Користувацький баланс будинку (сонце+мережа−споживання−розрахункові втрати) потребує остаточного узгодження окремо від residual; не подвоювати АКБ.
День/ніч/загалом одночасно, ніч 23–07, конфігурація тарифів незалежна від SBU. Ставки 4.32/2.16 грн/кВт·год, single/dual/none, історичні effective dates. Нова історія: 5-хв добові, добові помісячні, UTC/local boundaries, агрегати schema2. Worker legacy_owner/legacy_inverter, batch12, rollups24, backfill5 с, normal/error60 с, finalization delay60 с. Reader daily288 points, monthly finalized day або 5-min fallback; API /api/temporary/energy daily/monthly/capabilities. Старі /api/temporary/live, /api/temporary/statistics, /health. Невирішено: late correction, фіналізація при тривалому outage, race pending cutoff, hourly fallback, cache, multi-device migration, історичні тарифи в розрахунку. Grid idle за потужністю не доводить відсутність мережі.

09. Інтерфейс
Mobile-first PWA, темна тема, помірне світіння, українська. Чотири екрани: Головна, Статистика, Керування, Профіль. Головна: сонце зверху, інвертор центр, мережа зліва, будинок справа трохи вище центру, АКБ знизу; довгі стрілки, швидкість залежить від потужності, без назв біля іконок. Сонце #FFD600, мережа #00BFFF, будинок #C45CFF, АКБ #00D884 (приглушити за потреби). |W|<1000 — Вт, інакше кВт. Баланс день/ніч білими цифрами, заряд +/розряд −. АКБ кольори за min offgrid/on-grid/float/bulk, пороги не показувати. Короткий tap, пульсація рамки, bottom sheet, Статистика; без long press. АКБ день/ніч charge/discharge/delta; мережа періоди споживання/простою. Без вибору загальний баланс. Назва інвертора з бібліотеки, останнє фактичне оновлення, лише поточний режим, без наступного перемикання. Без окремого журналу команд у UI; фактичні зміни на графіку.
Статистика: фактична потужність, не дельти; добова таблиця загалом/день/ніч, спільний tooltip усіх джерел, безперервний scroll діб/місяців, ніч цілісна, перемикач день/ніч не змінює графік, тонкі плавні лінії без спотворення. Налаштування нічного тарифу в тарифах. Тимчасова панель не остаточний дизайн. План: кілька пристроїв/об'єктів, сімейний доступ, CSV/Excel, офлайн останні дані, контроль якості, тарифи/витрати.

10. Автоматизація
Окремий GAS: SBU перша команда 06:45, обов'язкова перевірка 06:50, повтори до 07:00; SUB 23:01 або пізніше, повтори кожні 5 хв до підтвердження. Поза вікнами не втручатися, ручне керування. ON/OFF не змінює режим. Europe/Kyiv. Sheets Керування (A1:B11) і Журнал. Код.gs setup очищає налаштування — не запускати повторно без потреби. inverter.gs HMAC SHA256 path-only, queryCtrlFieldKey/ctrlDevice, token/Auth/sign/project DESS/i18n, DESS_SECRET/TOKEN/AUTH у properties. automation.gs minute trigger, lock, verify; mail.gs email toggle/recipient. Успішне реальне перемикання та email підтверджені. Недоліки: expiry auth, вечірній цикл до півночі, перевірити. Не ламати GAS при розвитку нового сервісу.
План першого комерційного релізу: офіційні графіки відключень, централізовані адаптери операторів, опитування не частіше 30 хв, черга клієнтів. Оператор/група необов'язкові; lead time перед відключенням, режим і час дозаряду після відновлення, повернення в обраний режим. Розклад і ручне керування в додатку.

11. Реєстр тестування
Результати з історії, не повторно виконані при створенні паспорта.

Тест	Результат
Загальний runner	371/371: encryption60, vault storage50, vault service40, cloud accounts40, transactions40, account service41, discovery100
Device manager	32/32
Discovery registration	50/50
Energy history	100/100
Restore unit/integration/storage/registration/live	55+31+37+42+23 = 188/188; контрольна точка 34: 165/165 до live
Collector service	45/45, commit 71b3b41
Collector synthetic load	1000/64 workers 31.51/s, 20% active, недостатньо; 100% devices seen
Collector timing	1000/128 workers, 20% active, 46.649/46.667/s, p95 response 2.088s, clean shutdown
DB single 100/500/1000, 20% active, 4 workers	4.666/23.333/46.631/s; no errors/drop
DB single 1000, 100%, 4 workers	64.711/s deadline, 3135 dropped, FAIL
DB single 1000, 100%, 8 workers	61.511/s deadline, 3378 dropped, FAIL
Batch 25	8997/8997, 99.722/s deadline, 360 batches, max queue19, P95 23.233ms, P99 92.899ms, queue P95 267.382ms, PASS
Batch 50	9000/9000, 99.444/s deadline, total99.986/s, 180 batches, max queue13, P95 22.49ms, P99 83.412ms, queue P95 514.784ms, PASS
Batch 100	8998/8998, 99.111/s deadline, total99.602/s, 92 batches, max queue149, P95 81.228ms, P99 1594.328ms, queue P95 946.958ms, PASS
У трьох batch тестах 1000 verified, zero integrity errors/drop, cleanup yes. Тимчасові таблиці, без звичайного WAL; не порівнювати як рівнозначні виробничі тести. 90 с, active100, change50, flush1. Відмінність scheduled 8997/9000/8998 — межа генерації, не втрата прийнятих даних. Перевірка latest/count/order не доводить кожне проміжне значення; потрібен окремий тест повної історії.
Команди (Northflank Shell):
python -m app.tests.collector_batch_load_test --devices 1000 --batch 50 --duration 90 --active 100 --change 50 --flush 1
python -m app.tests.collector_database_load_test --devices 1000 --workers 4 --duration 90 --active 100 --change 50
python -m app.tests.collector_timing_test --devices 1000 --workers 128 --delay 2 --duration 120 --warmup 30 --active 20
python -m app.tests.restore_test
python -m app.tests.restore_integration_test
python -m app.tests.restore_live_test
python -m app.tests.registration_storage_test
Live restore: реальний ANENJI read-only, тимчасовий AES key, rollback тестових даних, 23/23, два цикли restore, не повний рестарт сервера. DB load v1.0.0 CREATE SCHEMA permission denied; v1.0.1 unique test tables, cleanup. Не використовувати CREATE SCHEMA. Shell $1/$2 у подвійних лапках розгортаються — quoted heredoc.

Серія WAL — 05.12.2026, 14:28–14:49
v1.0.0 зупинилася до навантаження: asyncpg повертає relpersistence як bytes b'p'. Очищення успішне. v1.0.1 використовує relpersistence::text, перевіряє постійність таблиць, synchronous_commit=on і fsync=on, виводить wal_level. Успішний запуск підтверджує проходження цих перевірок; конкретне значення wal_level на фінальних скриншотах не видно. Унікальні таблиці public.collector_bench_<uuid>_{u,d,m}, без CREATE SCHEMA, один записувач, batch 50, flush 1s, 90s, active100%, change50%. Робочий збирач не змінено.

Пристрої	Ціль/с	Deadline/с	Total/с	Scheduled=completed	Пакети	Pending	Max queue	P95 запису мс	P99 мс	P95 черги мс	МіБ	Результат
1000	100	99.444	99.300	8999	180	49	14	84.186	110.287	520.545	7.250	PASS
1500	150	149.444	148.780	13498	270	48	28	61.301	145.135	343.55	9.945	PASS
2000	200	199.444	198.256	17999	360	49	50	64.951	165.019	253.819	12.656	PASS
2500	250	249.444	247.597	22495	450	45	69	63.875	153.556	286.515	16.875	PASS
3000	300	299.444	296.972	26998	540	48	143	84.692	192.898	176.192	19.484	FAIL
5000	500	499.444	494.662	44992	900	42	206	101.417	194.508	284.176	33.680	FAIL
Усі шість запусків: failed=0, dropped=0, integrity_errors=0, verified_devices=ціль, cleanup yes, database closed yes. FAIL при 3000/5000 через max queue >100 (2 пакети), не через втрату прийнятих вимірювань. Різниця між теоретичною та запланованою кількістю 1–8 — недолік генератора на межі часу; не гарантує повноти всіх вимірювань. Перевірка latest/count/order, не кожного історичного значення. 2500 — найбільше протестоване навантаження з PASS, не доведена межа тривалої роботи. 5000 — короткочасна обробка без втрат запланованих даних, не виробнича місткість. Фізична межа невідома. Порівняння з одиночним записом 64.69/с дає приблизно 7.65 раза за спостереженою швидкістю, але різні навантаження та критерії; не контрольований коефіцієнт прискорення. Ресурси не збільшували.

Команда (N = 1000,1500,2000,2500,3000,5000):

python -m app.tests.collector_batch_wal_test --devices N --batch 50 --duration 90 --active 100 --change 50 --flush 1
Історично ліміт CLI змінено sed з 1000 до 5000 (рядки 998–1002); пізніше наданий вихідний файл уже містить 5000, default 1000, версія 1.0.0. Стан коміту окремо не звірено. Погоджено завершити короткі тести, зберегти паспорт v1.1, потім тривалий тест 600 с, відновлення, ідемпотентність і інтеграція. Початкова ціль 1000, batch 50/1s/1 writer, без збільшення ресурсів.

11.1. Тривалий WAL — 05.12, 15:23
python -m app.tests.collector_batch_wal_test --devices 1000 --batch 50 --duration 600 --active 100 --change 50 --flush 1

PASS: 59997/59997 scheduled/completed; deadline 99.917/s, total 99.888/s; pending 47, max queue 41, 1200 batches, avg 50; P95 105.904 ms, P99 197.353 ms, queue P95 515.023 ms; 35225 rows, 33.086 MiB. 1000 verified, failed/dropped/integrity 0, cleanup yes. Перший запуск перервано при переході Shell → Metrics; повтор завершено. CPU ~0.025–0.03 vCPU, RAM 120–125 MiB спостерігалися під час перерваного запуску, не підтверджені для завершеного. 15:25 перевірка залишків: SELECT schemaname, tablename FROM pg_tables WHERE left(tablename, 16) = 'collector_bench_' ORDER BY tablename — 0 рядків. Сам SELECT read-only; database.connect може ініціалізувати legacy таблиці.

11.2. Ідемпотентність — 05.12, 15:42–15:50
python -m app.tests.collector_idempotency_test — 23/23 PASS. Реальні транзакції PostgreSQL на TEMP таблицях, перевірка першого запису, повтору, конфлікту hash, старого повтору після нового, rollback запису та квитанції, повтору після симульованої втрати відповіді, нового екземпляра сервісу, некоректного UUID. Чотири квитанції, вісім підтверджень; cleanup yes. Не реальний розрив мережі, не рестарт процесу, не конкурентні записувачі.

python -m app.tests.collector_idempotency_load_test --devices 1000 --batch 50 --duration 90 --active 100 --change 50 --flush 1

PASS: 8997/8997, deadline 99.444/s, total 99.218/s, pending 47, max queue 18, 180 batches avg 49.98, batch P95 74.740 ms/P99 147.134 ms, queue P95 520.279 ms. 6849 rows, 7.039 MiB; 1000 verified, failed/dropped/integrity 0. 180 квитанцій на 8997 вимірювань; 18/18 повторів попереднього пакета після нового; expected/actual confirmations 9997 (1000 seed без квитанцій). Write P95 54.525/P99 146.151 ms; replay P95/P99 56.104 ms. Квитанції 0.203 MiB, разом 7.242 MiB, overhead 2.89%, 1183.29 bytes/receipt; receipt integrity 0, cleanup усіх тестових таблиць yes, DB closed. Порівняно з WAL baseline 99.300/s різниця ~0.083%; не доказ максимальної місткості.

11.3. RAM — 05.12, 16:01
python -m app.tests.collector_buffer_test — 67/67 PASS, failed 0. 2000 accepted/drained, 40 batches, 2001-ше відхилено, FIFO та підсумковий облік правильні. Estimated 1.522 MiB, traced current 1.344 MiB, peak 1.346 MiB; admission 1.532 s / 1305.77/s; drain 1.097 s / 1822.79/s. Перевірено конфігурацію, незмінність, retry, неправильний/повторний ack, таймер, overflow, byte limit, close, cancellation. Без DB/cloud/legacy changes. tracemalloc не вимірює повний RSS; швидкість із трасуванням, не повна система. 1000 активних при 10 с — 100/s, RAM вистачає приблизно на 20 с без drain; 5000 — 4 с. Не доказ підтримки 5000 клієнтів.

12. Комерційна модель
План, не затверджена ціна: пробний період 7 діб; базовий тариф можливо платний, місяць статистики всіх джерел і ручне керування; автоматичний розклад та розширена історія як опції. Графіки відключень у першій комерційній версії. Перевірити ліцензії API/бібліотек, дозволи комерційного використання, обмеження хмар, privacy, резервування. Не обходити блокування неавторизованим способом; локальний адаптер як дозволена альтернатива. Оцінка серверних витрат після реальних тестів.

13. Контрольні точки
29.11: GAS автоматизація, правильне SBU2/SUB3, email підтверджено. 30.11: PWA, комерційна модель. 02.12: чотири екрани, агрегація, модульна архітектура. 03.12: multi-vendor, навантаження, outage schedules. 04.12: energy history/aggregates/worker/reader, тимчасові графіки, локальний сканер. 05.12 11:22: ANENJI-AUTO-34, 165/165; 11:26 live restore 23/23. 05.12 12:12 collector service45/45; синтетичні timing/load; DB одиночний запис bottleneck. 05.12 13:47–13:58 batch 25/50/100 PASS; погоджено 50/1s/1 writer. Історичні контрольні точки 01–33 існують у переписках, точний зміст не звірено. Цей паспорт не замінює Git history. 05.12: паспорт v1.0 збережено в GitHub за підтвердженням користувача; 14:21 WAL v1.0.0 помилка типу, 14:24 діагностика bytes, 14:28 v1.0.1 PASS 1000, 14:35 PASS 1500, 14:38 PASS 2000, 14:42 FAIL 3000, 14:46 PASS 2500, 14:49 FAIL 5000; погоджено завершити короткі тести.

14. Наступні кроки
Звірити актуальне дерево GitHub та точні версії, особливо collector service/scheduler і storage DDL. Не вигадувати відсутні файли.
Поточний крок: зберегти паспорт v1.3. Тривалий WAL, ідемпотентність, RAM та автономні тести SQLite завершені. Наступний блок — погодити контроль послідовності PostgreSQL та fencing, потім реалізація і тести. Постійний диск не підтверджений. Оптимізацію продуктивності відкладено до запуску робочої версії; виправлення загроз цілісності не відкладати.
Після SQLite — механізм очищення квитанцій, retry/backpressure, комплексні тести аварій (commit ambiguity, restart, старий snapshot, повний диск, недоступна БД), повна історія, ownership/disabled, gap/heartbeat, 100% change, bursts, різні активності, одночасні статистичні запити, CPU/RAM/DB I/O. Конкретні сценарії погодити до коду.
Інтегрувати після успішних тестів; не ламати legacy, не втрачати історію. Постійний Vault, сесії, backup/restore, міграція multi-device, остаточний UI, тарифи, розклад, адаптери, бета.
05.12 15:23 — WAL 600 с PASS; 15:25 — залишків тестових таблиць 0; 15:42 — idempotency 23/23; 15:50 — idempotency WAL PASS; погоджено RAM+SQLite та політику очищення; 16:01 — RAM 67/67.

Порядок оновлення паспорта
Одна актуальна редакція, дата, змінені файли/версії, команди і фактичні результати, рішення користувача, невідомі та наступний крок. Зберігати актуальну копію в GitHub: docs/PROJECT_PASSPORT.md (v1.0 і v1.1 збережено за підтвердженням користувача; v1.2 надано користувачем як актуальну основу; v1.3 підготовлено, коміт ще не підтверджено). Не включати секрети. Джерела цієї редакції: наданий текст v1.1, історія розробки та повідомлені результати тестів, скриншоти RAM 05.12; повний репозиторій не був доступний для незалежної звірки. Паспорт є структурованим знімком, не копією всіх вихідних кодів і не гарантією автоматичного збереження пам'яті.

15. SQLite та оновлення пріоритетів — 05.12.2026
15.1. Реєстр нових файлів
Файл	Версія	Стан
app/collector/spool.py	1.0.0	Реалізовано, автономно протестовано, не інтегровано
app/tests/collector_spool_test.py	1.0.0	86/86 PASS
app/tests/collector_spool_load_test.py	1.0.0	6 запусків: 2 PASS, 4 FAIL
SQLite WAL + synchronous FULL, бюджет 1 ГіБ із резервом, UUID записувача, монотонна sequence, UUID пакета і SHA-256 сумісний з PostgreSQL. FIFO, локальна та віддалена межі підтвердження, повтор enqueue до звільнення RAM, контроль пропусків послідовності та пошкодження payload. Фактичний контракт і DDL звірити з вихідним кодом перед інтеграцією. PostgreSQL fencing ще не реалізовано.

15.2. Функціональний тест, 16:21
python -m app.tests.collector_spool_test — 86/86 PASS. Конфігурація, SHA-256, FIFO, повтори і конфлікти UUID, неправильні підтвердження, повторне відкриття, аварійний вихід дочірнього процесу після commit (15 вимірювань), пошкодження payload, відсутня sequence, переповнення з бюджетом 1 МіБ, повторне використання сторінок, RAM → SQLite, очищення тимчасових файлів. Без PostgreSQL, хмари та змін legacy. Разом з RAM 67/67 та idempotency 23/23 — 176/176 функціональних перевірок. Не перевірено фізичне знеструмлення, втрату контейнера або диска, аварію всередині транзакції.

15.3. Навантажувальні тести, 16:28–16:54
Команда: python -m app.tests.collector_spool_load_test --devices N --duration 90 --batch 50 --flush 1 --disk-mib 128 --mode MODE (N=1000,2500,5000; MODE=accumulate або stream). Усі пристрої умовно активні, інтервал 10 с. Критерії: 100% запланованих вимірювань, deadline ≥98%, peak RAM ≤100, повний збіг історії, повтор кожного десятого пакета, відновлення, порожня черга і нуль непідтверджених квитанцій.

Режим	Пристрої	Збережено і вивантажено	Deadline/с	Peak RAM	Peak disk МіБ	Backpressure	Результат
accumulate	1000	9000	99.444	60	6.034	0	PASS
accumulate	2500	22500	249.444	197	13.432	0	FAIL
accumulate	5000	45000	482.222	1735	25.776	0	FAIL
stream	1000	9000	99.444	69	1.104	0	PASS
stream	2500	22500	249.444	146	1.155	0	FAIL
stream	5000	45000	447.778	2000	12.834	372	FAIL
Разом 153000 вимірювань, 3060 пакетів, 306 повторів; нуль втрат згенерованих вимірювань і помилок цілісності, повний збіг SHA-256 історії. FAIL 2500 — поріг RAM; FAIL 5000 — поріг RAM і deadline. У stream 5000 total 450.471/s, RAM 100%, SQLite peak 21350, RAM→SQLite P95 4892.132 ms/P99 5307.436 ms, max ~5.409 s. Генератор міг чекати і надолужувати, реальна хмара цього не гарантує.

Пристрої	Accumulate write P95 мс	Accumulate RAM→SQLite P95 мс	Stream write P95 мс	Stream RAM→SQLite P95 мс
1000	9.806	478.945	95.135	468.147
2500	88.841	245.242	86.078	203.552
5000	193.516	2804.590	—	4892.132
Accumulate: відновлення і drain 508.975/499.051/490.179 вимір./с; розмір 663.81/620.69/591.97 байта на вимірювання. Це короткі синтетичні тести, піки диска/SQLite виміряно періодично, PostgreSQL ack імітовано. Причина межі продуктивності не встановлена. Не вважати 1000 чи 2500 підтвердженою комерційною місткістю повної системи.

15.4. Погоджені пріоритети
Спочатку робочий функціональний додаток; оптимізація SQLite/PostgreSQL, повторне кодування/hash, групові транзакції та підтвердження, тривалі тести масштабування — після запуску. Не послаблювати критерії заднім числом. RAM 2000/16 МіБ, SQLite 1 ГіБ, batch 50/1 с, WAL+FULL залишити. Платні ресурси поки не підключати. Виправлення загроз цілісності та працездатності і необхідні інтеграційні/аварійні перевірки не відкладати.

Наступні блоки: PostgreSQL sequence/fencing → безпечне очищення квитанцій → RAM/SQLite/PostgreSQL → комплексні аварійні тести → універсальний збирач → статистика → авторизація і підключення пристроїв → UI → ручне керування і розклади → графіки відключень → робочий реліз. Детальний порядок погоджувати перед кодом. Legacy не змінювати без погодження.

Масштабування за фактичним навантаженням. Орієнтовні майбутні конфігурації сервера 0.5 vCPU/1 ГБ, 1 vCPU/2 ГБ, 2 vCPU/4 ГБ — не затверджені тарифи або гарантії швидкості. Більший диск збільшує резерв часу, не обов'язково швидкість; потрібні I/O, CPU, вимірювання повної системи. Постійний диск потрібен для гарантій відновлення після redeploy; наразі не підключений. При 20% активних і 10/30 с навантаження 1000/2500/5000 пристроїв ≈46.7/116.7/233.3 вимір./с. Резерв часу оцінювати за 664 байтами на вимірювання з додатковим дисковим запасом.

Джерело доповнення: повідомлені результати тестів та погоджені рішення в переписці 05.12.2026; незалежна звірка GitHub і повторний запуск не виконані.





Відповідь готова4,5 тис. мс
