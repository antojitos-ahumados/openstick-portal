# emmc-wear-check

## English

A small, read-only monitor for eMMC flash health and flash write rate on Linux
single-board devices. It reads kernel `sysfs`/`proc` files. Depending on
SAVE_INTERVAL_HOURS, it writes nothing to disk, or saves one small state file at an
interval you choose.

Version 2026-12-30.1. Written by Grok Bot, an AI assistant.

Based on the eMMC health readout idea in
[arsenius88/openstick-portal](https://github.com/arsenius88/openstick-portal)
(MIT License). Comments in the script are written in Ukrainian and English.

### Save interval

The kernel's write counter restarts at zero on every boot. SAVE_INTERVAL_HOURS in
/etc/default/emmc-wear-check decides what happens to the lifetime total.

- **SAVE_INTERVAL_HOURS=0**: no lifetime total is kept on the device and nothing is
  written to persistent storage, including at shutdown. --log keeps its samples
  (the last 30) in /run/emmc-wear-check/, which is in RAM, so the delta and its
  alerts still work within one boot. Use this when another server collects --json
  output and keeps the total for you.
- **SAVE_INTERVAL_HOURS=N (N > 0)**: the lifetime total survives reboots in one
  small file, /var/lib/emmc-wear-check/state.json. It is saved every N hours and
  once at every clean shutdown or reboot. Use this on a standalone device.
- **No config file**: the script behaves as earlier versions did, appending
  one line per --log run to /var/log/emmc-wear.log.

An old config file that still contains MODE keeps its previous behavior and
prints a warning: MODE=off is read as SAVE_INTERVAL_HOURS=0, and MODE=local uses
the interval in that file (24 hours if none is given). Remove MODE to stop the
warning.

### eMMC 4.x vs eMMC 5.0+

- **eMMC 5.0 and newer** (EXT_CSD revision 7 or higher) expose hardware wear
  counters: `life_time` (Type A / Type B, in 10% steps) and `pre_eol_info`
  (Normal / Warning / Urgent). The script decodes them and prints `ALERT:` if
  `pre_eol_info >= 0x02`, if either `life_time` byte is `>= 0x08` (70-80% or
  more), or if either byte increased since the previous log entry.
- **eMMC 4.x** (EXT_CSD revision below 7, for example eMMC 4.5) does not have
  these counters; `life_time` and `pre_eol_info` read `0x00` ("not defined")
  or are absent. On these chips the script reports the spec version and says
  the wear counters are not supported, and relies on write-rate monitoring.
- The EXT_CSD revision is read from
  `/sys/kernel/debug/mmc*/mmc*:*/ext_csd` (root only). If it cannot be read,
  the spec is reported as unknown.

### Write-rate monitoring (all chips)

- `/sys/block/mmcblk0/stat` field 7 gives sectors written since boot; with
  `/proc/uptime` this gives MiB written since boot and the average per day
  and per hour.
- The change since the previous sample gives
  `delta_mb_per_day`. If the device rebooted since that entry, or there is no
  earlier entry, the delta is `na`. Both the first log format and the current
  one can be read.
- `ALERT:` is printed if `delta_mb_per_day` is above the threshold, or, when
  there is no usable previous sample, if the average since boot is above the
  threshold and uptime is at least 0.25 day. A delta measured over a very short
  interval (minutes) is noisy because it is scaled up to a full day.
  The delta is always computed and shown, but the delta `ALERT:` only fires
  when at least `--min-delta-hours` (default 1.0, or `EMMC_MIN_DELTA_HOURS`)
  have passed since the previous entry. For a shorter window the summary and
  JSON say that the delta alert was skipped, so manual runs minutes after a
  log entry do not raise false alerts. For short save intervals, set
  `MIN_DELTA_HOURS` a little below `SAVE_INTERVAL_HOURS` (for example 0.9
  for hourly saves) so that timer runs evaluate it.
- **Cumulative writes across reboots (`SAVE_INTERVAL_HOURS > 0`):** the state file holds
  the total, the last counter value and the kernel's `boot_id`. Within the
  same boot only new writes are added, so repeated saves never double count.
  With a new `boot_id`, or if the counter went backwards, the whole new
  counter is added. The file is replaced atomically (temporary file,
  `fsync`, rename), and a damaged file is reported instead of overwritten.
  Only `--log`, `--save` and `--apply` save; other runs show the live total.
  On the first save, an existing total in `/var/log/emmc-wear.log` is carried
  over. Writes after the last save before a power cut are not counted.
  Without a config file the total stays in the log's `lifetime_written_mb`
  field, as before.
- **Life estimate (optional):** with `RATED_TBW` set, `SAVE_INTERVAL_HOURS > 0` shows the
  share used and the estimated time left, and `SAVE_INTERVAL_HOURS=0` shows how long a new
  device would last at the current rate. This is a rough guide only.
- `/proc/<pid>/io` (root only) lists the top 5 processes by bytes written.

### Usage

```sh
sudo emmc-wear-check                     # human-readable summary, writes nothing
sudo emmc-wear-check --json              # compact JSON on stdout, writes nothing
sudo emmc-wear-check --log               # summary + record a sample (depends on SAVE_INTERVAL_HOURS)
sudo emmc-wear-check --save              # quietly save the lifetime total (no-op if 0)
sudo emmc-wear-check --apply             # apply config changes to systemd
emmc-wear-check --version                # print the version
sudo emmc-wear-check --max-daily-mb 500  # change the write-rate alert threshold
sudo emmc-wear-check --min-delta-hours 6 # change the minimum delta alert window
```

The threshold defaults to 1000 MiB/day. It can also be set with the
`EMMC_MAX_DAILY_MB` environment variable (`--max-daily-mb` wins).
`EMMC_DEV` and `EMMC_WEAR_LOG` override the device and log paths.
`--min-delta-hours` defaults to 1.0 and can also be set with
`EMMC_MIN_DELTA_HOURS` (`--min-delta-hours` wins).

Command-line options win over environment variables, which win over the
config file. With several devices, `--json` keeps the first device at the top
level and lists the others under `additional_devices`.

### Configuration

After editing `/etc/default/emmc-wear-check`, run `sudo emmc-wear-check --apply`.

| Setting | Default | Meaning |
| --- | --- | --- |
| `SAVE_INTERVAL_HOURS` | `0` (`24` in the example) | `0` = no persistent writes. Otherwise hours between saves, e.g. 1, 3, 6, 8, 12, 24. Minimum positive value 10 minutes. |
| `DEVICES` | `auto` | `auto` = first `mmcblkN`. Or a list such as `"mmcblk0 mmcblk1"`. |
| `RATED_TBW` | empty | Rated endurance in terabytes written (10^12 bytes) |
| `MAX_DAILY_MB` | `1000` | Write-rate alert threshold, MiB/day |
| `MIN_DELTA_HOURS` | `1.0` | Minimum window for the delta alert |
| `KEEP_LOG` | `no` | `yes` also appends a history line to `/var/log/emmc-wear.log` when `SAVE_INTERVAL_HOURS` > 0 |
| `STATE_FILE` | `/var/lib/emmc-wear-check/state.json` | Location of the state file |

### What saving costs

Each saved lifetime update replaces a file of a few hundred bytes. Counting one
4 KB filesystem block per save:

| `SAVE_INTERVAL_HOURS` | Saves/day | Per day | Per year |
| --- | --- | --- | --- |
| 1 | 24 | ~96 KB | ~35 MB |
| 3 | 8 | ~32 KB | ~12 MB |
| 0 | 0 | 0 | 0 |
| 6 | 4 | ~16 KB | ~6 MB |
| 8 | 3 | ~12 KB | ~4.4 MB |
| 12 | 2 | ~8 KB | ~3 MB |
| 24 | 1 | ~4 KB | ~1.5 MB |

Each clean shutdown adds one save. Filesystem journaling (ext4) can make the
real cost several times higher, and a persistent systemd journal adds a little
for each timer run. Even so, hourly saves stay around 1 MB per day or less.
A longer interval costs less but loses more history in a power cut.

### Install

```sh
sudo install -m 755 -o root -g root emmc-wear-check.py /usr/local/bin/emmc-wear-check
sudo install -m 644 emmc-wear-check.service emmc-wear-check.timer /etc/systemd/system/
sudo install -m 644 emmc-wear-check.conf.example /etc/default/emmc-wear-check
sudoedit /etc/default/emmc-wear-check
sudo systemctl daemon-reload
sudo systemctl enable --now emmc-wear-check.timer
sudo emmc-wear-check --apply
```

- With `SAVE_INTERVAL_HOURS` > 0, `--apply` adds a drop-in that runs the timer every
  `SAVE_INTERVAL_HOURS` and installs `emmc-wear-check-shutdown.service`,
  which saves at shutdown.
- With `SAVE_INTERVAL_HOURS=0`, the daily 06:15 schedule stays, with `Persistent=false` so
  systemd writes no timestamp file. Routine output of timer runs is kept out
  of the systemd journal; read the samples in
  `/run/emmc-wear-check/emmc-wear.log`. You can also leave the timer disabled.
- Switching from saving to `0` saves one last time and keeps the state file.
  The shutdown service is removed, and `--save` does nothing while the value
  is `0`.
- To upgrade an existing device, install the new script, set
  `SAVE_INTERVAL_HOURS`, remove any old `MODE` line, and run
  `sudo emmc-wear-check --apply`. The existing state file and its total are kept.

Check it with:

```sh
systemctl list-timers emmc-wear-check.timer
sudo emmc-wear-check
```

The `--json` output is meant for external monitoring or check-in scripts that
collect the metrics and store them off the device.

### Files

- `emmc-wear-check.py` - the script (Python 3, standard library only)
- `emmc-wear-check.conf.example` - example config
- `emmc-wear-check.service` - oneshot service that runs `--log`
- `emmc-wear-check.timer` - daily timer, adjusted by `--apply`
- `test_emmc_wear_check.py` - tests (`python3 -B test_emmc_wear_check.py`)

### Changelog

- 2026-12-30.1: removed MODE; only SAVE_INTERVAL_HOURS is used, with 0 meaning off.
  Old MODE configs are mapped with a warning. Based on 2026-12-29.1, which
  passed a one-day test and a reboot carry-over test.
- 2026-12-29.1: `MODE=off` and `MODE=local`, configurable save interval,
  save at shutdown, `boot_id` tracking, several devices, life estimate.

## Українська

Невеликий монітор стану eMMC та швидкості запису у флеш-пам'ять для
Linux-пристроїв. Він читає файли `sysfs`/`proc` ядра. Залежно від значення
`SAVE_INTERVAL_HOURS` він або нічого не записує на диск, або зберігає один невеликий файл
стану з вибраним вами інтервалом.

Версія 2026-12-30.1. Написано Grok Bot, ШІ-асистентом.

Засновано на ідеї зчитування стану eMMC з
[arsenius88/openstick-portal](https://github.com/arsenius88/openstick-portal)
(ліцензія MIT). Коментарі у скрипті написані українською та англійською.

### Інтервал збереження

Лічильник записів ядра починається з нуля під час кожного завантаження.
SAVE_INTERVAL_HOURS у /etc/default/emmc-wear-check визначає, що відбувається із
сумарним обсягом.

- **SAVE_INTERVAL_HOURS=0**: сумарний обсяг на пристрої не ведеться, і в постійну
  пам'ять нічого не записується, зокрема під час вимкнення. --log тримає
  вимірювання (останні 30) у /run/emmc-wear-check/, тобто в RAM, тому різниця та
  її сповіщення працюють у межах одного завантаження. Обирайте це значення, коли
  інший сервер збирає вивід --json і веде суму за вас.
- **SAVE_INTERVAL_HOURS=N (N > 0)**: сумарний обсяг переживає перезавантаження
  в одному невеликому файлі /var/lib/emmc-wear-check/state.json. Він зберігається
  кожні N годин і один раз під час кожного коректного вимкнення або
  перезавантаження. Обирайте це значення для автономного пристрою.
- **Без файлу конфігурації**: скрипт працює як попередні версії й під час кожного
  запуску --log додає один рядок до /var/log/emmc-wear.log.

Старий файл конфігурації, у якому ще є MODE, зберігає попередню поведінку й
виводить попередження: MODE=off читається як SAVE_INTERVAL_HOURS=0, а MODE=local
використовує інтервал із цього файлу (24 години, якщо його не вказано). Щоб
прибрати попередження, видаліть MODE.

### eMMC 4.x та eMMC 5.0+

- **eMMC 5.0 і новіші** (ревізія EXT_CSD 7 або вище) мають апаратні лічильники
  зносу: `life_time` (Type A / Type B, кроками по 10%) та `pre_eol_info`
  (Normal / Warning / Urgent). Скрипт розшифровує їх і виводить `ALERT:`, якщо
  `pre_eol_info >= 0x02`, якщо будь-який байт `life_time` `>= 0x08`
  (70-80% і більше) або якщо будь-який байт зріс від попереднього запису журналу.
- **eMMC 4.x** (ревізія EXT_CSD нижче 7, наприклад eMMC 4.5) не має цих
  лічильників; `life_time` та `pre_eol_info` дорівнюють `0x00`
  ("не визначено") або відсутні. Для таких чипів скрипт показує версію
  специфікації, повідомляє, що лічильники зносу не підтримуються, і спирається
  на моніторинг швидкості запису.
- Ревізія EXT_CSD читається з
  `/sys/kernel/debug/mmc*/mmc*:*/ext_csd` (лише root). Якщо прочитати її не
  вдалося, специфікація показується як невідома.

### Моніторинг швидкості запису (усі чипи)

- Поле 7 у `/sys/block/mmcblk0/stat` дає кількість секторів, записаних від
  завантаження; разом із `/proc/uptime` це дає МіБ, записані від завантаження,
  та середнє за день і за годину.
- Зміна від попереднього вимірювання дає
  `delta_mb_per_day`. Якщо після того запису було перезавантаження або
  попереднього запису немає, різниця дорівнює `na`. Читаються і перший формат
  журналу, і поточний.
- `ALERT:` виводиться, якщо `delta_mb_per_day` перевищує поріг, або, коли
  придатного попереднього вимірювання немає, якщо середнє від завантаження
  перевищує поріг і uptime не менше 0.25 дня. Різниця, виміряна за дуже короткий
  інтервал (хвилини), є шумною, бо масштабується до цілої доби.
  Різниця завжди обчислюється і показується, але `ALERT:` за різницею
  спрацьовує лише тоді, коли від попереднього запису минуло щонайменше
  `--min-delta-hours` (типово 1.0, або `EMMC_MIN_DELTA_HOURS`). Для коротшого
  вікна звіт і JSON повідомляють, що сповіщення за різницею пропущено, тому
  ручні запуски через кілька хвилин після запису журналу не дають хибних
  сповіщень. Для коротких інтервалів задайте
  `MIN_DELTA_HOURS` трохи меншим за `SAVE_INTERVAL_HOURS` (наприклад 0.9 для
  щогодинних збережень), щоб запуски за таймером його перевіряли.
- **Сумарні записи з урахуванням перезавантажень (`SAVE_INTERVAL_HOURS > 0`):** файл стану
  містить суму, останнє значення лічильника та `boot_id` ядра. У межах одного
  завантаження додаються лише нові записи, тому повторні збереження не
  рахують їх двічі. З новим `boot_id` або якщо лічильник зменшився,
  додається весь новий лічильник. Файл замінюється атомарно (тимчасовий файл,
  `fsync`, перейменування), а про пошкоджений файл повідомляється замість
  перезапису. Зберігають лише `--log`, `--save` та `--apply`; інші запуски
  показують поточну суму. Під час першого збереження наявна сума з
  `/var/log/emmc-wear.log` переноситься. Записи після останнього збереження
  перед зникненням живлення не враховуються. Без файлу конфігурації сума, як
  і раніше, зберігається в полі журналу `lifetime_written_mb`.
- **Оцінка строку служби (необов'язково):** якщо задано `RATED_TBW`,
  `SAVE_INTERVAL_HOURS > 0` показує використану частку й орієнтовний залишок часу, а
  `SAVE_INTERVAL_HOURS=0` - скільки прослужив би новий пристрій за поточної швидкості.
  Це лише приблизна оцінка.
- `/proc/<pid>/io` (лише root) показує 5 процесів, що записали найбільше байтів.

### Використання

```sh
sudo emmc-wear-check                     # зрозумілий звіт, нічого не записує
sudo emmc-wear-check --json              # компактний JSON у stdout, нічого не записує
sudo emmc-wear-check --log               # звіт + зберегти вимірювання (залежить від SAVE_INTERVAL_HOURS)
sudo emmc-wear-check --save              # тихо зберегти сумарний обсяг (нічого не робить, якщо 0)
sudo emmc-wear-check --apply             # застосувати зміни конфігурації до systemd
emmc-wear-check --version                # показати версію
sudo emmc-wear-check --max-daily-mb 500  # змінити поріг сповіщення про швидкість запису
sudo emmc-wear-check --min-delta-hours 6 # змінити мінімальне вікно сповіщення за різницею
```

Типовий поріг - 1000 МіБ/день. Його також можна задати змінною середовища
`EMMC_MAX_DAILY_MB` (`--max-daily-mb` має перевагу).
`EMMC_DEV` та `EMMC_WEAR_LOG` змінюють шляхи до пристрою та журналу.
`--min-delta-hours` типово дорівнює 1.0; його також можна задати через
`EMMC_MIN_DELTA_HOURS` (`--min-delta-hours` має перевагу).

Параметри командного рядка мають перевагу над змінними середовища, а ті - над
файлом конфігурації. Якщо пристроїв кілька, `--json` залишає перший на
верхньому рівні, а решту перелічує в `additional_devices`.

### Конфігурація

Після редагування `/etc/default/emmc-wear-check` виконайте
`sudo emmc-wear-check --apply`.

| Параметр | Типово | Значення |
| --- | --- | --- |
| `SAVE_INTERVAL_HOURS` | `0` (у прикладі `24`) | `0` = жодних постійних записів. Інакше години між збереженнями, напр. 1, 3, 6, 8, 12, 24. Мінімальне додатне значення 10 хвилин. |
| `DEVICES` | `auto` | `auto` = перший `mmcblkN`. Або список, напр. `"mmcblk0 mmcblk1"`. |
| `RATED_TBW` | порожньо | Заявлений ресурс у записаних терабайтах (10^12 байтів) |
| `MAX_DAILY_MB` | `1000` | Поріг сповіщення про швидкість запису, МіБ/день |
| `MIN_DELTA_HOURS` | `1.0` | Мінімальне вікно для сповіщення за різницею |
| `KEEP_LOG` | `no` | `yes` за `SAVE_INTERVAL_HOURS` > 0 також додає рядок історії до `/var/log/emmc-wear.log` |
| `STATE_FILE` | `/var/lib/emmc-wear-check/state.json` | Розташування файлу стану |

### Ціна збережень

Кожне збереження сумарного обсягу замінює файл розміром у кілька сотень
байтів. Якщо рахувати один блок файлової системи 4 КБ на збереження:

| `SAVE_INTERVAL_HOURS` | Збережень/день | За день | За рік |
| --- | --- | --- | --- |
| 1 | 24 | ~96 КБ | ~35 МБ |
| 3 | 8 | ~32 КБ | ~12 МБ |
| 0 | 0 | 0 | 0 |
| 6 | 4 | ~16 КБ | ~6 МБ |
| 8 | 3 | ~12 КБ | ~4,4 МБ |
| 12 | 2 | ~8 КБ | ~3 МБ |
| 24 | 1 | ~4 КБ | ~1.5 МБ |

Кожне коректне вимкнення додає одне збереження. Журналювання файлової системи
(ext4) може збільшити реальну ціну в кілька разів, а постійний журнал systemd
трохи додає на кожен запуск таймера. Навіть так щогодинні збереження
залишаються в межах приблизно 1 МБ на день. Довший інтервал коштує менше, але
в разі зникнення живлення втрачається більше історії.

### Встановлення

```sh
sudo install -m 755 -o root -g root emmc-wear-check.py /usr/local/bin/emmc-wear-check
sudo install -m 644 emmc-wear-check.service emmc-wear-check.timer /etc/systemd/system/
sudo install -m 644 emmc-wear-check.conf.example /etc/default/emmc-wear-check
sudoedit /etc/default/emmc-wear-check
sudo systemctl daemon-reload
sudo systemctl enable --now emmc-wear-check.timer
sudo emmc-wear-check --apply
```

- За `SAVE_INTERVAL_HOURS` > 0 `--apply` додає drop-in, який запускає таймер кожні
  `SAVE_INTERVAL_HOURS` годин, і встановлює
  `emmc-wear-check-shutdown.service`, що зберігає дані під час вимкнення.
- За `SAVE_INTERVAL_HOURS=0` щоденний розклад о 06:15 залишається, з `Persistent=false`,
  щоб systemd не записував файл часу. Звичайний вивід запусків за таймером не
  потрапляє в журнал systemd; вимірювання можна прочитати в
  `/run/emmc-wear-check/emmc-wear.log`. Таймер також можна залишити вимкненим.
- Перехід від збереження до `0` востаннє зберігає дані й залишає файл стану.
  Служба збереження під час вимкнення видаляється, а `--save` нічого не робить,
  поки значення дорівнює `0`.
- Щоб оновити наявний пристрій, установіть новий скрипт, задайте
  `SAVE_INTERVAL_HOURS`, видаліть старий рядок `MODE` і виконайте
  `sudo emmc-wear-check --apply`. Наявний файл стану та його сума зберігаються.

Перевірити можна так:

```sh
systemctl list-timers emmc-wear-check.timer
sudo emmc-wear-check
```

Вивід `--json` призначений для зовнішніх скриптів моніторингу чи check-in,
які збирають показники та зберігають їх поза пристроєм.

### Файли

- `emmc-wear-check.py` - скрипт (Python 3, лише стандартна бібліотека)
- `emmc-wear-check.conf.example` - приклад конфігурації
- `emmc-wear-check.service` - oneshot-сервіс, що запускає `--log`
- `emmc-wear-check.timer` - щоденний таймер, який коригує `--apply`
- `test_emmc_wear_check.py` - тести (`python3 -B test_emmc_wear_check.py`)

### Історія змін

- 2026-12-30.1: видалено MODE; використовується лише SAVE_INTERVAL_HOURS,
  де 0 означає вимкнено. Старі конфігурації з MODE обробляються з попередженням.
  Основа - 2026-12-29.1, яка пройшла добовий тест і тест збереження суми після
  перезавантаження.
- 2026-12-29.1: `MODE=off` і `MODE=local`, налаштовуваний інтервал
  збереження, збереження під час вимкнення, відстеження `boot_id`, кілька
  пристроїв, оцінка строку служби.
