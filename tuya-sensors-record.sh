#!/bin/bash
# tuya-sensors-record.sh
# Bash wrapper for the Tuya sensor recorder. The recording logic is
# Python (tinytuya is a Python library - there is no pure-bash way to
# speak the Tuya local protocol), embedded below so this one .sh file
# is all you need to copy to the Pi.
#
# Run every 2 hours from cron:
#   0 */2 * * * bash $HOME/tuya-sensors/tuya-sensors-record.sh >> $HOME/tuya-sensors/record.log 2>&1
#
# Setup: run install-tinytuya-pi5.sh first, then the tinytuya wizard,
# copy devices.json to ~/tuya-sensors/devices.json, copy this file to
# ~/tuya-sensors/tuya-sensors-record.sh, then test once:
#   bash ~/tuya-sensors/tuya-sensors-record.sh
#   sqlite3 ~/tuya-sensors/sensors.db "SELECT * FROM readings;"
#
# Storage: SQLite, ~/tuya-sensors/sensors.db, table readings.
#   timestamp, device, device_id, temp_c, humidity_pct,
#   battery_pct, door_open (1=open, 0=closed, NULL=n/a),
#   raw_dps (JSON), error
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export TUYA_SENSORS_DIR="$SCRIPT_DIR"

# Prefer the tinytuya venv if it exists, otherwise system python3.
if [ -x "$HOME/tuya-env/bin/python" ]; then
  PY="$HOME/tuya-env/bin/python"
else
  PY="python3"
fi

"$PY" - <<'PYEOF'
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

BASE = os.environ.get("TUYA_SENSORS_DIR") or os.path.dirname(os.path.abspath(__file__))
DEVICES_FILE = os.path.join(BASE, "devices.json")
DB_FILE = os.path.join(BASE, "sensors.db")

# DPS mapping: edit only if your sensors use different numbers.
# Common Tuya temp/humidity: DPS 1 = temp x10, DPS 2 = humidity,
# DPS 3 or 4 = battery %. Door/contact: DPS 1 = True/False.
DPS_MAP = {
    "default": {"temp": "1", "humidity": "2", "battery": "4",
                "door": "1", "temp_div": 10},
}
RETRIES = 3
RETRY_DELAY_S = 5
TIMEOUT_S = 10


def load_devices():
    if not os.path.exists(DEVICES_FILE):
        print(f"ERROR: {DEVICES_FILE} not found.", file=sys.stderr)
        print("Run: ~/tuya-env/bin/python -m tinytuya wizard", file=sys.stderr)
        print("then copy devices.json to ~/tuya-sensors/devices.json", file=sys.stderr)
        sys.exit(1)
    with open(DEVICES_FILE) as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("devices", [data])
    return data


def mapping_for(name):
    for key, m in DPS_MAP.items():
        if key != "default" and key.lower() in name.lower():
            return m
    return DPS_MAP["default"]


def _num(raw):
    # bool is a subclass of int in Python - a door True/False must
    # never be read as a temperature of 1.0 / 0.0 C.
    return isinstance(raw, (int, float)) and not isinstance(raw, bool)


def decode(name, dps):
    m = mapping_for(name)
    temp = humidity = battery = door = None
    if not isinstance(dps, dict):
        return temp, humidity, battery, door
    raw = dps.get(m["temp"])
    if _num(raw):
        temp = raw / m.get("temp_div", 10) if abs(raw) > 100 else float(raw)
    raw = dps.get(m["humidity"])
    if _num(raw):
        humidity = float(raw)
    for key in (m["battery"], "3", "4"):
        raw = dps.get(key)
        if _num(raw):
            battery = float(raw)
            break
        if isinstance(raw, bool):
            battery = None
            break
    low = name.lower()
    if any(w in low for w in ("door", "window", "contact")) or temp is None:
        raw = dps.get(m["door"])
        if isinstance(raw, bool):
            door = raw
        elif isinstance(raw, str):
            door = raw.lower() in ("true", "open", "1")
    return temp, humidity, battery, door


def poll_one(dev):
    import tinytuya
    dev_id = dev.get("id") or dev.get("device_id")
    key = dev.get("key") or dev.get("local_key")
    ip = dev.get("ip")
    version = float(dev.get("version", 3.3))
    if not dev_id or not key:
        return None, "missing id/key in devices.json"
    if not ip:
        return None, "missing ip - run: python -m tinytuya scan"
    last_err = ""
    for attempt in range(RETRIES):
        try:
            d = tinytuya.Device(dev_id, ip, key, version=version)
            d.set_socketTimeout(TIMEOUT_S)
            data = d.status()
            if isinstance(data, dict) and "dps" in data:
                return data["dps"], ""
            if isinstance(data, dict) and "Error" in data:
                last_err = str(data.get("Error"))
            else:
                last_err = f"unexpected reply: {data!r}"[:200]
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"[:200]
        if attempt < RETRIES - 1:
            time.sleep(RETRY_DELAY_S)
    return None, last_err or "no reply (sensor asleep?)"


def store(rows):
    con = sqlite3.connect(DB_FILE)
    try:
        con.execute("PRAGMA journal_mode=WAL;")
        con.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                device TEXT NOT NULL,
                device_id TEXT,
                temp_c REAL,
                humidity_pct REAL,
                battery_pct REAL,
                door_open INTEGER,
                raw_dps TEXT,
                error TEXT
            )
        """)
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_readings_device_time "
            "ON readings (device, timestamp)")
        con.executemany(
            "INSERT INTO readings "
            "(timestamp, device, device_id, temp_c, humidity_pct, "
            " battery_pct, door_open, raw_dps, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        con.commit()
    finally:
        con.close()


def main():
    devices = load_devices()
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    rows = []
    for dev in devices:
        name = dev.get("name", dev.get("id", "unknown"))
        dev_id = dev.get("id") or dev.get("device_id", "")
        dps, err = poll_one(dev)
        if dps is not None:
            temp, hum, batt, door = decode(name, dps)
            rows.append((now, name, dev_id, temp, hum, batt,
                         None if door is None else int(door),
                         json.dumps(dps, sort_keys=True), ""))
            print(f"{name}: temp={temp} C hum={hum}% batt={batt}% "
                  f"door_open={door} dps={dps}")
        else:
            rows.append((now, name, dev_id, None, None, None, None,
                         "", err))
            print(f"{name}: UNREACHABLE - {err}")
    store(rows)
    print(f"Wrote {len(rows)} row(s) to {DB_FILE} (table readings)")


if __name__ == "__main__":
    main()
PYEOF
