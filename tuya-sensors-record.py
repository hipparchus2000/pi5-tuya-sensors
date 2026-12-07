#!/usr/bin/env python3
"""
tuya-sensors-record.py
Poll Tuya Wi-Fi temperature/humidity and door sensors on the Pi 5
and append one row per device to a SQLite database, sensors.db.

Run every 2 hours from cron (see install-tinytuya-pi5.sh):
    0 */2 * * * $HOME/tuya-env/bin/python $HOME/tuya-sensors/tuya-sensors-record.py

Setup on the Pi:
    1. Run install-tinytuya-pi5.sh, then the tinytuya wizard.
    2. Copy the wizard's devices.json to ~/tuya-sensors/devices.json
       (same folder as this script). That file holds device IDs,
       local keys, IPs and names - keep it private, do not share it.
    3. Test once:  ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-record.py
       then: sqlite3 ~/tuya-sensors/sensors.db "SELECT * FROM readings;"
    4. Check the DPS mapping below against your devices. Common
       Tuya temp/humidity sensors use:
           DPS 1 = temperature x10 (235 = 23.5 C)
           DPS 2 = humidity (55 = 55%)
           DPS 3 or 4 = battery %  (some use DPS 4, some report 0-100,
                        some report a low-battery boolean instead)
       Door/window contact sensors commonly use:
           DPS 1 = True/False, True = open on most, closed on some.
       If a value looks wrong, run the discover step in the README
       comments below and edit DPS_MAP for that device name.
    5. If a battery sensor does not answer, it is usually asleep -
       that is normal for Wi-Fi battery sensors. The script logs
       "unreachable" and moves on instead of failing the whole run.
       A door opening between polls is only seen as the state at
       the next poll time; this is polling, not instant push.

Storage: SQLite, ~/tuya-sensors/sensors.db (one file, no server).
    Table readings:
        timestamp TEXT, device TEXT, device_id TEXT,
        temp_c REAL, humidity_pct REAL, battery_pct REAL,
        door_open INTEGER (1 = open, 0 = closed, NULL = n/a),
        raw_dps TEXT (JSON), error TEXT
    WAL mode is on, so a 2-hourly write is one small transaction -
    far kinder to the Pi's NVMe than appending a big log file.
    Query it with:
        sqlite3 ~/tuya-sensors/sensors.db \
          "SELECT timestamp, device, temp_c, humidity_pct, battery_pct \
           FROM readings ORDER BY timestamp DESC LIMIT 20;"
        sqlite3 ~/tuya-sensors/sensors.db \
          "SELECT * FROM readings WHERE device LIKE '%door%' \
           AND door_open = 1 ORDER BY timestamp DESC LIMIT 20;"
    Export to CSV any time with:
        sqlite3 -header -csv ~/tuya-sensors/sensors.db \
          "SELECT * FROM readings;" > ~/tuya-sensors/sensor-log.csv
"""
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
DEVICES_FILE = os.path.join(BASE, "devices.json")
DB_FILE = os.path.join(BASE, "sensors.db")

# --- Edit this only if your sensors use different DPS numbers ---
# Keyed by a substring of the device name (from devices.json).
# temp/humidity are divided by 10 if the raw value is > 100 and
# looks like a x10 reading; set "temp_div" to 1 if yours is already in C.
DPS_MAP = {
    "default": {"temp": "1", "humidity": "2", "battery": "4",
                "door": "1", "temp_div": 10},
}

RETRIES = 3          # tries per device (battery sensors often sleep)
RETRY_DELAY_S = 5
TIMEOUT_S = 10       # tinytuya status() timeout, seconds


def load_devices():
    if not os.path.exists(DEVICES_FILE):
        print(f"ERROR: {DEVICES_FILE} not found.", file=sys.stderr)
        print("Run: ~/tuya-env/bin/python -m tinytuya wizard", file=sys.stderr)
        print("then copy devices.json to ~/tuya-sensors/devices.json", file=sys.stderr)
        sys.exit(1)
    with open(DEVICES_FILE) as f:
        data = json.load(f)
    # Wizard format is a list of device dicts; accept a dict too.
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
    """Best-effort decode of raw DPS into temp/humidity/battery/door."""
    m = mapping_for(name)
    temp = humidity = battery = door = None
    if not isinstance(dps, dict):
        return temp, humidity, battery, door
    # Temperature
    raw = dps.get(m["temp"])
    if _num(raw):
        temp = raw / m.get("temp_div", 10) if abs(raw) > 100 else float(raw)
    # Humidity
    raw = dps.get(m["humidity"])
    if _num(raw):
        humidity = float(raw)
    # Battery: DPS 4 first, fall back to DPS 3
    for key in (m["battery"], "3", "4"):
        raw = dps.get(key)
        if _num(raw):
            battery = float(raw)
            break
        if isinstance(raw, bool):
            battery = None  # low-battery flag, not a percentage
            break
    # Door: only meaningful for contact sensors; for temp sensors
    # DPS 1 is temperature, so only decode a door if the device
    # name says door/window/contact, or no temp was found.
    low = name.lower()
    if any(w in low for w in ("door", "window", "contact")) or temp is None:
        raw = dps.get(m["door"])
        if isinstance(raw, bool):
            door = raw
        elif isinstance(raw, str):
            door = raw.lower() in ("true", "open", "1")
    return temp, humidity, battery, door


def poll_one(dev):
    """Poll one device, retrying. Returns (dps_dict, error_string)."""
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
        except Exception as e:  # noqa: BLE001 - log it, keep polling others
            last_err = f"{type(e).__name__}: {e}"[:200]
        if attempt < RETRIES - 1:
            time.sleep(RETRY_DELAY_S)
    return None, last_err or "no reply (sensor asleep?)"


def store(rows):
    """Create sensors.db / readings table if needed, insert rows."""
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
