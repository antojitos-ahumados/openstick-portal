#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Version: 2026-12-30.1
# Changelog:
#   2026-12-30.1  Use only SAVE_INTERVAL_HOURS; added legacy MODE and
#                 shutdown no-op tests.
#   2026-12-29.1  First version.
# Installed: not installed; run from the source folder
# Written by Grok Bot, an AI assistant. / Написано Grok Bot, ШІ-асистентом.
"""Tests for emmc-wear-check using fake kernel files in a temporary folder.
Run: python3 -B test_emmc_wear_check.py
Тести emmc-wear-check з імітованими файлами ядра в тимчасовому каталозі."""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "emmc-wear-check.py")
MIB = 2048  # sectors per MiB


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t)
        for d in ("sys", "units", "disk", "ram"):
            os.mkdir(self.p(d))
        for u in ("emmc-wear-check.timer", "emmc-wear-check.service"):
            shutil.copy(os.path.join(HERE, u), self.p("units/" + u))
        # EN: Fake systemctl that records calls and remembers whether the
        #     shutdown hook is active.
        # UK: Імітований systemctl, що записує виклики й пам'ятає, чи активний
        #     обробник вимкнення.
        self.put("systemctl", """#!/bin/sh
d=%s
echo "$*" >> $d/calls
case "$1" in
  start) touch $d/active ;;
  disable) rm -f $d/active ;;
  is-active) [ -e $d/active ] ;;
esac
""" % self.t)
        os.chmod(self.p("systemctl"), 0o755)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("EMMC_")}
        self.env.update({
            "EMMC_WEAR_CONFIG": self.p("conf"), "EMMC_WEAR_RUN_DIR": self.p("ram/run"),
            "EMMC_SYS_BLOCK": self.p("sys"), "EMMC_UPTIME_FILE": self.p("uptime"),
            "EMMC_BOOT_ID_FILE": self.p("boot_id"), "EMMC_UNIT_DIR": self.p("units"),
            "EMMC_SYSTEMCTL": self.p("systemctl"), "EMMC_WEAR_LOG": self.p("disk/emmc-wear.log"),
            "EMMC_DEBUG_GLOB": self.p("none/*"), "PYTHONDONTWRITEBYTECODE": "1"})
        self.state = self.p("disk/state/state.json")
        self.boot("boot-a", 24)
        self.dev("mmcblk0", 100)
        self.dev("mmcblk0boot0", 5)

    def p(self, name):
        return os.path.join(self.t, name)

    def put(self, name, text):
        with open(self.p(name), "w") as f:
            f.write(text)

    def get(self, name):
        with open(self.p(name)) as f:
            return f.read()

    def conf(self, **kw):
        kw.setdefault("STATE_FILE", self.state)
        self.put("conf", "# test\n" + "".join("%s=%s\n" % kv for kv in kw.items()))

    def boot(self, bid, hours):
        self.put("boot_id", bid + "\n")
        self.up(hours)

    def up(self, hours):
        self.put("uptime", "%.2f 0.00\n" % (hours * 3600))

    def dev(self, name, mib, life="0x00 0x00", eol="0x00"):
        os.makedirs(self.p("sys/%s/device" % name), exist_ok=True)
        self.put("sys/%s/stat" % name, "1 0 8 1 1 0 %d 1 0 1 1\n" % (mib * MIB))
        self.put("sys/%s/device/life_time" % name, life + "\n")
        self.put("sys/%s/device/pre_eol_info" % name, eol + "\n")

    def run_(self, *a, ok=True):
        r = subprocess.run([sys.executable, "-B", SCRIPT] + list(a), env=self.env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        else:
            self.assertNotEqual(r.returncode, 0, r.stdout)
        return r.stdout

    def js(self, *a):
        return json.loads(self.run_("--json", *a))

    def saved(self, name="mmcblk0"):
        return json.loads(self.get(self.state))["devices"][name]["total_sectors"] // MIB

    def age_state(self, hours):
        # EN: Pretend the last save happened some hours ago.
        # UK: Вдати, що останнє збереження було кілька годин тому.
        st = json.loads(self.get(self.state))
        for rec in st["devices"].values():
            ts = datetime.datetime.fromisoformat(rec["saved_at"]) - datetime.timedelta(hours=hours)
            rec["saved_at"] = ts.isoformat()
        self.put(self.state, json.dumps(st))

    def snapshot(self):
        out = {}
        for top in ("disk", "units"):
            for root, _, files in os.walk(self.p(top)):
                for f in files:
                    full = os.path.join(root, f)
                    out[full] = (self.get(full), os.stat(full).st_mtime_ns)
        return out


class Legacy(Base):
    def test_no_config_keeps_old_behavior(self):
        self.env["EMMC_DEV"] = self.p("sys/mmcblk0")
        m = self.js("--log")
        self.assertNotIn("mode", m)
        self.assertEqual(m["lifetime_status"], "initialized-no-previous-sample")
        self.assertIn("lifetime_written_mb=100.0", self.get("disk/emmc-wear.log"))
        self.run_("--apply", ok=False)


class Off(Base):
    def test_only_ram_is_written(self):
        self.conf(SAVE_INTERVAL_HOURS=0)
        self.put("disk/emmc-wear.log", "old history\n")
        before = self.snapshot()
        m = self.js("--log")
        self.assertEqual(m["device"], "mmcblk0")
        self.assertEqual(m["written_mib_since_boot"], 100.0)
        self.assertAlmostEqual(m["avg_mib_per_hour_since_boot"], 4.17)
        self.assertIsNone(m["lifetime_written_mib"])
        self.assertEqual(m["lifetime_status"], "disabled")
        self.assertIn("SAVE_INTERVAL_HOURS=0", self.run_())
        self.run_("--save")
        self.assertEqual(self.snapshot(), before)
        self.assertIn("written_mb=100.0", self.get("ram/run/emmc-wear.log"))

    def test_delta_alert_from_ram(self):
        self.conf(SAVE_INTERVAL_HOURS=0, MAX_DAILY_MB=200, RATED_TBW=1)
        self.run_("--log")
        line = self.get("ram/run/emmc-wear.log").split(" ", 1)
        ts = datetime.datetime.fromisoformat(line[0]) - datetime.timedelta(hours=12)
        self.put("ram/run/emmc-wear.log", ts.isoformat() + " " + line[1])
        self.dev("mmcblk0", 400)
        self.up(36)
        m = self.js()
        self.assertEqual(m["delta_mib"], 300.0)
        self.assertTrue(any("exceeds 200.0" in a for a in m["alerts"]))
        self.assertEqual(m["life_estimate"]["basis"], "total-life-from-new")

    def test_ram_log_is_bounded(self):
        self.conf(SAVE_INTERVAL_HOURS=0)
        self.run_("--log")
        line = self.get("ram/run/emmc-wear.log")
        self.put("ram/run/emmc-wear.log", line * 40)
        self.run_("--log")
        self.assertEqual(len(self.get("ram/run/emmc-wear.log").splitlines()), 30)

    def test_apply_disables_persistent_stamp(self):
        self.conf(SAVE_INTERVAL_HOURS=0)
        self.run_("--apply")
        self.assertIn("Persistent=false", self.get("units/emmc-wear-check.timer.d/mode.conf"))
        self.assertEqual(self.get("calls").split("\n")[0], "daemon-reload")
        self.assertIn("StandardOutput=null", self.get("units/emmc-wear-check.service.d/mode.conf"))
        self.assertFalse(os.path.exists(self.state))
        self.conf(SAVE_INTERVAL_HOURS=24)
        self.run_("--apply")
        self.assertFalse(os.path.exists(self.p("units/emmc-wear-check.service.d/mode.conf")))


class Local(Base):
    def test_interval_shutdown_reboot(self):
        self.conf(SAVE_INTERVAL_HOURS=3)
        self.run_("--apply")
        self.assertEqual(self.saved(), 100)
        self.assertIn("OnUnitActiveSec=10800s", self.get("units/emmc-wear-check.timer.d/mode.conf"))
        self.assertIn("ExecStop=/usr/local/bin/emmc-wear-check --save",
                      self.get("units/emmc-wear-check-shutdown.service"))
        self.assertIn("restart emmc-wear-check.timer", self.get("calls"))

        self.dev("mmcblk0", 150)
        self.up(27)
        self.assertEqual(self.js()["lifetime_written_mib"], 150.0)
        self.assertEqual(self.saved(), 100)          # status writes nothing
        self.run_("--log")                            # timer run
        self.run_("--log")                            # repeat: no double count
        self.assertEqual(self.saved(), 150)
        self.assertEqual(os.listdir(self.p("disk")), ["state"])
        self.assertEqual(os.listdir(self.p("disk/state")), ["state.json"])

        self.dev("mmcblk0", 160)
        self.run_("--save")                           # shutdown hook
        self.assertEqual(self.saved(), 160)

        # EN: New boot whose counters already exceed the old ones: only boot_id
        #     reveals it.
        # UK: Нове завантаження, лічильники якого вже більші за старі: це видно
        #     лише за boot_id.
        self.boot("boot-b", 30)
        self.dev("mmcblk0", 200)
        m = self.js()
        self.assertEqual(m["lifetime_written_mib"], 360.0)
        self.assertEqual(m["lifetime_status"], "reboot-recovered")
        self.assertEqual(m["delta_status"], "rebooted-since-previous-sample")
        self.run_("--save")
        self.run_("--save")
        self.assertEqual(self.saved(), 360)
        self.assertAlmostEqual(self.js()["lifetime_tracked_days"], 57 / 24, places=2)

        self.dev("mmcblk0", 10)                       # counter reset, same boot
        self.assertEqual(self.js("--log")["lifetime_status"], "counter-reset")
        self.assertEqual(self.saved(), 370)

    def test_eight_hour_interval(self):
        self.conf(SAVE_INTERVAL_HOURS=8)
        self.run_("--apply")
        conf = self.get("units/emmc-wear-check.timer.d/mode.conf")
        self.assertIn("OnCalendar=\n", conf)
        self.assertIn("OnActiveSec=28800s", conf)
        self.assertIn("OnUnitActiveSec=28800s", conf)
        self.age_state(8)
        self.up(32)
        self.dev("mmcblk0", 180)
        m = self.js("--log")
        self.assertEqual(m["save_interval_hours"], 8.0)
        self.assertEqual(m["delta_mib"], 80.0)
        self.assertIsNone(m["delta_alert_skipped"])
        self.assertEqual(self.saved(), 180)

    def test_alerts_and_estimate(self):
        self.conf(SAVE_INTERVAL_HOURS=24, MAX_DAILY_MB=100, RATED_TBW=0.5)
        self.dev("mmcblk0", 100, "0x02 0x01", "0x01")
        self.run_("--log")
        self.age_state(12)
        self.dev("mmcblk0", 300, "0x03 0x01", "0x02")
        self.up(36)
        m = self.js()
        self.assertEqual(m["delta_mib"], 200.0)
        text = " ".join(m["alerts"])
        for part in ("pre_eol_info", "increased from 0x02 to 0x03", "exceeds 100.0"):
            self.assertIn(part, text)
        self.assertEqual(m["lifetime_avg_mib_per_day"], 200.0)
        self.assertEqual(m["life_estimate"]["basis"], "remaining")
        self.assertIn("remaining", self.run_())

    def test_migration_from_old_log(self):
        ts = (datetime.datetime.now().astimezone() - datetime.timedelta(hours=6)).isoformat(timespec="seconds")
        self.put("disk/emmc-wear.log", "%s uptime_days=0.75 written_mb=80.0 lifetime_written_mb=500.0\n" % ts)
        self.conf(SAVE_INTERVAL_HOURS=24, KEEP_LOG="yes")
        self.run_("--log")
        self.assertEqual(self.saved(), 520)
        self.assertIn("lifetime_written_mb=520.0", self.get("disk/emmc-wear.log"))

    def test_multiple_devices(self):
        self.dev("mmcblk1", 7)
        self.conf(SAVE_INTERVAL_HOURS=24, DEVICES='"mmcblk0, /dev/mmcblk1"')
        m = self.js("--log")
        self.assertEqual(m["additional_devices"][0]["lifetime_written_mib"], 7.0)
        shutil.rmtree(self.p("sys/mmcblk1"))
        self.run_("--save")
        self.assertEqual(self.saved("mmcblk1"), 7)

    def test_parallel_saves(self):
        self.conf(SAVE_INTERVAL_HOURS=24)
        self.run_("--save")
        self.dev("mmcblk0", 130)
        ps = [subprocess.Popen([sys.executable, "-B", SCRIPT, "--save"], env=self.env) for _ in range(5)]
        self.assertEqual([p.wait() for p in ps], [0] * 5)
        self.assertEqual(self.saved(), 130)

    def test_damaged_state_is_kept(self):
        self.conf(SAVE_INTERVAL_HOURS=24)
        self.run_("--save")
        self.put(self.state, "{broken")
        self.run_("--save", ok=False)
        self.run_("--log", ok=False)
        self.assertEqual(self.get(self.state), "{broken")

    def test_switch_to_off(self):
        self.conf(SAVE_INTERVAL_HOURS=24)
        self.run_("--apply")
        self.dev("mmcblk0", 120)
        self.conf(SAVE_INTERVAL_HOURS=0)
        self.run_("--apply")
        self.assertEqual(self.saved(), 120)
        self.assertFalse(os.path.exists(self.p("units/emmc-wear-check-shutdown.service")))
        self.assertNotIn("OnActiveSec", self.get("units/emmc-wear-check.timer.d/mode.conf"))


class Config(Base):
    def test_bad_values(self):
        for kw in ({"MODE": "on"}, {"SAVE_INTERVAL_HOURS": -1}, {"SAVE_INTERVAL_HOURS": 0.01}, {"SAVE_INTERVAL_HOURS": "inf"}, {"SAVE_INTERVAL_HOURS": "nan"},
                   {"RATED_TBW": "x"}, {"TYPO": 1}, {"DEVICES": "../x"}, {"STATE_FILE": "rel"}):
            self.conf(**kw)
            self.run_(ok=False)

    def test_example_config(self):
        shutil.copy(os.path.join(HERE, "emmc-wear-check.conf.example"), self.p("conf"))
        self.assertEqual(self.js()["mode"], "local")
        self.assertEqual(self.run_("--version").strip(), "2026-12-30.1")


    def stderr(self, *a):
        r = subprocess.run([sys.executable, "-B", SCRIPT] + list(a), env=self.env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stderr

    def test_legacy_mode_mapping(self):
        cases = [
            ({"MODE": "off", "SAVE_INTERVAL_HOURS": 24}, 0.0),
            ({"MODE": "off"}, 0.0),
            ({"MODE": "local", "SAVE_INTERVAL_HOURS": 6}, 6.0),
            ({"MODE": "local"}, 24.0),
            ({"MODE": "local", "SAVE_INTERVAL_HOURS": 0}, 0.0),
        ]
        for kw, expected in cases:
            self.conf(**kw)
            m = self.js()
            self.assertEqual(m["save_interval_hours"], expected)
            self.assertEqual(m["mode"], "local" if expected else "off")
            self.assertIn("MODE=%s is obsolete" % kw["MODE"], self.stderr("--json"))
        self.conf(SAVE_INTERVAL_HOURS=8)
        self.assertEqual(self.stderr("--json"), "")

    def test_default_is_off(self):
        self.conf()
        m = self.js("--log")
        self.assertEqual(m["save_interval_hours"], 0.0)
        self.assertFalse(os.path.exists(self.state))

    def test_off_keeps_leftover_state_and_shutdown_is_noop(self):
        self.conf(SAVE_INTERVAL_HOURS=8)
        self.run_("--apply")
        self.dev("mmcblk0", 150)
        # EN: A shutdown hook left over from before --apply must still do nothing.
        # UK: Обробник вимкнення, що залишився до запуску --apply, також нічого
        #     не повинен робити.
        self.conf(SAVE_INTERVAL_HOURS=0, KEEP_LOG="yes")
        before = self.snapshot()
        self.run_("--save")
        self.run_("--log")
        self.assertEqual(self.snapshot(), before)
        self.assertIn("OnUnitActiveSec=28800s", self.get("units/emmc-wear-check.timer.d/mode.conf"))


if __name__ == "__main__":
    unittest.main()
