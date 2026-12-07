#!/bin/bash
# tuya-sensors-read.sh
# Read the Tuya sensor readings out of the SQLite database
# (~/tuya-sensors/sensors.db, table readings) on the Pi 5.
#
# Usage:
#   bash tuya-sensors-read.sh                  # latest reading per device + last 20 rows
#   bash tuya-sensors-read.sh --last 50        # last 50 rows
#   bash tuya-sensors-read.sh --device door    # only devices matching "door"
#   bash tuya-sensors-read.sh --since 2026-12-07
#   bash tuya-sensors-read.sh --csv            # export all readings to sensor-log.csv
#   bash tuya-sensors-read.sh --csv out.csv    # export to a named CSV file
#
# The CSV export is the same columns as the database:
#   id, timestamp, device, device_id, temp_c, humidity_pct,
#   battery_pct, door_open, raw_dps, error
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB="${TUYA_SENSORS_DB:-$SCRIPT_DIR/sensors.db}"
# Also look in the usual place if the script lives elsewhere.
if [ ! -f "$DB" ] && [ -f "$HOME/tuya-sensors/sensors.db" ]; then
  DB="$HOME/tuya-sensors/sensors.db"
fi

LAST=20
DEVICE=""
SINCE=""
CSV_FILE=""

while [ $# -gt 0 ]; do
  case "$1" in
    --last)   LAST="$2"; shift 2 ;;
    --device) DEVICE="$2"; shift 2 ;;
    --since)  SINCE="$2"; shift 2 ;;
    --csv)
      if [ $# -gt 1 ] && [[ "$2" != --* ]]; then
        CSV_FILE="$2"; shift 2
      else
        CSV_FILE="$SCRIPT_DIR/sensor-log.csv"; shift 1
      fi
      ;;
    -h|--help)
      sed -n '2,15p' "${BASH_SOURCE[0]}"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

if [ ! -f "$DB" ]; then
  echo "ERROR: database not found: $DB" >&2
  echo "Run the recorder first: bash $SCRIPT_DIR/tuya-sensors-record.sh" >&2
  exit 1
fi

# Build the WHERE clause from --device / --since.
WHERE="1=1"
if [ -n "$DEVICE" ]; then
  # Escape single quotes for SQLite.
  SAFE_DEVICE="${DEVICE//\'/\'\'}"
  WHERE="$WHERE AND device LIKE '%$SAFE_DEVICE%'"
fi
if [ -n "$SINCE" ]; then
  SAFE_SINCE="${SINCE//\'/\'\'}"
  WHERE="$WHERE AND timestamp >= '$SAFE_SINCE'"
fi

if [ -n "$CSV_FILE" ]; then
  echo "Exporting readings to $CSV_FILE ..."
  if command -v sqlite3 >/dev/null 2>&1; then
    sqlite3 -header -csv "$DB" \
      "SELECT * FROM readings WHERE $WHERE ORDER BY timestamp, id;" \
      > "$CSV_FILE"
  else
    python3 - "$DB" "$CSV_FILE" "$WHERE" <<'PYEOF'
import csv, sqlite3, sys
db, out, where = sys.argv[1], sys.argv[2], sys.argv[3]
con = sqlite3.connect(db)
rows = con.execute(f"SELECT * FROM readings WHERE {where} ORDER BY timestamp, id").fetchall()
cols = [d[0] for d in con.execute("SELECT * FROM readings LIMIT 0").description]
with open(out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(cols)
    w.writerows(rows)
print(f"Wrote {len(rows)} row(s) to {out}")
PYEOF
  fi
  echo "Done. First lines:"
  head -n 5 "$CSV_FILE"
  exit 0
fi

echo "Database: $DB"
echo ""
echo "== Latest reading per device =="
if command -v sqlite3 >/dev/null 2>&1; then
  sqlite3 -header -column "$DB" \
    "SELECT device, MAX(timestamp) AS last_seen, temp_c, humidity_pct, battery_pct, door_open, error
     FROM readings WHERE $WHERE GROUP BY device ORDER BY device;"
  echo ""
  echo "== Last $LAST rows =="
  sqlite3 -header -column "$DB" \
    "SELECT timestamp, device, temp_c, humidity_pct, battery_pct, door_open, error
     FROM readings WHERE $WHERE ORDER BY timestamp DESC, id DESC LIMIT $LAST;"
else
  python3 - "$DB" "$WHERE" "$LAST" <<'PYEOF'
import sqlite3, sys
db, where, last = sys.argv[1], sys.argv[2], int(sys.argv[3])
con = sqlite3.connect(db)
print("== Latest reading per device ==")
for r in con.execute(
    f"SELECT device, MAX(timestamp), temp_c, humidity_pct, battery_pct, door_open, error "
    f"FROM readings WHERE {where} GROUP BY device ORDER BY device"):
    print(r)
print()
print(f"== Last {last} rows ==")
for r in con.execute(
    f"SELECT timestamp, device, temp_c, humidity_pct, battery_pct, door_open, error "
    f"FROM readings WHERE {where} ORDER BY timestamp DESC, id DESC LIMIT {last}"):
    print(r)
PYEOF
fi
