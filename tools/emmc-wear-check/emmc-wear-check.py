#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""emmc-wear-check - read-only eMMC wear and flash write-rate monitor.

EN: Reports eMMC health and how much data is written to the flash, using only
    kernel sysfs/proc files. Works on eMMC 5.0+ chips (which expose hardware
    wear counters) and on older eMMC 4.x chips (which do not, so the write
    rate is the useful signal there).
UK: Показує стан eMMC та обсяг даних, записаних у флеш-пам'ять, використовуючи
    лише файли sysfs/proc ядра. Працює як на чипах eMMC 5.0+ (які мають
    апаратні лічильники зносу), так і на старіших eMMC 4.x (які їх не мають,
    тому там корисним показником є швидкість запису).

Usage / Використання:
  emmc-wear-check                    human-readable summary / зрозумілий звіт
  emmc-wear-check --json             compact JSON on stdout / компактний JSON
  emmc-wear-check --log              append one line to the log / додати рядок у журнал
  emmc-wear-check --max-daily-mb N   write-rate alert threshold (default 1000)
                                     поріг сповіщення про швидкість запису
  emmc-wear-check --min-delta-hours H  minimum window for the delta alert (default 1.0)
                                     мінімальне вікно для сповіщення за різницею
  emmc-wear-check --help

EN: Run as root to read the EXT_CSD revision (debugfs) and per-process writers
    (/proc/<pid>/io). Nothing is written to disk except the single line added
    by --log.
UK: Запускайте від root, щоб прочитати ревізію EXT_CSD (debugfs) і процеси,
    що найбільше пишуть (/proc/<pid>/io). На диск нічого не записується, крім
    одного рядка, який додає --log.

Based on the eMMC health readout idea in openstick-portal:
https://github.com/arsenius88/openstick-portal (MIT License)
"""
import argparse
import datetime
import glob
import json
import os
import sys

# EN: Device and log paths. Override with environment variables if needed.
# UK: Шляхи до пристрою та журналу. За потреби можна змінити змінними середовища.
DEV = os.environ.get("EMMC_DEV", "/sys/block/mmcblk0")
LOG = os.environ.get("EMMC_WEAR_LOG", "/var/log/emmc-wear.log")
DEBUG_GLOB = "/sys/kernel/debug/mmc*/*/ext_csd"

MIB = 1024 * 1024  # EN: all "MB"/"MiB" values are MiB. UK: усі значення "MB"/"MiB" - це МіБ.

# EN: EXT_CSD byte 192 (EXT_CSD_REV) -> eMMC specification version.
# UK: Байт 192 EXT_CSD (EXT_CSD_REV) -> версія специфікації eMMC.
EXT_CSD_REV_MAP = {
    0: "4.0", 1: "4.1", 2: "4.2", 3: "4.3", 4: "4.41",
    5: "4.5", 6: "4.5", 7: "5.0", 8: "5.1",
}
# EN: Device Life Time Estimation and Pre EOL information were added in eMMC 5.0
#     (EXT_CSD_REV 7). Older chips report 0x00 ("not defined") or nothing.
# UK: Оцінку строку служби (Device Life Time) та Pre EOL додано в eMMC 5.0
#     (EXT_CSD_REV 7). Старіші чипи повертають 0x00 ("не визначено") або нічого.
WEAR_COUNTERS_MIN_REV = 7


def read(path):
    # EN: Read a small sysfs/proc file; return None if missing or unreadable.
    # UK: Прочитати невеликий файл sysfs/proc; повернути None, якщо його немає
    #     або немає доступу.
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def parse_hex(tok):
    try:
        return int(tok, 16)
    except (TypeError, ValueError):
        return None


def parse_float(tok):
    try:
        return float(tok)
    except (TypeError, ValueError):
        return None


def hx(v):
    return None if v is None else "0x%02x" % v


def ascii_clean(s):
    # EN: Replace non-printable characters in the chip name with '?'.
    # UK: Замінити недруковані символи в назві чипа на '?'.
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in s)


def life_text(v):
    # EN: Decode one DEVICE_LIFE_TIME_EST byte (10% buckets).
    # UK: Розшифрувати один байт DEVICE_LIFE_TIME_EST (крок 10%).
    if v is None:
        return "unreadable"
    if v == 0x00:
        return "not defined"
    if 0x01 <= v <= 0x0A:
        return "%d-%d%% of rated life used" % ((v - 1) * 10, v * 10)
    if v == 0x0B:
        return "exceeded maximum (>100% of rated life used)"
    return "reserved value"


def life_short(v):
    if v is None:
        return "na"
    if v == 0x00:
        return "not-defined"
    if 0x01 <= v <= 0x0A:
        return "%d-%d%%" % ((v - 1) * 10, v * 10)
    if v == 0x0B:
        return ">100%"
    return "reserved"


def eol_text(v):
    # EN: Decode PRE_EOL_INFO (share of reserved blocks already consumed).
    # UK: Розшифрувати PRE_EOL_INFO (частку вже використаних резервних блоків).
    return {
        None: "unreadable",
        0x00: "not defined",
        0x01: "Normal",
        0x02: "Warning (~80% of reserved blocks consumed)",
        0x03: "Urgent (~90% of reserved blocks consumed)",
    }.get(v, "reserved value")


def eol_short(v):
    return {None: "na", 0x00: "not-defined", 0x01: "Normal",
            0x02: "Warning", 0x03: "Urgent"}.get(v, "reserved")


def ext_csd_rev():
    # EN: Read EXT_CSD_REV from debugfs (root only). The debugfs file is a hex
    #     dump of the 512 EXT_CSD bytes; byte 192 holds the revision.
    # UK: Прочитати EXT_CSD_REV з debugfs (лише root). Файл debugfs - це
    #     шістнадцятковий дамп 512 байтів EXT_CSD; байт 192 містить ревізію.
    base = os.path.basename(os.path.realpath(DEV))  # e.g. mmcblk0
    ordered = []
    for c in sorted(glob.glob(DEBUG_GLOB)):
        card = os.path.basename(os.path.dirname(c))  # e.g. mmc0:0001
        host = card.split(":")[0]
        # EN: Prefer the debugfs entry that belongs to this block device.
        # UK: Надати перевагу запису debugfs, що належить цьому блоковому пристрою.
        if os.path.exists("/sys/class/mmc_host/%s/%s/block/%s" % (host, card, base)):
            ordered.insert(0, c)
        else:
            ordered.append(c)
    for c in ordered:
        h = read(c)
        if h and len(h) >= 512 * 2:
            v = parse_hex(h[192 * 2:192 * 2 + 2])
            if v is not None:
                return v
    return None


def spec_info(rev, la, lb, pe):
    # EN: Decide the spec version and whether hardware wear counters work.
    # UK: Визначити версію специфікації та чи працюють апаратні лічильники зносу.
    counters_report = any(v not in (None, 0) for v in (la, lb, pe))
    if rev is not None:
        ver = EXT_CSD_REV_MAP.get(rev, "unknown")
        supported = rev >= WEAR_COUNTERS_MIN_REV
        label = "eMMC %s (rev %d)" % (ver, rev)
    elif counters_report:
        # EN: Revision unreadable, but the chip does report wear values.
        # UK: Ревізію прочитати не вдалося, але чип повідомляє значення зносу.
        supported = True
        label = "unknown (EXT_CSD unreadable; wear counters report values, so eMMC 5.0+)"
    else:
        supported = None
        label = "unknown (EXT_CSD unreadable)"
    if supported is True:
        note = "hardware wear counters supported"
    elif supported is False:
        note = "hardware wear counters not supported (added in eMMC 5.0); use write-rate monitoring"
    else:
        note = "hardware wear counter support unknown (run as root to read EXT_CSD)"
    return label, supported, note


def chip_info():
    d = DEV + "/device/"
    size = read(DEV + "/size")
    size_bytes = int(size) * 512 if size and size.isdigit() else None
    return {
        "name": ascii_clean(read(d + "name") or "") or None,
        "manfid": read(d + "manfid"),
        "oemid": read(d + "oemid"),
        "mfg_date": read(d + "date"),
        "fwrev": read(d + "fwrev"),
        "hwrev": read(d + "hwrev"),
        "size_bytes": size_bytes,
        "size_gb": round(size_bytes / 1e9, 1) if size_bytes else None,
    }


def writes_since_boot():
    # EN: /sys/block/<dev>/stat field 7 (index 6) = sectors written, 512 bytes each.
    # UK: Поле 7 (індекс 6) у /sys/block/<dev>/stat = записані сектори по 512 байтів.
    stat = (read(DEV + "/stat") or "").split()
    up = read("/proc/uptime")
    if len(stat) < 7 or not up:
        return None, None, None
    written = int(stat[6]) * 512 / MIB
    days = float(up.split()[0]) / 86400.0
    per_day = written / days if days > 0 else None
    return written, days, per_day


def top_writers(n):
    # EN: Top processes by write_bytes (bytes written to storage since start).
    # UK: Процеси з найбільшим write_bytes (байти, записані у сховище від старту).
    rows = []
    for p in glob.glob("/proc/[0-9]*"):
        try:
            wb = None
            with open(p + "/io") as f:
                for line in f:
                    if line.startswith("write_bytes:"):
                        wb = int(line.split()[1])
                        break
            comm = read(p + "/comm") or "?"
        except (OSError, ValueError):
            continue
        if wb is not None:
            rows.append((wb, int(p.rsplit("/", 1)[1]), comm))
    rows.sort(reverse=True)
    return rows[:n]


def parse_log_line(line):
    # EN: Parse one log entry. Works for the first format
    #     ("... life_time=0x00/0x00 ... uptime_days=4.00 written_mb=1803.2 ...")
    #     and for the current format, because both use key=value fields and an
    #     ISO-8601 timestamp with UTC offset as the first field.
    # UK: Розібрати один запис журналу. Працює і для першого формату, і для
    #     поточного, бо обидва використовують поля key=value та мітку часу
    #     ISO-8601 зі зміщенням UTC у першому полі.
    parts = line.split()
    if len(parts) < 2:
        return None
    try:
        ts = datetime.datetime.fromisoformat(parts[0])
    except ValueError:
        return None
    if ts.tzinfo is None:
        return None
    kv = {}
    for tok in parts[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            kv[k] = v
    rec = {"ts": ts, "uptime_days": parse_float(kv.get("uptime_days")),
           "written_mb": parse_float(kv.get("written_mb")),
           "life_a": None, "life_b": None,
           # EN: lifetime_written_mb exists only in newer log lines; older lines
           #     give None here, which tells compute_lifetime() to upgrade.
           # UK: lifetime_written_mb є лише в новіших рядках журналу; старі рядки
           #     дають тут None, що вказує compute_lifetime() виконати оновлення.
           "lifetime_written_mb": parse_float(kv.get("lifetime_written_mb"))}
    lt = kv.get("life_time", "").split("/")
    if len(lt) == 2:
        rec["life_a"], rec["life_b"] = parse_hex(lt[0]), parse_hex(lt[1])
    if rec["uptime_days"] is None or rec["written_mb"] is None:
        return None
    return rec


def previous_entry():
    # EN: Return the last parseable entry of the log, or None.
    # UK: Повернути останній запис журналу, який вдалося розібрати, або None.
    try:
        with open(LOG) as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return None
    for ln in reversed(lines):
        rec = parse_log_line(ln)
        if rec is not None:
            return rec
    return None


def log_entries():
    # EN: Return all parseable log entries, oldest first.
    # UK: Повернути всі записи журналу, які вдалося розібрати, від найстарішого.
    try:
        with open(LOG) as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return []
    out = []
    for ln in lines:
        rec = parse_log_line(ln)
        if rec is not None:
            out.append(rec)
    return out


# EN: Rounding tolerances for comparing current counters with logged ones.
#     The log stores uptime_days with 2 decimals and written_mb with 1 decimal,
#     so a logged value can be up to half a unit above the real value
#     (0.005 day, 0.05 MiB). A tiny extra margin covers float noise.
# UK: Допуски на округлення для порівняння поточних лічильників із записаними.
#     Журнал зберігає uptime_days з 2 знаками після коми, а written_mb - з 1,
#     тому записане значення може бути до половини одиниці більшим за справжнє
#     (0.005 дня, 0.05 МіБ). Невеликий додатковий запас покриває похибку float.
UPTIME_ROUND_TOL_DAYS = 0.0051
WRITTEN_ROUND_TOL_MB = 0.051


def rebooted_since(prev, days, written):
    # EN: Decide whether the device rebooted after the previous log entry.
    #     Why: both /proc/uptime and the mmcblk0 sectors-written counter restart
    #     from zero at boot. So if either one is now clearly smaller than the
    #     value saved in the previous entry, a reboot happened in between.
    #     Why the tolerance: without it, a logged value that was rounded up
    #     could look larger than the current value and fake a reboot (this
    #     happened in testing right after a --log run). A real reboot drops
    #     uptime by far more than 0.005 day, so genuine reboots are still caught.
    #     Used by both the delta calculation and the lifetime total, so the two
    #     always agree on whether a reboot happened.
    # UK: Визначити, чи було перезавантаження після попереднього запису журналу.
    #     Навіщо: і /proc/uptime, і лічильник записаних секторів mmcblk0
    #     починаються з нуля після завантаження. Тому якщо хоча б один із них
    #     зараз явно менший за значення з попереднього запису, між ними було
    #     перезавантаження.
    #     Навіщо допуск: без нього записане значення, округлене вгору, могло б
    #     здаватися більшим за поточне і хибно вказувати на перезавантаження
    #     (так сталося під час тестування одразу після запуску --log). Справжнє
    #     перезавантаження зменшує uptime значно більше ніж на 0.005 дня, тому
    #     справжні перезавантаження все одно виявляються.
    #     Використовується і для обчислення різниці, і для сумарного лічильника,
    #     щоб обидва завжди однаково визначали факт перезавантаження.
    return (days < prev["uptime_days"] - UPTIME_ROUND_TOL_DAYS
            or written < prev["written_mb"] - WRITTEN_ROUND_TOL_MB)


def compute_lifetime(prev, days, written):
    # EN: Cumulative MiB written across reboots, carried in the log itself.
    #     - No previous entry, or previous entry without lifetime_written_mb
    #       (upgrade from an older log): start from the current written_mb.
    #     - No reboot: add the writes since the previous entry.
    #     - Reboot: bank the previous boot and add the new boot's writes.
    #     Only --log runs store the new total; other runs just display it.
    #     Why keep it in the log: the log is the only state this tool writes,
    #     so no extra state file is needed and the daily line stays small.
    #     Limit: writes between the last --log run and a reboot are lost,
    #     because nothing records them before the counters reset.
    # UK: Сумарні МіБ, записані з урахуванням перезавантажень, зберігаються в
    #     самому журналі.
    #     - Немає попереднього запису або в ньому немає lifetime_written_mb
    #       (оновлення зі старого журналу): почати з поточного written_mb.
    #     - Без перезавантаження: додати записи від попереднього запису.
    #     - Перезавантаження: зберегти попереднє завантаження і додати записи
    #       нового завантаження.
    #     Нову суму зберігає лише запуск --log; інші запуски лише показують її.
    #     Навіщо зберігати в журналі: журнал - єдиний стан, який записує цей
    #     інструмент, тому окремий файл стану не потрібен, а щоденний рядок
    #     лишається малим.
    #     Обмеження: записи між останнім запуском --log і перезавантаженням
    #     втрачаються, бо ніщо не фіксує їх до скидання лічильників.
    if written is None:
        # EN: The block statistics could not be read; nothing to add.
        # UK: Статистику блокового пристрою прочитати не вдалося; додавати нічого.
        return None, "unavailable"
    if prev is None:
        # EN: First run ever: start counting from what this boot has written.
        # UK: Найперший запуск: почати відлік від того, що записано за це завантаження.
        return written, "initialized-no-previous-sample"
    base = prev.get("lifetime_written_mb")
    if base is None:
        # EN: Upgrade path: older log lines have written_mb but no lifetime
        #     total. Start the total at the current boot's written_mb so it is
        #     never lower than what this boot already wrote, and accumulate
        #     from here on.
        # UK: Шлях оновлення: старі рядки журналу мають written_mb, але не мають
        #     сумарного значення. Почати суму з written_mb поточного
        #     завантаження, щоб вона не була меншою за вже записане за це
        #     завантаження, і далі накопичувати.
        return written, "initialized-from-older-log"
    if days is None:
        # EN: Without uptime a reboot cannot be ruled out; keep the saved total.
        # UK: Без uptime не можна виключити перезавантаження; зберегти записану суму.
        return base, "uptime-unavailable"
    if rebooted_since(prev, days, written):
        # EN: Reboot recovery: the since-boot counter restarted at zero, so the
        #     previous boot's writes are already banked in the saved total.
        #     Add everything the new boot has written so far.
        # UK: Відновлення після перезавантаження: лічильник від завантаження
        #     почався з нуля, тому записи попереднього завантаження вже враховані
        #     в збереженій сумі. Додати все, що записало нове завантаження.
        return base + written, "reboot-recovered"
    # EN: Same boot: add only the writes made since the previous entry.
    #     max(0.0, ...) ignores a tiny negative difference caused by rounding.
    # UK: Те саме завантаження: додати лише записи, зроблені після попереднього
    #     запису. max(0.0, ...) ігнорує малу від'ємну різницю через округлення.
    return base + max(0.0, written - prev["written_mb"]), "incremented"


def compute_delta(prev, now, days, written):
    # EN: Writes between the previous log entry and now. Only valid if the
    #     device did not reboot in between (uptime and written counters only
    #     grow) and time moved forward. Otherwise return None (-> "na").
    # UK: Записи між попереднім записом журналу та зараз. Дійсно лише якщо
    #     пристрій не перезавантажувався (лічильники uptime і записів лише
    #     зростають) і час іде вперед. Інакше повернути None (-> "na").
    res = {"prev_ts": None, "elapsed_hours": None, "delta_mb": None,
           "delta_mb_per_day": None, "status": "no-previous-sample"}
    if prev is None or days is None or written is None:
        return res
    res["prev_ts"] = prev["ts"].isoformat(timespec="seconds")
    elapsed_h = (now - prev["ts"]).total_seconds() / 3600.0
    res["elapsed_hours"] = round(elapsed_h, 2)
    if elapsed_h <= 0:
        res["status"] = "clock-not-forward"
        return res
    # EN: After a reboot the delta would mix two boots, so report "na" instead
    #     of a misleading number. rebooted_since() applies the rounding
    #     tolerance explained above it.
    # UK: Після перезавантаження різниця змішала б два завантаження, тому
    #     показати "na" замість оманливого числа. rebooted_since() застосовує
    #     допуск на округлення, описаний над нею.
    if rebooted_since(prev, days, written):
        res["status"] = "rebooted-since-previous-sample"
        return res
    # EN: Within the rounding slack the difference can be slightly negative;
    #     show 0 instead of a bogus negative delta.
    # UK: У межах запасу на округлення різниця може бути трохи від'ємною;
    #     показати 0 замість хибної від'ємної різниці.
    delta = max(0.0, written - prev["written_mb"])
    res["delta_mb"] = round(delta, 1)
    res["delta_mb_per_day"] = round(delta / (elapsed_h / 24.0), 1)
    res["status"] = "ok"
    return res


def collect(threshold, min_delta_hours=1.0):
    now = datetime.datetime.now().astimezone()
    lt_raw = read(DEV + "/device/life_time")
    lt = (lt_raw or "").split()
    la = parse_hex(lt[0]) if len(lt) > 0 else None
    lb = parse_hex(lt[1]) if len(lt) > 1 else None
    pe_raw = read(DEV + "/device/pre_eol_info")
    pe = parse_hex(pe_raw)
    rev = ext_csd_rev()
    spec, supported, note = spec_info(rev, la, lb, pe)
    written, days, per_day = writes_since_boot()
    entries = log_entries()
    prev = entries[-1] if entries else None
    # EN: "tracked since" = date of the first log entry; today if the log is empty.
    # UK: "tracked since" = дата першого запису журналу; сьогодні, якщо журнал порожній.
    first_log_date = entries[0]["ts"].date().isoformat() if entries else now.date().isoformat()
    delta = compute_delta(prev, now, days, written)
    lifetime, lifetime_status = compute_lifetime(prev, days, written)
    # EN: Unrounded elapsed hours, used for the minimum-window check. The
    #     displayed elapsed_hours is rounded to 2 decimals, which could turn a
    #     few seconds into 0.00 and blur the comparison near the limit.
    # UK: Неокруглені години, що минули, для перевірки мінімального вікна.
    #     Показане elapsed_hours округлене до 2 знаків, тому кілька секунд могли б
    #     стати 0.00 і спотворити порівняння біля межі.
    elapsed_exact = None
    if prev is not None:
        elapsed_exact = (now - prev["ts"]).total_seconds() / 3600.0
    # EN: /proc/<pid>/io is root-only for other users' processes, so a non-root
    #     run would only see its own processes. Report writers only as root.
    # UK: /proc/<pid>/io доступний лише root для процесів інших користувачів,
    #     тому без root видно лише власні процеси. Показувати лише від root.
    tops = top_writers(5) if os.geteuid() == 0 else []
    alerts = []

    # EN: Wear-counter alerts only make sense when the chip defines the values.
    # UK: Сповіщення за лічильниками зносу мають сенс лише коли чип визначає ці значення.
    if pe is not None and 0x02 <= pe <= 0x03:
        alerts.append("pre_eol_info %s = %s" % (hx(pe), eol_text(pe)))
    for label, v in (("Type A", la), ("Type B", lb)):
        if v is not None and v >= 0x08:
            alerts.append("life_time %s %s = %s" % (label, hx(v), life_text(v)))
    if prev is not None:
        for label, v, pv in (("Type A", la, prev["life_a"]), ("Type B", lb, prev["life_b"])):
            # EN: 0x00 means "not defined", so ignore it in the comparison.
            # UK: 0x00 означає "не визначено", тому не враховувати його в порівнянні.
            if v not in (None, 0) and pv is not None and v > pv:
                alerts.append("life_time %s increased from %s to %s since previous log entry"
                              % (label, hx(pv), hx(v)))

    # EN: Write-rate alert for every chip. Prefer the delta since the previous
    #     sample; fall back to the average since boot on a fresh baseline.
    # UK: Сповіщення про швидкість запису для будь-якого чипа. Спершу брати
    #     різницю від попереднього вимірювання; на свіжій базовій точці -
    #     середнє від завантаження.
    # EN: A delta measured over a short window (minutes) is noisy once scaled
    #     to a day, so the delta alert only fires when the window is at least
    #     min_delta_hours. The delta itself is still computed and shown.
    #     Why: delta_mb_per_day = delta_mb / (elapsed_hours / 24). Over a few
    #     minutes even a small burst of writes is scaled up to a full day and
    #     can exceed the threshold, which is a false alarm. The daily timer
    #     runs about 24 h after the previous entry, so it always evaluates the
    #     alert. When skipped, the summary and JSON say so explicitly.
    # UK: Різниця, виміряна за коротке вікно (хвилини), є шумною після
    #     масштабування до доби, тому сповіщення за різницею спрацьовує лише
    #     коли вікно не менше min_delta_hours. Сама різниця все одно
    #     обчислюється і показується.
    #     Навіщо: delta_mb_per_day = delta_mb / (elapsed_hours / 24). За кілька
    #     хвилин навіть невеликий сплеск записів масштабується до цілої доби і
    #     може перевищити поріг, що є хибною тривогою. Щоденний таймер
    #     спрацьовує приблизно через 24 год після попереднього запису, тому
    #     завжди перевіряє сповіщення. Якщо перевірку пропущено, звіт і JSON
    #     прямо про це повідомляють.
    rate_source = None
    delta_alert_skipped = None
    if delta["delta_mb_per_day"] is not None:
        rate_source = "delta"
        # EN: Short window: record why the alert was skipped, but do not alert.
        # UK: Коротке вікно: записати, чому сповіщення пропущено, але не сповіщати.
        if elapsed_exact is not None and elapsed_exact < min_delta_hours:
            delta_alert_skipped = ("short-window: %.2f h since previous sample < %.2f h minimum"
                                   % (elapsed_exact, min_delta_hours))
        elif delta["delta_mb_per_day"] > threshold:
            alerts.append("write rate %.1f MiB/day since previous sample exceeds %.1f MiB/day"
                          % (delta["delta_mb_per_day"], threshold))
    elif days is not None and per_day is not None and days >= 0.25:
        rate_source = "since-boot-average"
        if per_day > threshold:
            alerts.append("average write rate %.1f MiB/day since boot exceeds %.1f MiB/day"
                          % (per_day, threshold))

    def r(x, n=1):
        return None if x is None else round(x, n)

    return {
        "timestamp": now.isoformat(timespec="seconds"),
        "device": os.path.basename(os.path.realpath(DEV)),
        "chip": chip_info(),
        "ext_csd_rev": rev,
        "emmc_spec": spec,
        "wear_counters_supported": supported,
        "wear_counters_note": note,
        "life_time": {
            "raw": lt_raw,
            "type_a": {"raw": hx(la), "decoded": life_text(la)},
            "type_b": {"raw": hx(lb), "decoded": life_text(lb)},
        },
        "pre_eol_info": {"raw": hx(pe), "decoded": eol_text(pe)},
        "uptime_days": r(days, 3),
        "written_mib_since_boot": r(written),
        "avg_mib_per_day_since_boot": r(per_day),
        "previous_sample": delta["prev_ts"],
        "elapsed_hours": delta["elapsed_hours"],
        "delta_status": delta["status"],
        "delta_mib": delta["delta_mb"],
        "delta_mib_per_day": delta["delta_mb_per_day"],
        "write_rate_alert_basis": rate_source,
        "max_daily_mb": threshold,
        "min_delta_hours": min_delta_hours,
        "delta_alert_skipped": delta_alert_skipped,
        "lifetime_written_mib": r(lifetime),
        "lifetime_status": lifetime_status,
        "lifetime_tracked_since": first_log_date,
        "top_writers": [{"comm": c, "pid": p, "written_mib": round(wb / MIB, 1)}
                        for wb, p, c in tops] if tops else None,
        "alerts": alerts,
    }


def fmt(v, spec="%.1f"):
    return "na" if v is None else spec % v


def print_summary(m):
    c = m["chip"]
    print("eMMC wear report - %s" % m["timestamp"])
    print("Chip:         %s  size %s GB  manfid %s  oemid %s  mfg date %s  fwrev %s  hwrev %s"
          % (c["name"] or "?", c["size_gb"] if c["size_gb"] is not None else "?",
             c["manfid"] or "?", c["oemid"] or "?", c["mfg_date"] or "?",
             c["fwrev"] or "?", c["hwrev"] or "?"))
    print("Spec:         %s  |  %s" % (m["emmc_spec"], m["wear_counters_note"]))
    lt = m["life_time"]
    print("life_time:    raw %s  |  Type A (SLC): %s  |  Type B (MLC): %s"
          % (lt["raw"] or "na", lt["type_a"]["decoded"], lt["type_b"]["decoded"]))
    print("pre_eol:      raw %s  |  %s" % (m["pre_eol_info"]["raw"] or "na",
                                           m["pre_eol_info"]["decoded"]))
    print("Uptime:       %s days" % fmt(m["uptime_days"], "%.2f"))
    print("Written:      %s MiB since boot" % fmt(m["written_mib_since_boot"]))
    print("Avg rate:     %s MiB/day since boot" % fmt(m["avg_mib_per_day_since_boot"]))
    print("Lifetime:     %s MiB (tracked since %s)"
          % (fmt(m["lifetime_written_mib"]), m["lifetime_tracked_since"]))
    if m["delta_status"] == "ok":
        print("Delta rate:   %s MiB/day (%s MiB in %s h since %s)"
              % (fmt(m["delta_mib_per_day"]), fmt(m["delta_mib"]),
                 fmt(m["elapsed_hours"], "%.2f"), m["previous_sample"]))
    else:
        print("Delta rate:   na (%s)" % m["delta_status"])
    print("Threshold:    %s MiB/day" % fmt(m["max_daily_mb"]))
    if m["delta_alert_skipped"]:
        print("Delta alert:  skipped (%s)" % m["delta_alert_skipped"])
    if m["top_writers"]:
        print("Top writers (bytes written to storage since each process started):")
        for i, w in enumerate(m["top_writers"], 1):
            print("  %d. %-20s pid %-6d %8.1f MiB" % (i, w["comm"], w["pid"], w["written_mib"]))
    else:
        print("Top writers:  unavailable (run as root to read /proc/<pid>/io)")
    for a in m["alerts"]:
        print("ALERT: " + a)
    if not m["alerts"]:
        print("Status:       no alert")


def log_line(m):
    # EN: One compact ASCII line, key=value, parseable by parse_log_line().
    # UK: Один компактний ASCII-рядок key=value, який читає parse_log_line().
    lt = m["life_time"]
    a_raw = parse_hex(lt["type_a"]["raw"])
    b_raw = parse_hex(lt["type_b"]["raw"])
    pe = parse_hex(m["pre_eol_info"]["raw"])
    top3 = ",".join("%s:%d:%.1fMB" % (w["comm"].replace(",", "_"), w["pid"], w["written_mib"])
                    for w in (m["top_writers"] or [])[:3]) or "na"
    spec = "unknown"
    if m["ext_csd_rev"] is not None:
        spec = m["emmc_spec"].split(" (")[0].replace(" ", "")
    line = ("%s spec=%s ext_csd_rev=%s life_time=%s/%s life_A=%s life_B=%s "
            "pre_eol=%s pre_eol_status=%s uptime_days=%s written_mb=%s mb_per_day=%s "
            "delta_mb=%s delta_mb_per_day=%s lifetime_written_mb=%s top3=%s%s") % (
        m["timestamp"], spec,
        "na" if m["ext_csd_rev"] is None else m["ext_csd_rev"],
        lt["type_a"]["raw"] or "na", lt["type_b"]["raw"] or "na",
        life_short(a_raw), life_short(b_raw),
        m["pre_eol_info"]["raw"] or "na", eol_short(pe),
        fmt(m["uptime_days"], "%.2f"), fmt(m["written_mib_since_boot"]),
        fmt(m["avg_mib_per_day_since_boot"]),
        fmt(m["delta_mib"]), fmt(m["delta_mib_per_day"]),
        fmt(m["lifetime_written_mib"]),
        top3,
        "".join(" ALERT: " + a for a in m["alerts"]),
    )
    return line


def threshold_default():
    v = parse_float(os.environ.get("EMMC_MAX_DAILY_MB"))
    return v if v is not None and v > 0 else 1000.0


def min_delta_default():
    # EN: Default minimum delta window: 1 hour, or EMMC_MIN_DELTA_HOURS.
    # UK: Типове мінімальне вікно різниці: 1 година, або EMMC_MIN_DELTA_HOURS.
    v = parse_float(os.environ.get("EMMC_MIN_DELTA_HOURS"))
    return v if v is not None and v >= 0 else 1.0


def main():
    ap = argparse.ArgumentParser(
        prog="emmc-wear-check",
        description="Read-only eMMC wear and flash write-rate monitor.")
    ap.add_argument("--log", action="store_true",
                    help="append one compact line to %s" % LOG)
    ap.add_argument("--json", action="store_true",
                    help="print all metrics as compact JSON (writes nothing)")
    ap.add_argument("--max-daily-mb", type=float, default=None, metavar="N",
                    help="write-rate alert threshold in MiB/day (default 1000, "
                         "or EMMC_MAX_DAILY_MB)")
    ap.add_argument("--min-delta-hours", type=float, default=None, metavar="H",
                    help="minimum hours since the previous log entry before the "
                         "delta write-rate alert is evaluated (default 1.0, "
                         "or EMMC_MIN_DELTA_HOURS)")
    args = ap.parse_args()
    threshold = args.max_daily_mb if args.max_daily_mb is not None else threshold_default()
    if threshold <= 0:
        ap.error("--max-daily-mb must be positive")
    min_delta = args.min_delta_hours if args.min_delta_hours is not None else min_delta_default()
    if min_delta < 0:
        ap.error("--min-delta-hours must not be negative")

    m = collect(threshold, min_delta)
    if args.json:
        print(json.dumps(m, separators=(",", ":"), ensure_ascii=True))
    else:
        print_summary(m)

    if args.log:
        line = log_line(m)
        try:
            with open(LOG, "a") as f:
                f.write(line + "\n")
        except OSError as e:
            print("ERROR: could not append to %s: %s" % (LOG, e), file=sys.stderr)
            return 1
        if not args.json:
            print("Logged:       appended 1 line (%d bytes) to %s" % (len(line.encode()) + 1, LOG))
    return 0


if __name__ == "__main__":
    sys.exit(main())
