#!/usr/bin/env python3
# tuya-sensors-chart.py
# Chart Tuya sensor readings from the SQLite DB (or a CSV export).
#
# No extra packages needed - it makes a standalone HTML chart
# (Chart.js from a CDN) you can open in any browser.
#
# Usage on the Pi 5:
#   cp tuya-sensors-chart.py ~/tuya-sensors/
#   ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-chart.py
#   # then open ~/tuya-sensors/sensors-chart.html in a browser
#   # or:  python3 -m http.server 8000 --directory ~/tuya-sensors
#   #      then http://<pi-ip>:8000/sensors-chart.html
#
# Views: the chart embeds ALL readings, with buttons in the page to
# switch between Last week / Last month / Last year / All time.
# No need to regenerate to change view - it filters in the browser.
#
# Ad hoc view, e.g. a week from two years ago - make a separate
# chart file for just that window:
#   ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-chart.py \
#       --since 2028-12-01 --until 2028-12-08
#   # writes ~/tuya-sensors/sensors-chart-2028-12-01-to-2028-12-08.html
#   ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-chart.py \
#       --since 2028-12-01 --until 2028-12-08 sensor-log.csv
#
# With a CSV file instead of the DB:
#   ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-chart.py sensor-log.csv
#
# CSV: use the read script first:
#   bash ~/tuya-sensors/tuya-sensors-read.sh --csv ~/tuya-sensors/sensor-log.csv
#
# Cron (after the recorder, 5 minutes past every 2 hours):
#   5 */2 * * * /home/jeff/tuya-env/bin/python /home/jeff/tuya-sensors/tuya-sensors-chart.py >> /home/jeff/tuya-sensors/chart.log 2>&1
import argparse
import csv
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime

HOME = os.path.expanduser("~")
BASE = os.path.join(HOME, "tuya-sensors")
DB_FILE = os.path.join(BASE, "sensors.db")


def read_db():
    rows = []
    if not os.path.exists(DB_FILE):
        return rows
    con = sqlite3.connect(DB_FILE)
    con.row_factory = sqlite3.Row
    try:
        cur = con.execute(
            "SELECT timestamp, device, temp_c, humidity_pct, "
            "battery_pct, door_open, raw_dps FROM readings ORDER BY timestamp")
        for r in cur:
            rows.append(dict(r))
    finally:
        con.close()
    return rows


def read_csv(path):
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            def fl(k):
                v = r.get(k)
                return float(v) if v not in (None, "", "None") else None
            door = r.get("door_open")
            rows.append({
                "timestamp": r.get("timestamp"),
                "device": r.get("device"),
                "temp_c": fl("temp_c"),
                "humidity_pct": fl("humidity_pct"),
                "battery_pct": fl("battery_pct"),
                "door_open": int(float(door)) if door not in (None, "", "None") else None,
                "raw_dps": r.get("raw_dps") or "",
            })
    rows.sort(key=lambda x: x["timestamp"] or "")
    return rows


def main():
    ap = argparse.ArgumentParser(description="Chart Tuya sensor readings")
    ap.add_argument("csv", nargs="?", help="CSV file instead of sensors.db")
    ap.add_argument("--since", help="ad hoc start, YYYY-MM-DD")
    ap.add_argument("--until", help="ad hoc end, YYYY-MM-DD (exclusive)")
    args = ap.parse_args()

    if args.csv:
        rows = read_csv(args.csv)
        source = args.csv
    else:
        rows = read_db()
        source = DB_FILE
    if not rows:
        print(f"No readings found in {source}.")
        print("Run the cloud recorder first:")
        print("  ~/tuya-env/bin/python ~/tuya-sensors/tuya-sensors-record-cloud.py")
        sys.exit(1)

    # Ad hoc window: filter rows, and name the output file for it.
    out_name = "sensors-chart.html"
    title_suffix = ""
    if args.since or args.until:
        def in_window(ts):
            d = (ts or "")[:10]
            if args.since and d < args.since:
                return False
            if args.until and d >= args.until:
                return False
            return True
        rows = [r for r in rows if in_window(r.get("timestamp"))]
        if not rows:
            print(f"No readings between {args.since or '...'} "
                  f"and {args.until or '...'}.")
            sys.exit(1)
        out_name = (f"sensors-chart-{args.since or 'start'}-to-"
                    f"{args.until or 'end'}.html")
        title_suffix = f" — {args.since or ''} to {args.until or ''}"
    out_file = os.path.join(BASE, out_name)

    by_device = defaultdict(list)
    for r in rows:
        by_device[r["device"]].append(r)

    times = sorted({r["timestamp"] for r in rows if r.get("timestamp")})

    palette = ["#2563eb", "#dc2626", "#059669", "#d97706",
               "#7c3aed", "#db2777", "#0891b2", "#65a30d"]

    def series(field):
        out = []
        for i, (dev, rs) in enumerate(sorted(by_device.items())):
            by_time = {r["timestamp"]: r[field] for r in rs}
            out.append({
                "label": dev,
                "borderColor": palette[i % len(palette)],
                "backgroundColor": palette[i % len(palette)],
                "fill": False,
                "spanGaps": True,
                "pointRadius": 3,
                "data": [by_time.get(t) for t in times],
            })
        return out

    door_events = [
        {"t": r["timestamp"], "device": r["device"]}
        for r in rows if r.get("door_open") == 1
    ]

    data = {
        "times": times,
        "temp": series("temp_c"),
        "hum": series("humidity_pct"),
        "door_events": door_events,
        "n_rows": len(rows),
        "n_devices": len(by_device),
        "first": times[0],
        "last": times[-1],
    }

    html = """<!DOCTYPE html>
<html><head><meta charset="utf-8">
<title>Tuya SensorsTITLE_SUFFIX</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<style>
body{font-family:system-ui,sans-serif;margin:24px;max-width:1100px}
h1{font-size:22px;margin-bottom:4px}
p{color:#555;margin-top:0}
canvas{margin:24px 0 8px}
button{font:inherit;padding:6px 12px;margin:0 6px 12px 0;cursor:pointer}
button.active{background:#2563eb;color:#fff;border-color:#2563eb}
</style></head><body>
<h1>Tuya Sensors</h1>
<p id="meta"></p>
<div id="views">
<button data-days="7" class="active">Last week</button>
<button data-days="30">Last month</button>
<button data-days="365">Last year</button>
<button data-days="0">All time</button>
</div>
<h2>Temperature (&deg;C)</h2>
<canvas id="temp" height="120"></canvas>
<h2>Humidity (%)</h2>
<canvas id="hum" height="120"></canvas>
<h2>Door open events</h2>
<ul id="doors"></ul>
<script>
const D = DATA_JSON;
const IS_ADHOC = ADHOC_FLAG;
document.getElementById('meta').textContent =
  D.n_rows + ' readings, ' + D.n_devices + ' devices, ' +
  D.first + ' to ' + D.last;
let tempChart, humChart;
function makeChart(id, datasets, label){
  return new Chart(document.getElementById(id), {
    type:'line',
    data:{labels:D.times, datasets:datasets},
    options:{responsive:true,
      scales:{x:{ticks:{maxTicksLimit:12}},
              y:{title:{display:true, text:label}}},
      plugins:{legend:{position:'bottom'}}}
  });
}
function showRange(days){
  // days=0 means all time; otherwise keep only times within that
  // many days of the latest reading.
  const last = new Date(D.last).getTime();
  const cutoff = days ? last - days*24*3600*1000 : -Infinity;
  const idx = D.times.map((t,i) => new Date(t).getTime() >= cutoff ? i : -1)
                     .filter(i => i >= 0);
  const labels = idx.map(i => D.times[i]);
  const filter = ds => ds.map(d => ({...d, data: idx.map(i => d.data[i])}));
  tempChart.data.labels = labels;
  tempChart.data.datasets = filter(D.temp);
  tempChart.update();
  humChart.data.labels = labels;
  humChart.data.datasets = filter(D.hum);
  humChart.update();
  const ul = document.getElementById('doors');
  const evs = D.door_events.filter(e => new Date(e.t).getTime() >= cutoff);
  ul.innerHTML = evs.length ? '' : '<li>No door-open readings in this period.</li>';
  evs.forEach(e => {
    const li = document.createElement('li');
    li.textContent = e.t + ' — ' + e.device + ' open';
    ul.appendChild(li);
  });
  document.querySelectorAll('#views button').forEach(b =>
    b.classList.toggle('active', Number(b.dataset.days) === days));
}
tempChart = makeChart('temp', D.temp, '°C');
humChart = makeChart('hum', D.hum, '%');
if (IS_ADHOC) {
  // Ad hoc chart: show the whole window it was built for, hide the
  // range buttons (they would only narrow an already-narrow window).
  document.getElementById('views').style.display = 'none';
  showRange(0);
} else {
  showRange(7);
}
document.querySelectorAll('#views button').forEach(b =>
  b.addEventListener('click', () => showRange(Number(b.dataset.days))));
</script>
</body></html>
""".replace("DATA_JSON", json.dumps(data)) \
   .replace("TITLE_SUFFIX", title_suffix) \
   .replace("ADHOC_FLAG", "true" if (args.since or args.until) else "false")

    with open(out_file, "w") as f:
        f.write(html)
    print(f"{len(rows)} readings, {len(by_device)} device(s), "
          f"{times[0]} to {times[-1]}")
    print(f"Chart written to {out_file}")
    print("Open it in a browser, or serve it with:")
    print(f"  python3 -m http.server 8000 --directory {BASE}")
    if len(times) < 3:
        print("Note: only %d time point(s) so far - the lines will be "
              "dots until a few 2-hourly readings have built up." % len(times))


if __name__ == "__main__":
    main()
