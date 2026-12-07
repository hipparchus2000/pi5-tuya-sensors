#!/usr/bin/env python3
# tuya-sensors-record-cloud.py
# Record Tuya sensor readings via the Tuya Cloud API, not local polling.
#
# Why cloud, not local: battery temp/humidity and door sensors sleep
# most of the time and disconnect from Wi-Fi, so they have no IP in
# the router list and do not answer a local scan/poll. The cloud
# returns their last reported status even when they are asleep.
#
# Setup on the Pi 5:
#   cp tuya-sensors-record-cloud.py ~/tuya-sensors/
#   cp devices.json ~/tuya-sensors/devices.json   (from the wizard, if not there already)
#   # tinytuya.json must already be in ~ (the wizard saved it there)
# Test once:
#   ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-record-cloud.py
#   sqlite3 ~/tuya-sensors/sensors.db "SELECT * FROM readings;"
# Cron (every 2 hours) - only add this after the test run works:
#   0 */2 * * * /home/jeff/tuya-env/bin/python /home/jeff/tuya-sensors/tuya-sensors-record-cloud.py >> /home/jeff/tuya-sensors/record.log 2>&1
#
# Caution from tinytuya: the free Tuya IoT trial allows only a limited
# number of Cloud API calls. 6 devices x 12 polls/day = 72 status
# calls/day, plus a token call per run. If Tuya starts rejecting calls,
# poll less often (e.g. every 4 hours) or go back to local polling.
#
# Storage: SQLite, ~/tuya-sensors/sensors.db, table readings - same
# table as the local recorder, so the read script works unchanged.
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
BASE = os.path.join(HOME, "tuya-sensors")
DEVICES_FILE = os.path.join(BASE, "devices.json")
CREDS_FILE = os.path.join(HOME, "tinytuya.json")
DB_FILE = os.path.join(BASE, "sensors.db")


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


def load_creds():
    if not os.path.exists(CREDS_FILE):
        print(f"ERROR: {CREDS_FILE} not found.", file=sys.stderr)
        print("Run the tinytuya wizard first - it saves this file.", file=sys.stderr)
        sys.exit(1)
    with open(CREDS_FILE) as f:
        return json.load(f)


def decode_cloud(name, status):
    """Decode a tinytuya Cloud getstatus() result.

    Cloud format is normally:
      {"result": [{"code": "va_temperature", "value": 235}, ...], ...}
    Codes vary by device, so match by substring and keep the raw JSON
    in the DB whatever happens. Returns (temp, hum, batt, door).
    """
    temp = hum = batt = door = None
    items = []
    if isinstance(status, dict):
        res = status.get("result")
        if isinstance(res, list):
            items = res
        elif isinstance(res, dict):
            # Some devices return a dict of code->value
            items = [{"code": k, "value": v} for k, v in res.items()]
        elif isinstance(status.get("dps"), dict):
            # Fallback: local-style DPS dict {"1": 235, ...}
            dps = status["dps"]
            def num(v):
                return isinstance(v, (int, float)) and not isinstance(v, bool)
            if num(dps.get("1")):
                temp = dps["1"] / 10 if abs(dps["1"]) > 100 else float(dps["1"])
            if num(dps.get("2")):
                hum = float(dps["2"])
            for k in ("4", "3"):
                if num(dps.get(k)):
                    batt = float(dps[k])
                    break
            if isinstance(dps.get("1"), bool):
                door = dps["1"]
            return temp, hum, batt, door
    for it in items:
        if not isinstance(it, dict):
            continue
        code = str(it.get("code", "")).lower()
        val = it.get("value")
        # BUG FIX 7 Dec 2026: match the exact reading codes only.
        # Matching any code containing "temp" picked up
        # temp_sensitivity (10) last, overwriting the real
        # va_temperature (e.g. 199 = 19.9C) with 10.0 for every sensor.
        # Same trap exists for maxtemp_set / temp_alarm / temp_periodic_report.
        if code in ("va_temperature", "temp_current", "temperature") \
                and isinstance(val, (int, float)) and not isinstance(val, bool):
            temp = val / 10 if abs(val) > 100 else float(val)
        elif code in ("va_humidity", "humidity") and isinstance(val, (int, float)):
            hum = float(val)
        elif "battery" in code and "state" not in code and isinstance(val, (int, float)):
            batt = float(val)
        elif "battery" in code and isinstance(val, str) and val.rstrip("%").isdigit():
            batt = float(val.rstrip("%"))
        elif "door" in code or "contact" in code:
            if isinstance(val, bool):
                door = val
            elif isinstance(val, str):
                door = val.lower() in ("true", "open", "1", "opened")
    # Door sensors with no temp: if temp is still None, a boolean
    # va_switch / doorcontact value may already have set door above.
    return temp, hum, batt, door


def main():
    devices = load_devices()
    creds = load_creds()
    try:
        import tinytuya
    except ImportError:
        print("ERROR: tinytuya not installed in this Python.", file=sys.stderr)
        sys.exit(1)

    region = creds.get("apiRegion") or "eu"
    api_key = creds.get("apiKey")
    api_secret = creds.get("apiSecret")
    api_device = creds.get("apiDeviceID") or (devices[0].get("id") if devices else None)
    if not api_key or not api_secret or not api_device:
        print("ERROR: tinytuya.json is missing apiKey/apiSecret/apiDeviceID.", file=sys.stderr)
        sys.exit(1)

    cloud = tinytuya.Cloud(
        apiRegion=region, apiKey=api_key, apiSecret=api_secret,
        apiDeviceID=api_device)
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    rows = []
    for dev in devices:
        name = dev.get("name", dev.get("id", "unknown"))
        dev_id = dev.get("id") or dev.get("device_id", "")
        try:
            status = cloud.getstatus(dev_id)
        except Exception as e:
            status = {"Error": f"{type(e).__name__}: {e}"}
        if isinstance(status, dict) and status.get("success") is False:
            err = str(status.get("msg") or status)[:200]
            rows.append((now, name, dev_id, None, None, None, None,
                         json.dumps(status, sort_keys=True), err))
            print(f"{name}: CLOUD ERROR - {err}")
            continue
        if isinstance(status, dict) and "Error" in status:
            err = str(status.get("Error"))[:200]
            rows.append((now, name, dev_id, None, None, None, None,
                         json.dumps(status, sort_keys=True), err))
            print(f"{name}: ERROR - {err}")
            continue
        temp, hum, batt, door = decode_cloud(name, status)
        rows.append((now, name, dev_id, temp, hum, batt,
                     None if door is None else int(door),
                     json.dumps(status, sort_keys=True), ""))
        print(f"{name}: temp={temp} C hum={hum}% batt={batt}% "
              f"door_open={door} raw={json.dumps(status)[:200]}")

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
    print(f"Wrote {len(rows)} row(s) to {DB_FILE} (table readings)")


if __name__ == "__main__":
    main()
