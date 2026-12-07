# Tuya sensors on a Raspberry Pi 5

Log Tuya Wi-Fi temperature/humidity and door sensors every 2 hours,
store them in SQLite, and chart them over time — no local IP addresses
needed, because battery sensors sleep and disconnect from Wi-Fi.

## Why cloud polling, not local polling

Battery Tuya sensors sleep most of the time and drop off the network,
so they have no IP in the router list and do not answer a local scan.
The cloud returns their last reported reading even when they are asleep.

`tinytuya.Cloud().getstatus()` is the way in. Local polling
(`tuya-sensors-record.sh`) is kept here as an alternative for mains-powered
devices that stay on the network.

## Files

- `install-tinytuya-pi5.sh` — install tinytuya on a Pi 5 the light way.
  Do **not** run a full `pip install tinytuya` on a Pi with a flaky NVMe
  drive: the cryptography build is a sustained write and can latch the
  drive. This script uses `--no-deps` + `requests colorama pycryptodome`
  instead. See the notes in the script.
- `tuya-sensors-record-cloud.py` — poll all devices via the Tuya Cloud
  every run, write to SQLite `~/tuya-sensors/sensors.db`, table `readings`.
- `tuya-sensors-record.sh` / `tuya-sensors-record.py` — local polling
  version (needs an IP per device in `devices.json`).
- `tuya-sensors-read.sh` — show latest per device / last 20 rows,
  `--csv` to export `sensor-log.csv`.
- `tuya-sensors-chart.py` — make a standalone HTML chart
  (Chart.js, temperature + humidity vs time, door-open events).
  Buttons: Last week (default) / Last month / Last year / All time.
  Ad hoc window: `--since YYYY-MM-DD --until YYYY-MM-DD`.

## Setup

1. Tuya IoT Platform (iot.tuya.com): create a Cloud Project.
   **Data centre matters.** For an existing UK Smart Life account the
   project must be **Central Europe** (`eu`), not Western Europe (`eu-w`).
   A Western Europe project fails with error 1106 `permission deny`
   and the app account cannot be linked (data-centre mismatch).
2. Link the Smart Life app account: Devices → Link Tuya App Account,
   scan the QR with the Smart Life app (Me → QR button), tap Confirm login.
   Check the devices appear in Devices → All Devices.
3. On the Pi, run the tinytuya wizard to get local keys:
   ```bash
   ~/tuya-env/bin/python -m tinytuya wizard
   ```
   Region `eu` for Central Europe. This saves `tinytuya.json` (cloud
   credentials) and `devices.json` (device IDs + local keys) in `~`.
4. Copy the scripts and `devices.json` into `~/tuya-sensors/`:
   ```bash
   mkdir -p ~/tuya-sensors
   cp tuya-sensors-record-cloud.py tuya-sensors-read.sh tuya-sensors-chart.py ~/tuya-sensors/
   cp ~/devices.json ~/tuya-sensors/devices.json
   ```
5. Test once:
   ```bash
   ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-record-cloud.py
   bash ~/tuya-sensors/tuya-sensors-read.sh
   ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-chart.py
   ```
6. Cron, every 2 hours:
   ```cron
   0 */2 * * * /home/jeff/tuya-env/bin/python /home/jeff/tuya-sensors/tuya-sensors-record-cloud.py >> /home/jeff/tuya-sensors/record.log 2>&1
   5 */2 * * * /home/jeff/tuya-env/bin/python /home/jeff/tuya-sensors/tuya-sensors-chart.py >> /home/jeff/tuya-sensors/chart.log 2>&1
   ```

## What the cloud actually returns

Temp/humidity sensors return codes like:

```json
{"result": [{"code": "va_temperature", "value": 199},
            {"code": "va_humidity", "value": 56},
            {"code": "battery_percentage", "value": 100}], "success": true}
```

`va_temperature` is in tenths of a degree (199 = 19.9 °C).
Do **not** match any code containing "temp" — `temp_sensitivity`
(value 10) comes last in the list and will overwrite the real reading
with 10.0 °C. The cloud recorder matches exact codes only.

Door sensors return `doorcontact_state` (true/false) and
`battery_state` ("high"/"low" — a string, not a percentage).
Whether `true` means physically open or closed is not yet calibrated
for these sensors — check it against the actual door before relying
on it in the chart.

## Caveats

- The free Tuya IoT trial allows only a limited number of Cloud API
  calls. 6 devices × 12 polls/day = 72 status calls/day, plus a token
  call per run. If Tuya starts rejecting calls, poll less often.
- Never commit `devices.json`, `tinytuya.json`, `sensors.db`,
  `sensor-log.csv` or `*.log` — they contain device keys and API
  credentials. See `.gitignore`.
