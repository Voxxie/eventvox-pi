#!/bin/bash
# Proef op een nagebootste pc (QEMU x86-64, met KVM als dat er is): een kale Debian 13 (generic cloud image), installeren,
# bijwerken naar deze checkout, herstart, en dan controleren of de kiosk echt draait:
#   - installeren: de nieuwste release als die al een pc kan (PC_TEST_BASE=auto, standaard), anders deze checkout;
#     PC_TEST_BASE=checkout of release dwingt een van beide af;
#   - bijwerken: update.sh (zoals "EventVOX-Pi bijwerken" vanuit EventVOX) haalt een pakket van deze checkout als versie
#     99.0.0, via een eigen update.json; na de herstart moet die versie draaien (elke oude versie werkt rechtstreeks bij);
#   - Chromium opent het adres met het serienummer uit het BIOS (QEMU -smbios, zoals een Dell OptiPlex);
#   - de agent zet window.WebKiosk in de pagina, met dat serienummer en het model "Dell Inc. OptiPlex 3060";
#   - de naam van de pc is eventvox-<laatste 8 tekens>, automatisch inloggen + labwc + Chromium staan op het scherm.
# De pagina is een eigen testpagina (http://10.0.2.2:8099/scanterminal/, op deze machine): die stuurt wat WebKiosk geeft
# terug. Schermafbeelding (screen.png), seriële console (serial.log) en het verslag (report.json) komen in <uitvoermap>.
#   image/pc-test.sh [uitvoermap]
# Nodig: qemu-system-x86_64, qemu-img, genisoimage, curl, python3 (en internet: Debian-image en apt in de pc).
# Wat dit niet test: echte hardware (geluid, wifi, NFC-lezer, een echt BIOS); dat blijft op een echte pc.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(mkdir -p "${1:-pc-test-out}" && cd "${1:-pc-test-out}" && pwd)"
W="$(mktemp -d)"
TIMEOUT_S="${PC_TEST_TIMEOUT:-2700}"
IMAGE_URL="${DEBIAN_IMAGE:-https://cloud.debian.org/images/cloud/trixie/latest/debian-13-generic-amd64.qcow2}"
PORT=8099
SERIAL=EVXPC7Q2K9
QEMU_PID=""
SERVER_PID=""
cleanup() {
  [ -n "$QEMU_PID" ] && kill "$QEMU_PID" 2>/dev/null
  [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null
  [ -n "${PC_TEST_KEEP:-}" ] && cp -r "$W" "$PC_TEST_KEEP"; rm -rf "$W"
}
trap cleanup EXIT
fail() {
  echo "FOUT: $*" >&2
  shot
  if [ -f "$OUT/serial.log" ]; then
    echo "--- laatste regels van de seriële console:" >&2
    tail -n 80 "$OUT/serial.log" >&2
  fi
  exit 1
}
shot() {
  [ -S "$W/monitor" ] || return 0
  python3 - "$W/monitor" "$OUT/screen.png" <<'PY' || true
import socket, sys, time
s = socket.socket(socket.AF_UNIX)
s.connect(sys.argv[1])
s.sendall(('screendump %s -f png\n' % sys.argv[2]).encode())
time.sleep(2)
s.close()
PY
  [ -s "$OUT/screen.png" ] && echo "    schermafbeelding: $OUT/screen.png"
}

echo "==> Debian 13 downloaden"
curl -fsSL -o "$W/base.qcow2" "$IMAGE_URL" || fail "Debian-image niet te downloaden ($IMAGE_URL)"
qemu-img create -q -f qcow2 -F qcow2 -b "$W/base.qcow2" "$W/disk.qcow2" 10G || fail "schijf maken"

echo "==> Testpagina op poort $PORT (in de pc: http://10.0.2.2:$PORT/scanterminal/)"
cat > "$W/server.py" <<'PY'
import http.server, json, sys
OUT = sys.argv[2]
PAGE = b'''<!doctype html><meta charset="utf-8"><title>EventVOX-Pi pc-test</title>
<body style="margin:0;background:#0b3d5c;color:#fff;font:32px sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;text-align:center">
<div><div style="font-size:56px;font-weight:bold">EventVOX-Pi op een pc</div><div id="s" style="margin-top:24px">wacht op WebKiosk...</div></div>
<script>
function send() {
  if (!window.WebKiosk || !WebKiosk.getSerial()) { setTimeout(send, 1000); return; }
  var r = { url: location.href, serial: WebKiosk.getSerial(), info: JSON.parse(WebKiosk.getDeviceInfo()),
            status: JSON.parse(WebKiosk.getStatus()), network: JSON.parse(WebKiosk.getNetwork() || 'null') };
  document.getElementById('s').textContent = r.serial + ' - ' + (r.info.model || '?');
  fetch('/report', { method: 'POST', body: JSON.stringify(r) });
  setTimeout(send, 10000);
}
send();
</script>'''
SERVE = sys.argv[3]
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        # Het pakket voor het bijwerken (update.sh in de pc)
        if self.path in ('/update.json', '/kit.tar.gz'):
            data = open(SERVE + self.path, 'rb').read()
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(PAGE)
        with open(OUT + '/requests.log', 'a') as f:
            f.write(self.path + '\n')
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        with open(OUT + '/report.json', 'wb') as f:
            f.write(body)
        self.send_response(204)
        self.end_headers()
    def log_message(self, *a):
        pass
http.server.ThreadingHTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()
PY
mkdir -p "$W/serve"
python3 "$W/server.py" "$PORT" "$OUT" "$W/serve" &
SERVER_PID=$!

echo "==> Het nieuwe pakket: deze checkout als 99.0.0 (zoals release.yml het maakt), met update.json"
mkdir -p "$W/pkg/eventvox-pi" "$W/seed"
cp -r "$ROOT/install.sh" "$ROOT/pi" "$W/pkg/eventvox-pi/"
echo 99.0.0 > "$W/pkg/eventvox-pi/pi/VERSION"
echo 990000 > "$W/pkg/eventvox-pi/pi/VERSION_CODE"
tar --exclude='__pycache__' -czf "$W/serve/kit.tar.gz" -C "$W/pkg" eventvox-pi
python3 - "$W/serve/kit.tar.gz" "$PORT" > "$W/serve/update.json" <<'PY'
import hashlib, json, sys
sha = hashlib.sha256(open(sys.argv[1], 'rb').read()).hexdigest()
print(json.dumps({'versionCode': 990000, 'versionName': '99.0.0', 'url': 'http://10.0.2.2:%s/kit.tar.gz' % sys.argv[2],
                  'sha256': sha, 'notes': 'pc-test'}))
PY

echo "==> De basis om te installeren"
BASE_MODE="${PC_TEST_BASE:-auto}"
BASE=""
if [ "$BASE_MODE" != checkout ]; then
  # De nieuwste release, als die al een pc kan (pi/identity.sh in het pakket); anders deze checkout
  if curl -fsSL -o "$W/latest.json" https://github.com/Voxxie/eventvox-pi/releases/latest/download/update.json \
      && curl -fsSL -o "$W/latest.tar.gz" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["url"])' "$W/latest.json")" \
      && tar -tzf "$W/latest.tar.gz" > "$W/latest.list" && grep -qx 'eventvox-pi/pi/identity.sh' "$W/latest.list"; then
    cp "$W/latest.tar.gz" "$W/seed/base.tar.gz"
    BASE="release $(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["versionName"])' "$W/latest.json")"
  elif [ "$BASE_MODE" = release ]; then
    fail "de nieuwste release is niet te downloaden of kan nog geen pc"
  fi
fi
if [ -z "$BASE" ]; then
  # deze checkout met zijn eigen versie (0.0.0-dev), niet als 99.0.0
  rm -rf "$W/basepkg" && mkdir -p "$W/basepkg/eventvox-pi" && cp -r "$ROOT/install.sh" "$ROOT/pi" "$W/basepkg/eventvox-pi/"
  tar --exclude='__pycache__' -czf "$W/seed/base.tar.gz" -C "$W/basepkg" eventvox-pi
  BASE="deze checkout (de nieuwste release kan nog geen pc)"
  [ "$BASE_MODE" = checkout ] && BASE="deze checkout"
fi
echo "    installeren: $BASE; bijwerken naar: deze checkout als 99.0.0"

# Wat de pc doet (vanaf de seed-ISO): installeren, bijwerken, herstarten. Elke stap meldt zich op de seriële console.
sed "s/@PORT@/$PORT/g" > "$W/seed/guest.sh" <<'GUEST'
#!/bin/bash
mark() { echo "=== EVX-PC-TEST $*" > /dev/ttyS0; }
# De laatste regels van een logboek naar de console, herkenbaar tussen de meldingen van systemd
dump() { tail -n 60 "$1" | while IFS= read -r l; do echo "EVX-LOG: $l"; done > /dev/ttyS0; }
mkdir -p /root/base
tar -xzf /mnt/seed/base.tar.gz -C /root/base
mark "install.sh begint ($(cat /root/base/eventvox-pi/pi/VERSION 2>/dev/null || echo 0.0.0-dev))"
if URL="http://10.0.2.2:@PORT@/scanterminal/?serial={serial}" bash -x /root/base/eventvox-pi/install.sh > /root/install.log 2>&1; then
  mark "install.sh klaar"
else
  dump /root/install.log
  mark "install.sh MISLUKT"
  exit 1
fi
echo 'PAGE_MATCH=^http://10\.0\.2\.2:@PORT@/scanterminal' >> /etc/eventvox-pi/config
# Bijwerken zoals "EventVOX-Pi bijwerken" vanuit EventVOX, met een eigen update.json (UPDATE_INDEX in de config)
echo 'UPDATE_INDEX=http://10.0.2.2:@PORT@/update.json' >> /etc/eventvox-pi/config
mark "bijwerken begint"
bash -x /opt/eventvox-pi/update.sh app > /root/update.log 2>&1
RESULT="$(python3 -c 'import json; print(json.load(open("/var/lib/eventvox-pi/update-result.json"))["result"])' 2>/dev/null)"
echo "=== EVX-PC-TEST bijwerken: $RESULT" > /dev/ttyS0
if [ "$(cat /opt/eventvox-pi/VERSION 2>/dev/null)" = 99.0.0 ]; then
  mark "bijwerken klaar"
else
  dump /root/update.log
  mark "bijwerken MISLUKT"
  exit 1
fi
systemctl enable evx-pc-test-report.service
sync
systemctl reboot
GUEST

echo "==> Inrichting via cloud-init: gebruiker kiosk (uid 1000, zoals de Debian-installatie), installeren, bijwerken, herstart"
cat > "$W/seed/meta-data" <<EOF
instance-id: evx-pc-test
local-hostname: debian
EOF
cat > "$W/seed/user-data" <<EOF
#cloud-config
users:
  - name: kiosk
    shell: /bin/bash
    lock_passwd: true
    sudo: ALL=(ALL) NOPASSWD:ALL
write_files:
  - path: /usr/local/sbin/evx-pc-test-report
    permissions: '0755'
    content: |
      #!/bin/bash
      # Na het starten: wat er draait naar de seriële console (de test leest serial.log)
      sleep 120
      {
        echo "=== EVX-PC-TEST naam: \$(hostname)"
        echo "=== EVX-PC-TEST serial: \$(cat /var/lib/eventvox-pi/serial 2>/dev/null)"
        echo "=== EVX-PC-TEST processen:"; ps -eo user,comm | grep -E 'labwc|chrom|python3|seatd|agetty' | sort | uniq -c
        echo "=== EVX-PC-TEST agent:"; journalctl -b --no-pager -q _SYSTEMD_USER_UNIT=eventvox-pi-agent.service | tail -n 20
        echo "=== EVX-PC-TEST labwc/kiosk:"; journalctl -b --no-pager -q _UID=1000 | grep -v eventvox-pi-agent | tail -n 30
        echo "=== EVX-PC-TEST einde"
      } > /dev/ttyS0 2>&1
  - path: /etc/systemd/system/evx-pc-test-report.service
    content: |
      [Unit]
      Description=pc-test: verslag naar de seriële console
      After=multi-user.target
      [Service]
      Type=oneshot
      ExecStart=/usr/local/sbin/evx-pc-test-report
      [Install]
      WantedBy=multi-user.target
runcmd:
  - [ bash, -c, 'mkdir -p /mnt/seed && mount -o ro /dev/sr0 /mnt/seed && bash /mnt/seed/guest.sh' ]
EOF
cp "$W/seed/user-data" "$OUT/user-data.yaml"   # ter controle bij een fout
genisoimage -quiet -o "$W/seed.iso" -V cidata -J -r "$W/seed" || fail "seed-ISO maken"

ACCEL=tcg
[ -w /dev/kvm ] && ACCEL=kvm
echo "==> De pc starten (QEMU, $ACCEL; Dell OptiPlex 3060 met serienummer $SERIAL in het BIOS)"
qemu-system-x86_64 -machine q35,accel="$ACCEL" -cpu max -smp 2 -m 3072 \
  -smbios "type=1,manufacturer=Dell Inc.,product=OptiPlex 3060,serial=$SERIAL" \
  -drive file="$W/disk.qcow2",if=virtio -cdrom "$W/seed.iso" \
  -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
  -device virtio-vga -display none -monitor unix:"$W/monitor",server,nowait \
  -serial file:"$OUT/serial.log" &
QEMU_PID=$!

echo "==> Wachten op het verslag van de pagina (hoogstens $((TIMEOUT_S / 60)) min)"
START=$(date +%s)
LAST=""
while [ ! -s "$OUT/report.json" ]; do
  kill -0 "$QEMU_PID" 2>/dev/null || fail "QEMU is gestopt"
  [ $(( $(date +%s) - START )) -gt "$TIMEOUT_S" ] && fail "geen verslag van de pagina binnen $((TIMEOUT_S / 60)) min"
  NOW="$(grep -aoE '=== EVX-PC-TEST (install.sh|bijwerken) [A-Za-z]+' "$OUT/serial.log" 2>/dev/null | tail -1)"
  [ -n "$NOW" ] && [ "$NOW" != "$LAST" ] && { echo "    $(( ($(date +%s) - START) / 60 )) min: ${NOW#=== EVX-PC-TEST }"; LAST="$NOW"; }
  STEP="$(grep -aoE 'EVX-PC-TEST (install.sh|bijwerken) MISLUKT' "$OUT/serial.log" 2>/dev/null | head -1 | cut -d' ' -f2)"
  if [ -n "$STEP" ]; then
    # De laatste regels van die stap (bash -x), los van de meldingen van systemd op dezelfde console
    echo "--- laatste regels van $STEP:" >&2
    grep -a '^EVX-LOG: ' "$OUT/serial.log" | sed 's/^EVX-LOG: //' | tr -d '\r' >&2
    grep -a '=== EVX-PC-TEST bijwerken: ' "$OUT/serial.log" | tr -d '\r' >&2
    fail "$STEP mislukt"
  fi
  sleep 10
done
echo "    verslag na $(( ($(date +%s) - START) / 60 )) min"
sleep 15
shot
# Het verslag van evx-pc-test-report (2 minuten na het starten) nog even afwachten
for _ in $(seq 1 18); do grep -aq 'EVX-PC-TEST einde' "$OUT/serial.log" && break; sleep 10; done
sed -n '/=== EVX-PC-TEST naam/,/=== EVX-PC-TEST einde/p' "$OUT/serial.log" | tr -d '\r'

echo "==> Controleren"
python3 - "$OUT/report.json" "$SERIAL" "$OUT/serial.log" <<'PY' || fail "controle"
import json, re, sys
r = json.load(open(sys.argv[1]))
serial = sys.argv[2]
log = open(sys.argv[3], 'rb').read().decode('utf-8', 'replace')
problems = []
def check(ok, text):
    print(('ok   ' if ok else 'FOUT ') + text)
    if not ok:
        problems.append(text)
check(r.get('url', '').endswith('?serial=' + serial), 'Chromium opent het adres met het serienummer uit het BIOS (%s)' % r.get('url'))
check(r.get('serial') == serial, 'WebKiosk.getSerial() = %s' % r.get('serial'))
check(r.get('info', {}).get('model') == 'Dell Inc. OptiPlex 3060', 'getDeviceInfo().model = %s' % r.get('info', {}).get('model'))
check(r.get('status', {}).get('app') == 'pi', "getStatus().app = 'pi' (EventVOX-Pi)")
check((r.get('status', {}).get('pi') or {}).get('model') == 'Dell Inc. OptiPlex 3060', 'getStatus().pi.model = het model uit het BIOS')
check('undervoltage' not in (r.get('status', {}).get('pi') or {}), 'geen onderspanning op een pc (alleen een Pi meet dat)')
m = re.search(r'=== EVX-PC-TEST naam: (\S+)', log)
check(bool(m) and m.group(1) == 'eventvox-' + serial.lower()[-8:], 'naam van de pc: %s' % (m.group(1) if m else '?'))
check('install.sh klaar' in log, 'install.sh liep zonder fout')
m = re.search(r'=== EVX-PC-TEST bijwerken: ([^\r\n]*)', log)
check('bijwerken klaar' in log, 'bijwerken met update.sh: %s' % (m.group(1) if m else '?'))
check(r.get('info', {}).get('appVersion') == '99.0.0', 'na de herstart draait de nieuwe versie (appVersion = %s)' % r.get('info', {}).get('appVersion'))
print()
print('Verslag van de pagina:', json.dumps(r, indent=1)[:1500])
sys.exit(1 if problems else 0)
PY
echo "==> Klaar: EventVOX-Pi draait op de nagebootste pc"
