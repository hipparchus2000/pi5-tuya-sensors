#!/bin/bash
# install-tinytuya-pi5.sh
# Install tinytuya on the Raspberry Pi 5 and set up the sensor recorder.
# Run on the Pi 5, from your home directory:
#   chmod +x install-tinytuya-pi5.sh
#   ./install-tinytuya-pi5.sh
# Then follow the steps it prints: run the wizard to get local keys,
# copy tuya-sensors-record.sh into place, test it once, then add the cron job.
set -e
cd "$HOME"

echo "== 1. System packages =="
sudo apt update
sudo apt install -y python3 python3-venv python3-pip

echo "== 2. Virtual environment =="
if [ ! -d "$HOME/tuya-env" ]; then
  python3 -m venv "$HOME/tuya-env"
fi
"$HOME/tuya-env/bin/pip" install --upgrade pip

echo "== 3. tinytuya =="
# If the cryptography build fails asking for Rust, use the fallback below
# instead (tinytuya works with pycryptodome):
#   "$HOME/tuya-env/bin/pip" install --no-deps tinytuya
#   "$HOME/tuya-env/bin/pip" install requests colorama pycryptodome
if ! "$HOME/tuya-env/bin/pip" install tinytuya; then
  echo "tinytuya install failed - trying the no-deps fallback"
  "$HOME/tuya-env/bin/pip" install --no-deps tinytuya
  "$HOME/tuya-env/bin/pip" install requests colorama pycryptodome
fi

echo "== 4. Folders =="
mkdir -p "$HOME/tuya-sensors"
# The recorder script goes here. Copy it from this machine first, e.g.:
#   cp tuya-sensors-record.sh ~/tuya-sensors/
# or re-download it from where Muse saved it.

echo "== 5. Get device IDs and local keys (wizard) =="
echo "You need a Tuya IoT Platform cloud project first (iot.tuya.com):"
echo "  - Create a project, pick the same data centre as your account"
echo "    (eu = apigw.tuyaeu.com for a UK account)."
echo "  - Devices -> Link App Account, scan the QR code in Smart Life."
echo "  - Copy the Access ID and Access Secret from the Overview tab."
echo ""
echo "Then run:"
echo "  ~/tuya-env/bin/python -m tinytuya wizard"
echo "It asks for the Access ID, secret, a device ID and the region (eu),"
echo "and writes devices.json with a local key for every device."
echo "Copy that file to ~/tuya-sensors/devices.json"
echo ""
echo "Optional, to see what is on the LAN right now:"
echo "  ~/tuya-env/bin/python -m tinytuya scan"
echo ""
echo "== 6. Test the recorder =="
echo "  bash ~/tuya-sensors/tuya-sensors-record.sh"
echo "  sqlite3 ~/tuya-sensors/sensors.db \"SELECT * FROM readings;\""
echo ""
echo "== 7. Record every 2 hours (cron) =="
echo "Run: crontab -e"
echo "Add this line (records at 00:00, 02:00, 04:00, ...):"
echo "  0 */2 * * * bash $HOME/tuya-sensors/tuya-sensors-record.sh >> $HOME/tuya-sensors/record.log 2>&1"
echo ""
echo "Done. No pairing is needed - the sensors are already on your Wi-Fi"
echo "and in Smart Life; the Pi just needs the device ID + local key."
