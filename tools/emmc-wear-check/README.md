# emmc-wear-check

## English

A small, read-only monitor for eMMC flash health and flash write rate on Linux
single-board devices. It only reads kernel `sysfs`/`proc` files. The only disk
write it ever makes is one compact line per run of `--log`.

Based on the eMMC health readout idea in
[arsenius88/openstick-portal](https://github.com/arsenius88/openstick-portal)
(MIT License). Comments in the script are written in Ukrainian and English.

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
  `/proc/uptime` this gives MiB written since boot and the average MiB/day.
- The change since the previous entry in `/var/log/emmc-wear.log` gives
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
  log entry do not raise false alerts, while the daily timer run always
  evaluates it.
- **Cumulative writes across reboots:** each `--log` line stores
  `lifetime_written_mb`, the total MiB written since tracking began. Without a
  reboot it grows by the writes since the previous entry. After a reboot the
  previous boot is kept and the new boot's writes are added. When upgrading
  from older log lines without `lifetime_written_mb`, the total starts from the
  current `written_mb`. The summary shows
  `Lifetime: <X> MiB (tracked since <first_log_date>)`, and `--json` includes
  `lifetime_written_mib`. Only `--log` runs (the daily timer) save the new
  total, so writes between the last run before a reboot and the reboot itself
  are not counted.
- `/proc/<pid>/io` (root only) lists the top 5 processes by bytes written.

### Usage

```sh
sudo emmc-wear-check                     # human-readable summary, writes nothing
sudo emmc-wear-check --json              # compact JSON on stdout, writes nothing
sudo emmc-wear-check --log               # summary + append one line to /var/log/emmc-wear.log
sudo emmc-wear-check --max-daily-mb 500  # change the write-rate alert threshold
sudo emmc-wear-check --min-delta-hours 6 # change the minimum delta alert window
```

The threshold defaults to 1000 MiB/day. It can also be set with the
`EMMC_MAX_DAILY_MB` environment variable (`--max-daily-mb` wins).
`EMMC_DEV` and `EMMC_WEAR_LOG` override the device and log paths.
`--min-delta-hours` defaults to 1.0 and can also be set with
`EMMC_MIN_DELTA_HOURS` (`--min-delta-hours` wins).

### Install

```sh
sudo install -m 755 -o root -g root emmc-wear-check.py /usr/local/bin/emmc-wear-check
sudo install -m 644 emmc-wear-check.service emmc-wear-check.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now emmc-wear-check.timer
```

The timer runs the check once a day at 06:15 (plus up to 5 minutes of random
delay) and catches up after downtime (`Persistent=true`). Check it with:

```sh
systemctl list-timers emmc-wear-check.timer
sudo cat /var/log/emmc-wear.log
```

The `--json` output is meant for external monitoring or check-in scripts that
collect the metrics and store them off the device.

### Files

- `emmc-wear-check.py` - the script (Python 3, standard library only)
- `emmc-wear-check.service` - oneshot service that runs `--log`
- `emmc-wear-check.timer` - daily timer

## Українська

Невеликий монітор стану eMMC та швидкості запису у флеш-пам'ять для
Linux-пристроїв, який лише читає дані. Він читає тільки файли `sysfs`/`proc`
ядра. Єдиний запис на диск - один компактний рядок за кожен запуск `--log`.

Засновано на ідеї зчитування стану eMMC з
[arsenius88/openstick-portal](https://github.com/arsenius88/openstick-portal)
(ліцензія MIT). Коментарі у скрипті написані українською та англійською.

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
  та середнє МіБ/день.
- Зміна від попереднього запису в `/var/log/emmc-wear.log` дає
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
  сповіщень, а щоденний запуск таймера завжди його перевіряє.
- **Сумарні записи з урахуванням перезавантажень:** кожен рядок `--log` зберігає
  `lifetime_written_mb` - загальну кількість МіБ, записаних від початку
  відстеження. Без перезавантаження вона зростає на записи від попереднього
  запису. Після перезавантаження попереднє завантаження зберігається і
  додаються записи нового завантаження. Під час оновлення зі старих рядків
  журналу без `lifetime_written_mb` сума починається з поточного `written_mb`.
  Звіт показує `Lifetime: <X> MiB (tracked since <first_log_date>)`, а `--json`
  містить `lifetime_written_mib`. Нову суму зберігають лише запуски `--log`
  (щоденний таймер), тому записи між останнім запуском перед
  перезавантаженням і самим перезавантаженням не враховуються.
- `/proc/<pid>/io` (лише root) показує 5 процесів, що записали найбільше байтів.

### Використання

```sh
sudo emmc-wear-check                     # зрозумілий звіт, нічого не записує
sudo emmc-wear-check --json              # компактний JSON у stdout, нічого не записує
sudo emmc-wear-check --log               # звіт + один рядок у /var/log/emmc-wear.log
sudo emmc-wear-check --max-daily-mb 500  # змінити поріг сповіщення про швидкість запису
sudo emmc-wear-check --min-delta-hours 6 # змінити мінімальне вікно сповіщення за різницею
```

Типовий поріг - 1000 МіБ/день. Його також можна задати змінною середовища
`EMMC_MAX_DAILY_MB` (`--max-daily-mb` має перевагу).
`EMMC_DEV` та `EMMC_WEAR_LOG` змінюють шляхи до пристрою та журналу.
`--min-delta-hours` типово дорівнює 1.0; його також можна задати через
`EMMC_MIN_DELTA_HOURS` (`--min-delta-hours` має перевагу).

### Встановлення

```sh
sudo install -m 755 -o root -g root emmc-wear-check.py /usr/local/bin/emmc-wear-check
sudo install -m 644 emmc-wear-check.service emmc-wear-check.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now emmc-wear-check.timer
```

Таймер запускає перевірку раз на добу о 06:15 (плюс до 5 хвилин випадкової
затримки) і надолужує пропущені запуски після простою (`Persistent=true`).
Перевірити можна так:

```sh
systemctl list-timers emmc-wear-check.timer
sudo cat /var/log/emmc-wear.log
```

Вивід `--json` призначений для зовнішніх скриптів моніторингу чи check-in,
які збирають показники та зберігають їх поза пристроєм.

### Файли

- `emmc-wear-check.py` - скрипт (Python 3, лише стандартна бібліотека)
- `emmc-wear-check.service` - oneshot-сервіс, що запускає `--log`
- `emmc-wear-check.timer` - щоденний таймер
