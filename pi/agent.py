#!/usr/bin/env python3
"""
EventVOX-Pi agent: maakt van een Raspberry Pi met Chromium een terminal die EventVOX kan zien en bedienen, net als de
kiosk-app EventVOX-Webkiosk op een Zebra.

Chromium draait met een debugpoort op 127.0.0.1 (kiosk.sh). De agent verbindt daarmee (Chrome DevTools Protocol, een
websocket) en zet in de scanterminal `window.WebKiosk` (bridge.js). De scanterminal geeft daarmee bij elke heartbeat de
staat van de Pi mee (`kiosk_status`: versie, wifi, temperatuur, onderspanning, ...) en geeft opdrachten en instellingen
uit EventVOX door (herladen, browser herstarten, Pi herstarten, bijwerken, Zoek mij). Hij zoekt bonprinters (via USB
en op het lokale netwerk), meldt ze aan EventVOX en print de kassabonnen die de scanterminal ophaalt (print_job,
printer.py).

Alleen de standaardbibliotheek van Python 3, geen extra pakketten. Draait als de kiosk-gebruiker (systemd --user);
herstarten en bijwerken gaan via sudo naar /usr/local/sbin/eventvox-pi-root (alleen die twee opdrachten).

Omgeving (voor tests): EVX_PI_CDP (standaard http://127.0.0.1:9222), EVX_PI_STATE (map met de staat, standaard
/var/lib/eventvox-pi), EVX_PI_HOME (de map met bridge.js, standaard de map van dit script), EVX_PI_DRYRUN=1 (herstarten
en bijwerken alleen in het logboek), EVX_PI_TICK (seconden tussen twee rondes, standaard 5), EVX_PI_PRINTER (de printer,
standaard /dev/usb/lp0; in de tests een bestand), EVX_PI_PRINTER_DIR (waar usblp de printers zet, standaard /dev/usb),
EVX_PI_WAKE_PORT (de poort van de wekker, standaard 8787; 0 = uit), EVX_PI_PRINTER_SCAN (0 = het netwerk niet
afzoeken), EVX_PI_SCAN_HOSTS (adressen om af te zoeken, met komma's; standaard de /24 van de Pi), EVX_PI_SCAN_PORT
(standaard 9100), EVX_PI_SCAN_EVERY en EVX_PI_NET_CHECK (seconden, standaard 0: alleen bij het starten en op verzoek, en 20), EVX_PI_ARP (standaard
/proc/net/arp), EVX_PI_HTTP_PORT (de webpagina van een netwerkprinter, standaard 80).
"""
import base64
import collections
import datetime
import http.server
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import printer

HOME = os.environ.get('EVX_PI_HOME') or os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.environ.get('EVX_PI_STATE', '/var/lib/eventvox-pi')
CDP = os.environ.get('EVX_PI_CDP', 'http://127.0.0.1:9222')
DRYRUN = os.environ.get('EVX_PI_DRYRUN') == '1'
TICK = float(os.environ.get('EVX_PI_TICK', '5'))
# Tests: een bestand waarin regels met NFC-nummers verschijnen (in plaats van een echte lezer), en een nagebootst
# systemctl (of het bijwerken loopt)
NFC_FAKE = os.environ.get('EVX_PI_NFC_FAKE')
SYSTEMCTL = os.environ.get('EVX_PI_SYSTEMCTL') or 'systemctl'
# Zo lang loopt het bijwerken: een eenmalige dienst (Type=oneshot) is "activating" zolang hij bezig is, niet "active"
UPDATE_BUSY = {'active', 'activating', 'reloading', 'deactivating'}
# Raspberry Pi Connect (als de kiosk-gebruiker, geen root nodig). Tests: EVX_PI_RPI_CONNECT = een nagebootst rpi-connect
RPI_CONNECT = os.environ.get('EVX_PI_RPI_CONNECT') or 'rpi-connect'
CONNECT_VERIFY = re.compile(r'https://connect\.raspberrypi\.com/verify/[A-Za-z0-9-]+')
CONNECT_WAIT_S = 15 * 60   # zo lang wacht de agent tot iemand de koppellink goedkeurt
MAINTENANCE_UPDATE = 'De terminal wordt bijgewerkt. Even geduld: hij start daarna vanzelf weer.'
MAINTENANCE_REBOOT = 'De terminal start opnieuw op. Even geduld.'
ROOT_HELPER = '/usr/local/sbin/eventvox-pi-root'
CONFIG = '/etc/eventvox-pi/config'
# Tests: EVX_PI_SYSFS = een nagebootst /sys (DMI, netwerk), EVX_PI_DT_MODEL = een nagebootste device tree
SYSFS = os.environ.get('EVX_PI_SYSFS', '/sys')
DEVICE_TREE_MODEL = os.environ.get('EVX_PI_DT_MODEL', '/proc/device-tree/model')
LOG_LINES = 300
# Alleen op deze pagina's komt window.WebKiosk (de scanterminal, ook op een eigen domein: zie PAGE_MATCH in de config)
DEFAULT_PAGE_MATCH = r'^https://([a-z0-9-]+\.)*eventvox\.nl/scanterminal'
# Instellingen uit EventVOX die een Pi gebruikt; de rest (NFC, trillen, volume, ...) hoort bij de Zebra
SETTINGS = {'update_channel': ('stable', 'beta'), 'auto_update': bool, 'nightly_reload': bool, 'nightly_hour': (0, 23), 'printer_scan': bool}
# Nachtelijk bijwerken staat standaard uit (sinds 0.0.14): bijwerken als iemand het in EventVOX vraagt, of aanzetten
# Met een bonprinter: de kassa wekt de Pi via het lokale netwerk (http://<ip>:8787/wake) na het versturen van een bon,
# zodat de scanterminal hem meteen ophaalt in plaats van bij de volgende ronde (3 s). Alleen een seintje: de bon zelf
# komt altijd via EventVOX, dus wie de wekker aanroept kan niets printen of lezen. Hoogstens een paar keer per seconde.
WAKE_PORT_DEFAULT = 8787
WAKE_MIN_S = 0.3
WOKEN_S = 15          # een bon zo kort na een seintje van de kassa telt als gewekt (logboek)
# Netwerkprinters: alleen met de instelling printer_scan uit EventVOX (standaard uit: op een netwerk van anderen lijkt
# het op een poortscan; PRINTER_SCAN=1 of 0 in de config gaat voor) de /24 van de Pi afzoeken op poort 9100, alleen bij
# het starten (of het aanzetten van de instelling) en op verzoek (opdracht scan_printers uit EventVOX): printers komen er
# zelden bij; de gevonden printers elke 20 s nagaan; een printer die een uur niet bereikbaar was valt weg.
# EVX_PI_SCAN_EVERY > 0: daarnaast elke zoveel seconden (de tests)
SCAN_EVERY_S = float(os.environ.get('EVX_PI_SCAN_EVERY') or 0)
NET_CHECK_S = float(os.environ.get('EVX_PI_NET_CHECK') or 20)
NET_FORGET_S = 3600
MAX_PRINTERS = 16
NOT_RECEIPT_S = float(os.environ.get('EVX_PI_NOT_RECEIPT') or 3600)   # geen bonprinter: een uur niet opnieuw vragen
PRINTER_DIR = os.environ.get('EVX_PI_PRINTER_DIR', '/dev/usb')
ARP = os.environ.get('EVX_PI_ARP', '/proc/net/arp')
HTTP_PORT = int(os.environ.get('EVX_PI_HTTP_PORT') or 80)   # de webpagina van een netwerkprinter (tests: een andere poort)
LAN_NETS = [ipaddress.IPv4Network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')]   # RFC 1918
DEFAULTS = {'update_channel': 'stable', 'auto_update': False, 'nightly_reload': True, 'nightly_hour': 4, 'printer_scan': False}


def seconds_nl(v):
    """1.25 -> '1,3' (seconden in het logboek)"""
    return f'{v:.1f}'.replace('.', ',')


class PrintProblem(Exception):
    """Een bon die niet geprint is, met een tekst voor de kassa (Papier op, Geen printer aangesloten, ...)"""


class BadJob(PrintProblem):
    """Een opdracht die niet klopt (geen bon): geen probleem van de printer, dus niet bij de printer gemeld"""


# De schermafbeelding van een bon (PNG, base64) naar 1 bit per punt: zwart is donkerder dan de helft, w punten breed
# (rechts afgesneden of wit aangevuld), h regels; als base64
# createImageBitmap en niet img.decode(): het tabblad staat op de achtergrond en is in de kiosk dus verborgen, en daar
# wacht decode() op een beeld dat Chromium nooit tekent (0.0.28 en 0.0.29: "Runtime.evaluate: geen antwoord")
# Wat het tabblad van de bon niet mag ophalen: alles behalve data:-adressen (die zitten in de bon zelf, zoals het logo)
BLOCKED_URLS = ['http:*', 'https:*', 'ws:*', 'wss:*', 'ftp:*', 'file:*', 'blob:*', 'filesystem:*', 'chrome:*',
                'chrome-extension:*', 'devtools:*']

TO_BITS = '''(async function (png, w, h) {
  var raw = atob(png), bytes = new Uint8Array(raw.length);
  for (var j = 0; j < raw.length; j++) bytes[j] = raw.charCodeAt(j);
  var img = await createImageBitmap(new Blob([bytes], { type: 'image/png' }));
  var c = document.createElement('canvas');
  c.width = w; c.height = h;
  var g = c.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, w, h);
  g.drawImage(img, 0, 0);
  var d = g.getImageData(0, 0, w, h).data, bpr = w >> 3, out = new Uint8Array(bpr * h);
  for (var y = 0; y < h; y++) for (var x = 0; x < w; x++) {
    var i = (y * w + x) * 4;
    if (d[i] * 299 + d[i + 1] * 587 + d[i + 2] * 114 < 128000) out[y * bpr + (x >> 3)] |= 0x80 >> (x & 7);
  }
  var s = '';
  for (var k = 0; k < out.length; k += 8192) s += String.fromCharCode.apply(null, out.subarray(k, k + 8192));
  return btoa(s);
})'''


# ---------- opslag ----------

def path(name):
    return os.path.join(STATE_DIR, name)


def read_json(name, default):
    try:
        with open(path(name), encoding='utf-8') as f:
            value = json.load(f)
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json(name, value):
    tmp = path(name) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(value, f)
    os.replace(tmp, path(name))


def read_text(file, default=''):
    try:
        with open(file, encoding='utf-8', errors='replace') as f:
            return f.read().strip()
    except OSError:
        return default


class Log:
    """Het logboek op de Pi (laatste LOG_LINES regels), voor Diagnose in EventVOX. Nooit wachtwoorden of tokens."""
    def __init__(self):
        self.lines = collections.deque(read_text(path('log.txt')).splitlines()[-LOG_LINES:], maxlen=LOG_LINES)
        self.lock = threading.Lock()

    def add(self, text):
        line = datetime.datetime.now().strftime('%d-%m %H:%M:%S') + ' ' + text
        print(line, flush=True)
        with self.lock:
            self.lines.append(line)
            try:
                with open(path('log.txt'), 'w', encoding='utf-8') as f:
                    f.write('\n'.join(self.lines) + '\n')
            except OSError:
                pass

    def text(self):
        with self.lock:
            return '\n'.join(self.lines)


# ---------- websocket (alleen wat het DevTools-protocol nodig heeft: tekst, ping, close) ----------

class WebSocket:
    def __init__(self, url, timeout=10):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (f'GET {u.path or "/"}{"?" + u.query if u.query else ""} HTTP/1.1\r\nHost: {u.hostname}:{u.port or 80}\r\n'
                   f'Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n')
        self.sock.sendall(request.encode())
        head = b''
        while b'\r\n\r\n' not in head:
            chunk = self.sock.recv(1)
            if not chunk:
                raise ConnectionError('websocket: geen antwoord')
            head += chunk
        if b' 101 ' not in head.split(b'\r\n', 1)[0]:
            raise ConnectionError('websocket: ' + head.split(b'\r\n', 1)[0].decode(errors='replace'))
        self.sock.settimeout(None)
        self.send_lock = threading.Lock()

    def _exact(self, n):
        data = b''
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError('websocket gesloten')
            data += chunk
        return data

    def _frame(self, opcode, payload):
        header = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack('>H', n)
        else:
            header += bytes([0x80 | 127]) + struct.pack('>Q', n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self.send_lock:
            self.sock.sendall(header + mask + masked)

    def send(self, text):
        self._frame(1, text.encode())

    def recv(self):
        """De volgende tekst; pings worden beantwoord. ConnectionError als de verbinding weg is."""
        message = b''
        while True:
            b1, b2 = self._exact(2)
            opcode, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack('>H', self._exact(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self._exact(8))[0]
            mask = self._exact(4) if b2 & 0x80 else None
            payload = self._exact(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 8:
                raise ConnectionError('websocket gesloten')
            if opcode == 9:
                self._frame(10, payload)
                continue
            if opcode in (0, 1, 2):
                message += payload
                if b1 & 0x80:
                    return message.decode(errors='replace')

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class Session:
    """Eén DevTools-verbinding (een pagina of de browser): call() wacht op het antwoord, events gaan naar on_event"""
    def __init__(self, url, on_event=None):
        self.ws = WebSocket(url)
        self.next_id = 0
        self.waiting = {}
        self.lock = threading.Lock()
        self.on_event = on_event
        self.alive = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while True:
                msg = json.loads(self.ws.recv())
                if 'id' in msg:
                    slot = self.waiting.pop(msg['id'], None)
                    if slot:
                        slot[1].append(msg)
                        slot[0].set()
                elif self.on_event:
                    # In een eigen thread: een opdracht roept zelf call() aan, en het antwoord komt via deze lezer
                    threading.Thread(target=self._event, args=(msg.get('method'), msg.get('params') or {}), daemon=True).start()
        except (ConnectionError, OSError, ValueError):
            pass
        self.alive = False
        for slot in list(self.waiting.values()):
            slot[0].set()

    def _event(self, method, params):
        try:
            self.on_event(method, params)
        except Exception as e:  # een fout in een opdracht mag de verbinding niet breken
            print('event:', e, file=sys.stderr, flush=True)

    def call(self, method, params=None, timeout=10):
        with self.lock:
            self.next_id += 1
            i = self.next_id
        slot = (threading.Event(), [])
        self.waiting[i] = slot
        self.ws.send(json.dumps({'id': i, 'method': method, 'params': params or {}}))
        if not slot[0].wait(timeout) or not slot[1]:
            self.waiting.pop(i, None)
            raise ConnectionError(method + ': geen antwoord')
        if 'error' in slot[1][0]:
            raise RuntimeError(method + ': ' + str(slot[1][0]['error'].get('message')))
        return slot[1][0].get('result', {})

    def close(self):
        self.alive = False
        self.ws.close()


# ---------- de Pi zelf ----------

def config():
    """/etc/eventvox-pi/config (KEY=waarde, door install.sh geschreven)"""
    out = {}
    for line in read_text(CONFIG).splitlines():
        m = re.match(r'^\s*([A-Z_]+)=(.*)$', line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"\'')
    return out


def serial():
    """Raspberry Pi: uit /proc/cpuinfo. Pc: door eventvox-pi-identity (als root, uit het BIOS) in state/serial gezet"""
    m = re.search(r'^Serial\s*:\s*0*([0-9a-fA-F]+)', read_text('/proc/cpuinfo'), re.M)
    if m:
        return m.group(1)
    return read_text(os.path.join(STATE_DIR, 'serial')) or socket.gethostname()


def wlan():
    """De wifi-interface: wlan0 op een Pi, op een pc vaak een andere naam (wlp2s0); None zonder wifi"""
    if os.path.exists(os.path.join(SYSFS, 'class/net/wlan0')):
        return 'wlan0'
    base = os.path.join(SYSFS, 'class/net')
    names = sorted(n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n, 'wireless'))) if os.path.isdir(base) else []
    return names[0] if names else None


# Wat een fabrikant invult als hij niets weet ("To Be Filled By O.E.M.", "System Product Name", "Default string")
DMI_JUNK = re.compile(r'o\.?e\.?m|default|system (product )?name|not (specified|applicable)|^none$|^x+$|^\W*$', re.I)


def dmi(name):
    v = read_text(os.path.join(SYSFS, 'class/dmi/id', name)).strip()
    return '' if DMI_JUNK.search(v) else v


def model():
    """Raspberry Pi: uit de device tree ("Raspberry Pi 4 Model B Rev 1.4"). Pc: fabrikant en model uit het BIOS
    ("Dell Inc. OptiPlex 3060"; Lenovo zet de naam in product_version: "LENOVO ThinkCentre M720q"); anders None"""
    pi = read_text(DEVICE_TREE_MODEL).replace('\x00', '').strip()
    if pi:
        return pi[:60]
    vendor, name, version = dmi('sys_vendor'), dmi('product_name'), dmi('product_version')
    if vendor.lower().startswith('lenovo') and version:
        name = version
    if not name:
        return None
    return (name if not vendor or name.lower().startswith(vendor.split()[0].lower()) else vendor + ' ' + name)[:60]


def run(cmd, timeout=5):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ''


def wifi():
    """Zoals de kiosk-app: { connected, level 0-4, rssi, ssid?, link_speed, frequency }; None zonder wifi op de Pi"""
    dev = wlan()
    if not dev:
        return None
    link = run(['iw', 'dev', dev, 'link'])
    if 'Connected to' in link:
        rssi = re.search(r'signal:\s*(-?\d+)', link)
        rssi = int(rssi.group(1)) if rssi else -100
        out = {'connected': True, 'rssi': rssi, 'level': max(0, min(4, (rssi + 100) * 4 // 45))}
        for key, pattern, cast in (('ssid', r'SSID:\s*(.+)', str), ('frequency', r'freq:\s*(\d+)', int),
                                   ('link_speed', r'tx bitrate:\s*([\d.]+)', lambda v: int(float(v)))):
            m = re.search(pattern, link)
            if m:
                out[key] = cast(m.group(1).strip())
        return out
    return {'connected': False}


def ethernet():
    """De netwerkkabel: { connected, speed_mbps? }; None zonder netwerkpoort"""
    names = sorted(n for n in os.listdir('/sys/class/net') if n.startswith(('eth', 'en'))) if os.path.isdir('/sys/class/net') else []
    if not names:
        return None
    base = '/sys/class/net/' + names[0]
    connected = read_text(base + '/carrier') == '1' and read_text(base + '/operstate') == 'up'
    out = {'connected': connected}
    speed = read_text(base + '/speed')
    if connected and speed.isdigit() and int(speed) > 0:
        out['speed_mbps'] = int(speed)
    return out


def uplink():
    """Via welke verbinding de Pi nu internet heeft (de standaardroute): 'ethernet', 'wifi' of None"""
    m = re.search(r'\bdev (\S+)', run(['ip', 'route', 'get', '1.1.1.1']))
    if not m:
        return None
    dev = m.group(1)
    return 'ethernet' if dev.startswith(('eth', 'en')) else 'wifi' if dev.startswith('wl') else None


def lan_ip():
    """Het IPv4-adres van de Pi op het lokale netwerk (van de standaardroute), alleen een privé-adres; anders None"""
    m = re.search(r'\bsrc (\d+\.\d+\.\d+\.\d+)', run(['ip', 'route', 'get', '1.1.1.1']))
    if not m:
        return None
    try:
        ip = ipaddress.IPv4Address(m.group(1))
    except ValueError:
        return None
    return str(ip) if any(ip in n for n in LAN_NETS) else None


class WakeHandler(http.server.BaseHTTPRequestHandler):
    """De wekker: alleen /wake (GET, POST, OPTIONS), antwoord 204 zonder inhoud. Ook de headers die Chrome vraagt
    voor een aanroep van een https-pagina naar het lokale netwerk (Private/Local Network Access).

    Ook https: een browser die http vanaf een https-pagina weigert (Safari, Firefox: gemengde inhoud), begint naar
    https://<ip>:8787/wake wel een TLS-verbinding. De Pi heeft geen certificaat; het begin daarvan (een TLS
    ClientHello, eerste byte 0x16) is zelf het seintje, daarna gaat de verbinding dicht (de browser meldt een fout,
    de kassa negeert die). Er wordt niets van de verbinding gelezen of bewaard."""
    agent = None
    server_version = 'EventVOX-Pi'
    sys_version = ''
    timeout = 5

    def handle(self):
        try:
            first = self.connection.recv(1, socket.MSG_PEEK)
        except OSError:
            return
        if first == b'\x16':
            self.agent.wake()
            self.close_connection = True
            return
        super().handle()

    def _answer(self, wake):
        if urllib.parse.urlsplit(self.path).path != '/wake':
            self.send_response(404)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if wake:
            self.agent.wake()
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST')
        self.send_header('Access-Control-Allow-Private-Network', 'true')
        self.send_header('Access-Control-Max-Age', '600')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()

    def do_GET(self):
        self._answer(True)

    def do_POST(self):
        self._answer(True)

    def do_OPTIONS(self):
        self._answer(False)

    def log_message(self, *args):
        pass   # niets in het logboek per aanroep


def pi_health():
    """{ model, temperature_c, undervoltage, undervoltage_seen, throttled, disk_free_mb, disk_total_mb }, alleen wat bekend is"""
    out = {}
    m = model()
    if m:
        out['model'] = m
    t = read_text('/sys/class/thermal/thermal_zone0/temp')
    if t.isdigit():
        out['temperature_c'] = round(int(t) / 1000, 1)
    m = re.search(r'throttled=(0x[0-9a-fA-F]+)', run(['vcgencmd', 'get_throttled']))
    if m:
        bits = int(m.group(1), 16)
        out['undervoltage'] = bool(bits & 0x1)
        out['throttled'] = bool(bits & 0x4)
        out['undervoltage_seen'] = bool(bits & 0x10000)
    try:
        st = os.statvfs('/')
        out['disk_free_mb'] = st.f_bavail * st.f_frsize // 1048576
        out['disk_total_mb'] = st.f_blocks * st.f_frsize // 1048576
    except OSError:
        pass
    return out


def iso(ts):
    return datetime.datetime.fromtimestamp(ts).astimezone().isoformat(timespec='seconds')


# ---------- de agent ----------

class Agent:
    def __init__(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        self.log = Log()
        self.cfg = config()
        self.page_match = re.compile(os.environ.get('EVX_PI_PAGE_MATCH') or self.cfg.get('PAGE_MATCH') or DEFAULT_PAGE_MATCH)
        self.version = read_text(os.path.join(HOME, 'VERSION'), '0.0.0-dev')
        self.state = read_json('state.json', {})   # last_command_id, settings_version, settings, nightly_day, ...
        self.bridge = read_text(os.path.join(HOME, 'bridge.js'))
        self.locate_js = read_text(os.path.join(HOME, 'locate.js'))
        self.refresh_js = read_text(os.path.join(HOME, 'refresh.js'))
        self.maintenance_js = read_text(os.path.join(HOME, 'maintenance.js'))
        self.maintenance = None   # de tekst die nu op het scherm staat (None: geen onderhoud)
        self.page = None
        self.page_id = None
        self.log_id = 0
        self.diag = None          # het logboek dat met de volgende heartbeats meegaat (na Diagnose)
        self.clock_skew = None
        self.clock_checked = 0
        self.last_push = None
        self.lock = threading.Lock()
        self.rpic = None          # laatste staat van Raspberry Pi Connect { installed, signed_in }
        self.rpic_at = 0
        self.rpic_pending = None  # { verify_url, until } zolang een koppellink op goedkeuring wacht
        self.rpic_busy = False
        self.print_lock = threading.Lock()
        self.print_error = None   # de laatste fout van de printer (None na een gelukte bon)
        self.wake_server = None   # de wekker (pas met een printer aangesloten)
        self.wake_port = None
        self.wake_at = 0
        self.net_printers = {}    # uid -> netwerkprinter { uid, kind, model, address, device, connected, seen_at }
        self.net_lock = threading.Lock()
        self.scan_now = threading.Event()   # opdracht scan_printers: nu netwerkprinters zoeken
        self.print_errors = {}    # uid -> de fout van de laatste bon op die printer
        self.status_errors = {}   # uid -> wat de printer zelf meldt (Papier op, Klep open), elke NET_CHECK_S gevraagd
        self.langs = {}           # uid -> de taal uit EventVOX (de laatste bon), voor de statusvraag
        self.print_info = ''      # hoe de laatste bon ging (taal, USB of netwerk, % zwart) voor het logboek
        self.print_woken = False  # kwam de laatste bon na een seintje van de kassa
        self.net_langs = {}       # uid -> de taal die een gevonden netwerkprinter zelf liet zien (identify)
        self.not_receipt = {}     # adres -> wanneer het geen bonprinter bleek (een uur niet opnieuw vragen)

    def save(self):
        write_json('state.json', self.state)

    def setting(self, key):
        return self.state.get('settings', {}).get(key, DEFAULTS[key])

    # --- de staat voor de pagina ---

    def browser_exits(self):
        """Onverwachte stops van Chromium (kiosk.sh schrijft ze; een gevraagde herstart telt niet)"""
        times = [int(x) for x in read_text(path('browser-exits')).split() if x.isdigit()]
        return len(times), (iso(times[-1]) if times else None)

    def status(self):
        crashes, last = self.browser_exits()
        update = read_json('update-result.json', {})
        s = {
            'app': 'pi', 'version': self.version, 'channel': self.setting('update_channel'),
            'uptime_s': int(float(read_text('/proc/uptime', '0').split()[0] or 0)),
            'crashes': crashes, 'settings_version': self.state.get('settings_version', 0),
            'command_done': self.state.get('last_command_id', 0), 'pi': pi_health(),
        }
        if last:
            s['last_crash_at'] = last
        w = wifi()
        if w is not None:
            s['wifi'] = w
        e = ethernet()
        if e is not None:
            s['ethernet'] = e
        up = uplink()
        if up:
            s['uplink'] = up
        if self.clock_skew is not None:
            s['clock_skew_s'] = self.clock_skew
        # Ook leeg: zo weet EventVOX dat deze versie wifi-netwerken kan ontvangen (kiosk_wifi)
        wifi_done = read_json('wifi-result.json', {})
        s['wifi_version'] = wifi_done.get('version', '') if isinstance(wifi_done.get('version'), str) else ''
        if wifi_done.get('result'):
            s['wifi_result'] = str(wifi_done['result'])[:200]
        ssh_done = read_json('ssh-result.json', {})
        s['ssh_version'] = ssh_done.get('version', '') if isinstance(ssh_done.get('version'), str) else ''
        if ssh_done.get('result'):
            s['ssh_result'] = str(ssh_done['result'])[:200]
        c = self.rpi_connect_state()
        if c is not None:
            c = dict(c)
            if self.rpic_pending:
                c.update(self.rpic_pending)
            s['connect'] = c
        s['printer'] = self.printer_state()
        s['printers'] = self.printers_now()
        if update.get('checked_at'):
            s['update'] = {'checked_at': update['checked_at'], 'result': str(update.get('result', ''))[:160]}
        return s

    def page_state(self):
        out = {'status': self.status(), 'serial': serial(),
               'device': {'serial': serial(), 'model': model() or ('Raspberry Pi' if os.path.exists(DEVICE_TREE_MODEL) else 'PC'), 'appVersion': self.version}}
        if self.diag is not None:
            out['log'] = self.diag
            out['log_id'] = self.log_id
        return out

    def push(self, force=False):
        """De staat naar de pagina (alleen als die veranderd is, of force)"""
        page = self.page
        if not page or not page.alive:
            return
        state = json.dumps(self.page_state())
        if not force and state == self.last_push:
            return
        try:
            page.call('Runtime.evaluate', {'expression': f'window.__evxPiState && window.__evxPiState({state})'})
            self.last_push = state
        except (ConnectionError, RuntimeError):
            pass

    # --- wat de pagina vraagt (window.__evxPi) ---

    def on_event(self, method, params):
        if method == 'Runtime.bindingCalled' and params.get('name') == '__evxPi':
            msg = json.loads(params.get('payload') or '{}')
            kind = msg.get('type')
            if kind == 'hello':
                self.push(True)  # een nieuwe pagina: meteen de actuele staat
            elif kind == 'command':
                self.command(msg.get('value', ''))
            elif kind == 'settings':
                self.settings(msg.get('value', ''))
            elif kind == 'wifi':
                self.wifi(msg.get('value', ''))
            elif kind == 'ssh':
                self.ssh(msg.get('value', ''))
            elif kind == 'print':
                self.print_job(msg.get('value', ''))
            elif kind == 'diagnostics':
                self.log.add('Diagnose gevraagd door EventVOX')
                self.diag = self.log.text() + '\n' + self.diag_extra()
                self.log_id += 1
                self.push(True)
            elif kind == 'logSent':
                if msg.get('id') == self.log_id:
                    self.diag = None
                    self.log.add('Diagnose verstuurd')
        elif method == 'Page.loadEventFired':
            self.push(True)
            if self.maintenance:
                self.show_maintenance(self.maintenance, force=True)  # na herladen opnieuw tonen

    def diag_extra(self):
        h = pi_health()
        lines = ['--- Pi: ' + json.dumps(h), '--- schijf: ' + run(['df', '-h', '/']).strip().replace('\n', ' | ')]
        exits, last = self.browser_exits()
        lines.append(f'--- Chromium onverwacht gestopt: {exits}x' + (f', laatst {last}' if last else ''))
        card = run(['lsblk', '-dno', 'SIZE', '/dev/mmcblk0']).strip()
        if card:
            lines.append('--- SD-kaart: ' + card)
        clean = read_json('cleanup-result.json', {})
        if clean.get('result'):
            when = time.strftime('%Y-%m-%d %H:%M', time.localtime(clean.get('at', 0)))
            lines.append(f"--- Onderhoud {when}: {str(clean['result'])[:200]}")
        return '\n'.join(lines)

    def command(self, raw):
        try:
            o = json.loads(raw)
            cid, name = int(o['id']), str(o['command'])
        except (ValueError, KeyError, TypeError):
            return
        with self.lock:
            if cid <= self.state.get('last_command_id', 0):
                self.push(True)  # al uitgevoerd: de pagina meldt het als gedaan
                return
            self.state['last_command_id'] = cid  # eerst opslaan: herstarten en bijwerken stoppen de agent
            self.save()
        self.log.add('Opdracht uit EventVOX: ' + name)
        if name in ('update', 'update_app'):
            # Meteen op het scherm, niet pas als de volgende ronde ziet dat het bijwerken loopt (scheelde seconden)
            self.log.add('Onderhoud: bijwerken loopt')
            self.show_maintenance(MAINTENANCE_UPDATE)
        self.push(True)  # command_done meteen terug, ook als de opdracht de pagina of de Pi herstart
        time.sleep(1)
        if name == 'reload':
            self.reload()
        elif name == 'restart':
            self.restart_browser('opdracht uit EventVOX')
        elif name == 'reboot':
            self.show_maintenance(MAINTENANCE_REBOOT)
            self.root('reboot')
        elif name == 'update':
            if not self.root('update'):
                self.show_maintenance(None)  # niet gestart: geen onderhoud op het scherm laten staan
        elif name == 'update_app':
            # Een Pi met een oudere root-helper of oudere sudo-regels (half bijgewerkt) kent update-app niet: dan alles
            # bijwerken, dat herstelt die ook
            if not self.root('update-app'):
                self.log.add('EventVOX-Pi bijwerken kan hier nog niet (oudere rechten): in plaats daarvan alles bijwerken')
                if not self.root('update'):
                    self.show_maintenance(None)
        elif name == 'locate':
            self.locate()
        elif name == 'refresh_screen':
            self.refresh_screen()
        elif name == 'scan_printers':
            self.scan_now.set()
        elif name == 'connect_signin':
            threading.Thread(target=self.rpi_connect_signin, daemon=True).start()
        elif name == 'connect_signout':
            threading.Thread(target=self.rpi_connect_signout, daemon=True).start()
        else:
            self.log.add('Onbekende opdracht: ' + name)

    def settings(self, raw):
        try:
            o = json.loads(raw)
            version, values = int(o['version']), o.get('values') or {}
        except (ValueError, KeyError, TypeError):
            return
        # Elke versie één keer, tenzij deze agent sleutels kent die er bij het toepassen nog niet waren: kwam de
        # instelling binnen terwijl een oudere versie nog draaide (tijdens het bijwerken), dan liet die een nieuwe
        # sleutel vallen en zou deze versie hem nooit meer zien. Oude state zonder settings_keys: één keer opnieuw.
        known = sorted(SETTINGS)
        if version == self.state.get('settings_version') and self.state.get('settings_keys') == known:
            return
        applied = {}
        for key, rule in SETTINGS.items():
            if key not in values:
                continue
            v = values[key]
            if rule is bool and isinstance(v, bool):
                applied[key] = v
            elif isinstance(rule, tuple) and isinstance(rule[0], str) and v in rule:
                applied[key] = v
            elif isinstance(rule, tuple) and isinstance(rule[0], int) and isinstance(v, int) and rule[0] <= v <= rule[1]:
                applied[key] = v
        self.state['settings'] = applied
        self.state['settings_version'] = version
        self.state['settings_keys'] = known
        self.save()
        self.log.add('Instellingen uit EventVOX: ' + (', '.join(sorted(applied)) or 'weer die van de Pi'))
        self.push(True)

    def wifi(self, raw):
        """Wifi-netwerken uit EventVOX: alleen een andere versie; via sudo naar wifi.py (stdin, nooit in een bestand)"""
        try:
            o = json.loads(raw)
            version = o['version']
            if not isinstance(version, str) or not re.fullmatch(r'[0-9a-f]{16}', version) or not isinstance(o.get('networks', []), list):
                return
        except (ValueError, KeyError, TypeError):
            return
        with self.lock:
            if version == read_json('wifi-result.json', {}).get('version') or getattr(self, 'wifi_busy', False):
                return
            self.wifi_busy = True
        try:
            self.root('wifi', json.dumps({'version': version, 'networks': o.get('networks') or []}))
            done = read_json('wifi-result.json', {})
            self.log.add('Wifi uit EventVOX: ' + str(done.get('result', 'geen uitkomst'))[:200])
        finally:
            self.wifi_busy = False
        self.push(True)

    def ssh(self, raw):
        """SSH-sleutels van de beheerders uit EventVOX: alleen een andere versie; via sudo naar ssh.py (stdin)"""
        try:
            o = json.loads(raw)
            version = o['version']
            if not isinstance(version, str) or not re.fullmatch(r'[0-9a-f]{16}', version) or not isinstance(o.get('keys', []), list):
                return
        except (ValueError, KeyError, TypeError):
            return
        with self.lock:
            if version == read_json('ssh-result.json', {}).get('version') or getattr(self, 'ssh_busy', False):
                return
            self.ssh_busy = True
        try:
            self.root('ssh', json.dumps({'version': version, 'keys': o.get('keys') or []}))
            self.log.add('SSH-sleutels uit EventVOX: ' + str(read_json('ssh-result.json', {}).get('result', 'geen uitkomst'))[:200])
        finally:
            self.ssh_busy = False
        self.push(True)

    # --- acties ---

    def reload(self):
        if self.page and self.page.alive:
            try:
                self.page.call('Page.reload', {'ignoreCache': True})
            except (ConnectionError, RuntimeError):
                pass

    def restart_browser(self, why):
        """Chromium netjes sluiten; kiosk.sh start hem meteen opnieuw (telt niet als crash)"""
        self.log.add('Browser herstarten: ' + why)
        try:
            with open(path('restart-requested'), 'w') as f:
                f.write(str(int(time.time())))
            version = json.loads(urllib.request.urlopen(CDP + '/json/version', timeout=5).read())
            browser = Session(version['webSocketDebuggerUrl'])
            try:
                browser.call('Browser.close', timeout=3)
            except ConnectionError:
                pass  # de browser is al weg voor hij antwoordt
            browser.close()
        except (OSError, ValueError, KeyError, RuntimeError) as e:
            self.log.add('Browser herstarten mislukt: ' + str(e))

    def root(self, action, stdin=None):
        """Pi herstarten, bijwerken (alles of alleen EventVOX-Pi), wifi of SSH-sleutels zetten (als root, via sudo). stdin: invoer.
        Geeft True als het lukte."""
        if action not in ('wifi', 'ssh'):
            what = {'reboot': 'Pi herstarten', 'update': 'Alles bijwerken gestart', 'update-app': 'EventVOX-Pi bijwerken gestart'}.get(action, action)
            self.log.add(what + (' (proef, niet echt)' if DRYRUN else ''))
        if DRYRUN:
            with open(path('dryrun-actions'), 'a') as f:
                f.write(action + '\n')
            script = {'wifi': os.environ.get('EVX_PI_WIFI'), 'ssh': os.environ.get('EVX_PI_SSH')}.get(action)
            if script:
                # Tests: wifi.py / ssh.py zonder sudo (EVX_PI_WIFI / EVX_PI_SSH = pad naar het script)
                subprocess.run([sys.executable, script], input=stdin, capture_output=True, text=True,
                               env={**os.environ, 'EVX_PI_STATE': STATE_DIR})
            # Tests: acties die "mislukken" staan in het bestand EVX_PI_ROOT_FAIL (bijvoorbeeld update-app op een half
            # bijgewerkte Pi)
            failing = read_text(os.environ['EVX_PI_ROOT_FAIL']).split() if os.environ.get('EVX_PI_ROOT_FAIL') else []
            return action not in failing
        try:
            r = subprocess.run(['sudo', '-n', ROOT_HELPER, action], input=stdin, capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as e:
            self.log.add(f'{action} mislukt: {e}'[:200])
            return False
        if r.returncode != 0:
            self.log.add(f'{action} mislukt: ' + (r.stderr or r.stdout).strip()[:200])
            return False
        return True

    # --- Raspberry Pi Connect ---

    def rpi_connect_state(self, refresh=False):
        """{ installed, signed_in } (hoogstens elke minuut gevraagd), None als rpi-connect er niet is"""
        if not refresh and self.rpic_at and time.time() - self.rpic_at < 60:
            return self.rpic
        try:
            out = subprocess.run([RPI_CONNECT, 'status'], capture_output=True, text=True, timeout=10)
            text = out.stdout + out.stderr
            m = re.search(r'Signed in:\s*(yes|no)', text, re.I)
            self.rpic = {'installed': True, 'signed_in': bool(m and m.group(1).lower() == 'yes')}
        except FileNotFoundError:
            self.rpic = None
        except (OSError, subprocess.SubprocessError):
            pass  # houd de vorige staat
        self.rpic_at = time.time()
        return self.rpic

    def rpi_connect_signin(self):
        """Koppelen met Raspberry Pi Connect: rpi-connect signin geeft een koppellink; die gaat met de status naar
        EventVOX, waar een beheerder hem opent en goedkeurt. De link komt niet in het logboek."""
        with self.lock:
            if self.rpic_busy:
                return
            self.rpic_busy = True
        try:
            st = self.rpi_connect_state(refresh=True)
            if st is None:
                self.log.add('Raspberry Pi Connect: niet geïnstalleerd')
                return
            if st.get('signed_in'):
                self.log.add('Raspberry Pi Connect: al gekoppeld')
                self.push(True)
                return
            run([RPI_CONNECT, 'on'], timeout=20)
            try:
                proc = subprocess.Popen([RPI_CONNECT, 'signin'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True)
            except OSError:
                self.log.add('Raspberry Pi Connect: koppelen lukte niet')
                return
            timer = threading.Timer(CONNECT_WAIT_S, proc.kill)
            timer.start()
            for line in proc.stdout:
                m = CONNECT_VERIFY.search(line)
                if m and not self.rpic_pending:
                    self.rpic_pending = {'verify_url': m.group(0), 'verify_until': iso(time.time() + CONNECT_WAIT_S)}
                    self.log.add('Raspberry Pi Connect: koppellink klaar, wacht op goedkeuring')
                    self.push(True)
            proc.wait()
            timer.cancel()
            self.rpic_pending = None
            ok = self.rpi_connect_state(refresh=True) or {}
            self.log.add('Raspberry Pi Connect: ' + ('gekoppeld' if ok.get('signed_in') else 'niet gekoppeld (link niet goedgekeurd of verlopen)'))
        finally:
            self.rpic_pending = None
            self.rpic_busy = False
            self.push(True)

    def rpi_connect_signout(self):
        if self.rpi_connect_state(refresh=True) is None:
            return
        run([RPI_CONNECT, 'signout'], timeout=30)
        ok = self.rpi_connect_state(refresh=True) or {}
        self.log.add('Raspberry Pi Connect: ' + ('nog gekoppeld' if ok.get('signed_in') else 'ontkoppeld'))
        self.push(True)

    def locate(self):
        if self.page and self.page.alive and self.locate_js:
            try:
                self.page.call('Runtime.evaluate', {'expression': self.locate_js, 'userGesture': True})
            except (ConnectionError, RuntimeError):
                pass

    def refresh_screen(self):
        """Scherm opfrissen (refresh.js): hoogstens 3 uur wisselende kleuren tegen beeldretentie; een tik of toets stopt het"""
        if self.page and self.page.alive and self.refresh_js:
            try:
                self.page.call('Runtime.evaluate', {'expression': self.refresh_js})
                self.log.add('Scherm opfrissen gestart (hoogstens 3 uur; een tik of toets stopt het)')
            except (ConnectionError, RuntimeError):
                pass

    # --- bonprinter (printer.py) ---

    def manual_device(self):
        """De printer uit de config (PRINTER_DEVICE of EVX_PI_PRINTER), of None: dan alleen wat de Pi zelf vindt"""
        dev = os.environ.get('EVX_PI_PRINTER') or self.cfg.get('PRINTER_DEVICE') or ''
        return dev.strip() or None

    def scan_on(self):
        """Netwerkprinters zoeken: EVX_PI_PRINTER_SCAN of PRINTER_SCAN (1/0) in de config, anders de instelling uit EventVOX"""
        forced = (os.environ.get('EVX_PI_PRINTER_SCAN') or self.cfg.get('PRINTER_SCAN') or '').strip()
        if forced in ('0', '1'):
            return forced == '1'
        return self.setting('printer_scan') is True

    def printers_now(self):
        """
        Alle printers die deze Pi nu kent: via USB (usblp), de printer uit de config, en op het netwerk (printer_loop):
        [{ uid, kind, model, address?, device, connected, error? }]
        """
        found = printer.usb_printers(SYSFS, PRINTER_DIR, serial())
        manual = self.manual_device()
        if manual and not printer.network(manual) and not any(p['device'] == manual for p in found):
            found.append({'uid': 'usbport:' + printer._safe(serial(), 40) + ':' + printer._safe(os.path.basename(manual), 40),
                          'kind': 'usb', 'model': printer.model(manual, SYSFS), 'device': manual, 'connected': os.path.exists(manual)})
        with self.net_lock:
            found += [{k: v for k, v in p.items() if k != 'seen_at'} for p in self.net_printers.values()]
        out = []
        for p in found[:MAX_PRINTERS]:
            p = {k: v for k, v in p.items() if v is not None}
            err = self.status_errors.get(p['uid']) or self.print_errors.get(p['uid'])
            if not p['connected']:
                p['error'] = 'Netwerkprinter niet bereikbaar' if p['kind'] == 'network' else 'Geen printer aangesloten'
            elif err:
                p['error'] = err
            out.append(p)
        return out

    def printer_there(self):
        """Of er een printer aangesloten is (USB, of een netwerkprinter die de laatste controle antwoordde)"""
        if any(p['connected'] for p in self.printers_now()):
            return True
        dev = printer.device_path(self.cfg)
        return not printer.network(dev) and os.path.exists(dev)

    def count_print(self, woken):
        """Telt een geprinte bon voor vandaag: gewekt of zonder wekker (state.json, opnieuw bij een nieuwe dag)"""
        day = datetime.date.today().isoformat()
        if self.state.get('count_day') != day:
            self.state.update(count_day=day, count_woken=0, count_polled=0)
        key = 'count_woken' if woken else 'count_polled'
        self.state[key] = int(self.state.get(key, 0)) + 1

    def printer_state(self):
        """Voor getStatus(): { connected, model?, error?, printed, last_printed_at? }; nooit wat er op de bon stond"""
        ready = [p for p in self.printers_now() if p['connected']]
        # drawer: deze Pi kan de kassalade openen (EventVOX geeft hem dan ook een opdracht zonder bon)
        out = {'connected': self.printer_there(), 'printed': int(self.state.get('printed', 0)), 'drawer': True}
        m = ready[0].get('model') if ready else None
        if not m and out['connected']:
            m = printer.model(printer.device_path(self.cfg), SYSFS)
        if m:
            out['model'] = m
        if self.print_error:
            out['error'] = self.print_error[:200]
        if self.state.get('printed_at'):
            out['last_printed_at'] = iso(self.state['printed_at'])
        # Bonnen van vandaag: gewekt door een kassa of bij de eigen ronde opgehaald (komt het seintje aan?)
        day = datetime.date.today().isoformat()
        if self.state.get('count_day') == day:
            out.update(woken=int(self.state.get('count_woken', 0)), polled=int(self.state.get('count_polled', 0)), counted_on=day)
        # Waar de kassa de Pi kan wekken (alleen met een printer aangesloten en de wekker aan)
        ip = lan_ip() if out['connected'] and self.wake_server else None
        if ip:
            out['wake_ip'] = ip
            out['wake_port'] = self.wake_port
        return out

    def printer_loop(self):
        """Op de achtergrond: netwerkprinters zoeken (bij het starten en op verzoek, scan_now) en de gevonden elke
        NET_CHECK_S nagaan"""
        last_scan = None
        while True:
            asked = self.scan_now.is_set()
            self.scan_now.clear()
            try:
                on = self.scan_on()
                if not on and last_scan is not None:
                    # Uitgezet: vergeten wat het zoeken vond (een printer uit PRINTER_DEVICE blijft)
                    last_scan = None
                    manual = self.manual_device()
                    net = printer.network(manual) if manual else None
                    with self.net_lock:
                        for uid in [u for u, p in self.net_printers.items() if printer.network(p['device']) != net]:
                            del self.net_printers[uid]
                if asked and not on:
                    self.log.add('Printers zoeken gevraagd, maar Netwerkprinters zoeken staat uit')
                if on and (last_scan is None or asked or (SCAN_EVERY_S > 0 and time.monotonic() - last_scan >= SCAN_EVERY_S)):
                    last_scan = time.monotonic()
                    self.scan_network()
                self.check_net_printers()
                self.check_usb_status()
            except (OSError, ValueError) as e:
                self.log.add('Printers zoeken: ' + type(e).__name__)
            # Een verzoek (scan_printers) wacht niet op de volgende ronde
            self.scan_now.wait(NET_CHECK_S)

    def net_entry(self, host, port):
        """Een gevonden netwerkprinter; het model van zijn webpagina (eens per printer), anders zijn adres"""
        mac = printer.arp_mac(host, ARP)
        uid = printer.net_uid(host, mac)
        dev = f'{host}:{port}'   # altijd met de poort (zo bewaart EventVOX hem)
        with self.net_lock:
            old = self.net_printers.get(uid)
        m = (old or {}).get('model') or printer.http_title(host, HTTP_PORT) or printer.model(dev)
        return {'uid': uid, 'kind': 'network', 'model': m, 'address': host, 'device': dev, 'connected': True, 'seen_at': time.monotonic()}

    def remember(self, entry):
        with self.net_lock:
            new = entry['uid'] not in self.net_printers
            # Hetzelfde adres met een ander uid (een ander toestel kreeg het adres): het oude weg
            for uid in [u for u, p in self.net_printers.items() if p['address'] == entry['address'] and u != entry['uid']]:
                del self.net_printers[uid]
            self.net_printers[entry['uid']] = entry
        if new:
            self.log.add('Netwerkprinter gevonden: ' + (entry.get('model') or entry['address']))

    def scan_network(self):
        hosts_env = os.environ.get('EVX_PI_SCAN_HOSTS')
        hosts = [h.strip() for h in hosts_env.split(',') if h.strip()] if hosts_env else printer.lan_hosts(lan_ip())
        port = int(os.environ.get('EVX_PI_SCAN_PORT') or printer.NET_PORT)
        with self.net_lock:
            known = {p['address'] for p in self.net_printers.values()}
        found = 0
        for host in printer.scan(hosts, port):
            if found >= MAX_PRINTERS:
                break
            if host in known:
                self.remember(self.net_entry(host, port))
                found += 1
                continue
            if time.monotonic() - self.not_receipt.get(host, -NOT_RECEIPT_S) < NOT_RECEIPT_S:
                continue
            # Alleen een bonprinter: hij beantwoordt de statusvraag, of zijn webpagina noemt een bonprinter. Een
            # kantoorprinter op 9100 zou van een bon pagina's onzin printen. Eerst de webpagina: noemt die een kantoor-
            # printer of MFP, dan gaat er niets naar 9100 (ook de statusvraag zou daar een printopdracht zijn).
            title = printer.http_title(host, HTTP_PORT)
            office = printer.office_title(title)
            lang = None if office else printer.identify(host, port)
            if not lang and not printer.receipt_title(title):
                if host not in self.not_receipt:
                    self.log.add(f'Geen bonprinter op {host}:{port} ({"kantoorprinter, niets gestuurd" if office else "genegeerd"})')
                self.not_receipt[host] = time.monotonic()
                continue
            self.not_receipt.pop(host, None)
            entry = self.net_entry(host, port)
            # Geen antwoord op de statusvraag (zoals een TSP100III): de taal dan uit het model op zijn webpagina
            lang = lang or printer.title_lang(title)
            if lang:
                self.net_langs[entry['uid']] = lang
            self.remember(entry)
            found += 1

    def lang_for(self, uid, dev):
        """De taal van een printer: uit EventVOX (de laatste bon), anders zoals bij printen (config, USB-fabrikant, ESC/POS)"""
        if uid in self.langs:
            return self.langs[uid]
        return (None if self.cfg_lang() else self.net_langs.get(uid)) or printer.language(self.cfg, dev, SYSFS)

    def cfg_lang(self):
        """De taal uit de config (PRINTER_LANG), of None: die gaat voor wat een netwerkprinter zelf liet zien"""
        chosen = (os.environ.get('EVX_PI_PRINTER_LANG') or self.cfg.get('PRINTER_LANG') or '').strip().lower()
        return chosen if chosen in printer.LANGS else None

    def check_usb_status(self):
        """Wat de USB-printers zelf melden (usblp): Papier op, offline; ook zonder bon, zodat de kassa het meteen ziet"""
        for p in printer.usb_printers(SYSFS, PRINTER_DIR, serial()):
            problem = printer.status_error(p['device']) if p['connected'] else None
            if problem:
                self.status_errors[p['uid']] = problem
            else:
                self.status_errors.pop(p['uid'], None)

    def check_net_printers(self):
        manual = self.manual_device()
        net = printer.network(manual) if manual else None
        with self.net_lock:
            known = list(self.net_printers.values())
        if net and not any(printer.network(p['device']) == net for p in known) and printer.reachable(manual):
            self.remember(self.net_entry(net[0], net[1]))
        now = time.monotonic()
        for p in known:
            # Niet tijdens een bon (één verbinding tegelijk); dan blijft de vorige stand staan
            if not self.print_lock.acquire(blocking=False):
                continue
            try:
                ok, problem = printer.net_status(p['device'], self.lang_for(p['uid'], p['device']))
            finally:
                self.print_lock.release()
            if ok and problem:
                if self.status_errors.get(p['uid']) != problem:
                    self.log.add('Netwerkprinter meldt: ' + problem)
                self.status_errors[p['uid']] = problem
            else:
                self.status_errors.pop(p['uid'], None)
            with self.net_lock:
                cur = self.net_printers.get(p['uid'])
                if not cur:
                    continue
                cur['connected'] = ok
                if ok:
                    cur['seen_at'] = now
                elif now - cur['seen_at'] > NET_FORGET_S and printer.network(cur['device']) != net:
                    del self.net_printers[p['uid']]

    def start_wake(self):
        """De wekker aanzetten zodra er een printer is (WAKE_PORT in de config, 0 = uit); blijft daarna aan"""
        if self.wake_server or not self.printer_there():
            return
        raw = os.environ.get('EVX_PI_WAKE_PORT') or self.cfg.get('WAKE_PORT') or str(WAKE_PORT_DEFAULT)
        port = int(raw) if raw.isdigit() and int(raw) < 65536 else WAKE_PORT_DEFAULT
        if port == 0:
            return
        WakeHandler.agent = self
        try:
            server = http.server.ThreadingHTTPServer(('0.0.0.0', port), WakeHandler)
        except OSError as e:
            if self.wake_port != -1:
                self.log.add(f'Bonprinter: wekker op poort {port} niet gestart ({type(e).__name__})')
            self.wake_port = -1
            return
        server.daemon_threads = True
        self.wake_server, self.wake_port = server, port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.log.add(f'Bonprinter: de kassa kan de Pi wekken op poort {port}')
        self.push(True)

    def wake(self):
        """Een seintje van een kassa: de scanterminal haalt meteen de bonnen op (hoogstens elke WAKE_MIN_S)"""
        now = time.monotonic()
        if now - self.wake_at < WAKE_MIN_S:
            return
        self.wake_at = now
        page = self.page
        if page and page.alive:
            try:
                page.call('Runtime.evaluate', {'expression': 'window.__evxPiWake && window.__evxPiWake()'}, timeout=3)
            except (ConnectionError, RuntimeError, OSError):
                pass

    def print_job(self, raw):
        """
        Een bon uit WebKiosk.print({ id, document, width_mm, printer? { uid, device, lang, cut }, drawer? }): tekenen,
        printen en het antwoord aan de pagina; drawer: ook de kassalade openen (zonder document: alleen de lade). printer: op welke printer (uid uit printers_now) en hoe; zonder (een oudere EventVOX)
        de printer uit de config of /dev/usb/lp0.
        """
        try:
            job = json.loads(raw)
            jid = job['id']
        except (ValueError, KeyError, TypeError):
            return
        if not isinstance(jid, str) or not re.fullmatch(r'[0-9A-Za-z-]{1,64}', jid):
            return
        with self.print_lock:   # één bon tegelijk
            bad = False
            try:
                height = self.print_now(job)
                ok, error = True, None
                if height:
                    self.state['printed'] = int(self.state.get('printed', 0)) + 1
                    self.state['printed_at'] = int(time.time())
                    self.count_print(self.print_woken)
                    self.save()
                    self.log.add(f'Bon geprint ({height // 8} mm, {self.print_info})' + (', lade open' if job.get('drawer') is True else ''))
                else:
                    self.log.add('Kassalade geopend')
            except BadJob as e:
                ok, error, bad = False, str(e)[:200], True
            except PrintProblem as e:
                ok, error = False, str(e)[:200]
            except (OSError, ConnectionError, RuntimeError, ValueError, KeyError, TypeError) as e:
                ok, error = False, 'Printen mislukt (' + type(e).__name__ + ')'
                # Wat er misging in Chromium (de naam van de opdracht), nooit wat er op de bon stond
                self.log.add('Printen: ' + str(e)[:160])
            if error:
                self.log.add('Bon niet geprint: ' + error)
            if not bad:
                self.print_error = error
            target = job.get('printer') if isinstance(job.get('printer'), dict) else {}
            if isinstance(target.get('uid'), str) and not bad:
                if target.get('lang') in printer.LANGS:
                    self.langs[target['uid'][:120]] = target['lang']
                if error:
                    self.print_errors[target['uid'][:120]] = error
                else:
                    self.print_errors.pop(target['uid'], None)
        self.push(True)
        page = self.page
        if page and page.alive:
            answer = json.dumps({'id': jid, 'ok': ok, **({'error': error} if error else {})})
            try:
                page.call('Runtime.evaluate', {'expression': f'window.__evxPiPrinted && window.__evxPiPrinted({answer})'})
            except (ConnectionError, RuntimeError):
                pass

    def print_now(self, job):
        """
        Tekenen en naar de printer; geeft de hoogte in punten (0: alleen de kassalade). Wat de kassa moet weten:
        PrintProblem met een tekst.
        """
        doc = job.get('document')
        kick = job.get('drawer') is True
        if doc is None and kick:
            doc = None   # alleen de lade
        elif not isinstance(doc, str) or not doc.strip() or len(doc) > 2 * 1024 * 1024:
            raise BadJob('Ongeldige bon')
        width = job.get('width_mm') if job.get('width_mm') in (58, 80) else 80
        # Voor het logboek: kwam de bon na een seintje van de kassa (de wekker) of bij het gewone ophalen, en hoe lang
        # tekenen en versturen duurden (waar een trage bon op wacht)
        t0 = time.monotonic()
        # woken: ook als de scanterminal zelf gewekt werd (over de directe lijn van de kassa, WebRTC: job.woken)
        woken = bool(self.wake_at and t0 - self.wake_at < WOKEN_S) or job.get('woken') is True
        self.print_woken = woken
        dev, lang, cut = self.target(job.get('printer'))
        net = printer.network(dev)
        if not (printer.reachable(dev) if net else os.path.exists(dev)):
            raise PrintProblem('Netwerkprinter niet bereikbaar' if net else 'Geen printer aangesloten')
        problem = printer.status_error(dev)
        if problem and doc is not None:
            raise PrintProblem(problem)
        lang = lang or printer.language(self.cfg, dev, SYSFS)
        data, height = (printer.drawer(lang) if kick else b''), 0
        if doc is not None:
            dots = printer.dots_for(width, self.cfg)
            bits, height, cuts = self.render(doc, width, dots)
            t_render = time.monotonic() - t0
            black = sum(bin(b).count('1') for b in bits)
            if not black:
                # Een witte strook papier (of niets) zou er "geprint" uitzien; dan liever een fout
                raise PrintProblem('Bon is leeg getekend (niets zwart)')
            # Voor het logboek: hoe, waarheen en hoeveel zwart (nooit wat er op de bon staat)
            self.print_info = f"{'Star' if lang == 'star' else 'ESC/POS'}, {'netwerk' if net else 'USB'}, {max(1, round(100 * black / (dots * height)))}% zwart"
            make = printer.raster if lang == 'star' else printer.escpos
            data += make(bits, dots // 8, height, cuts, cut or printer.cut_mode(self.cfg))
        try:
            reply = printer.write(dev, data)
        except TimeoutError:
            raise PrintProblem('Printer reageert niet') from None
        except PermissionError:
            raise PrintProblem('Geen toegang tot de printer (herstart de Pi na het bijwerken)') from None
        except OSError:
            if net:
                raise PrintProblem('Netwerkprinter niet bereikbaar') from None
            raise
        if doc is not None:
            secs = seconds_nl
            self.print_info += (f", {'gewekt door de kassa' if woken else 'opgehaald zonder wekker'}, tekenen "
                                f'{secs(t_render)} s, versturen {secs(time.monotonic() - t0 - t_render)} s')
        # Een Star-printer op het netwerk zegt na de bon hoe hij ervoor staat: papier op of klep open is geen "geprint"
        after = printer.star_after(reply) if lang == 'star' and net else None
        if after:
            raise PrintProblem(f'{after} (de bon is misschien niet of niet helemaal geprint)')
        return height

    def target(self, want):
        """
        (apparaat, taal of None, snijmodus of None) voor een bon. want: { uid, lang, cut } uit EventVOX; alleen een
        printer die deze Pi zelf kent (het apparaat komt nooit uit EventVOX). Zonder want: de printer uit de config.
        """
        if not isinstance(want, dict) or not isinstance(want.get('uid'), str):
            return printer.device_path(self.cfg), None, None
        if want['uid'].startswith('legacy:'):
            # De printer van vóór 0.0.25 (één printer per Pi): de eerste die hij ziet, anders de config
            ready = [x for x in self.printers_now() if x['connected']]
            dev = ready[0]['device'] if ready else printer.device_path(self.cfg)
            return dev, (want.get('lang') if want.get('lang') in printer.LANGS else None), printer.CUTS.get(want.get('cut'))
        p = next((x for x in self.printers_now() if x['uid'] == want['uid']), None)
        if not p:
            raise PrintProblem('Deze Pi ziet de printer niet (meer)')
        lang = want.get('lang') if want.get('lang') in printer.LANGS else None
        if lang is None and not self.cfg_lang():
            lang = self.net_langs.get(p['uid'])   # wat de netwerkprinter zelf liet zien (Star of ESC/POS)
        return p['device'], lang, printer.CUTS.get(want.get('cut'))

    def render(self, doc, width_mm, dots):
        """
        De bon tekenen in een tabblad op de achtergrond van Chromium: scripts uit, netwerk dicht, printweergave (@media
        print), zo breed als het papier (dots punten). Geeft (bits, hoogte, snijregels): 1 bit per punt, regel na regel.
        """
        version = json.loads(urllib.request.urlopen(CDP + '/json/version', timeout=5).read())
        browser_ws = version['webSocketDebuggerUrl']
        page_ws = re.sub(r'/devtools/browser/.*$', '/devtools/page/', browser_ws)
        b = Session(browser_ws)
        targets = []
        try:
            def tab(block):
                tid = b.call('Target.createTarget', {'url': 'about:blank', 'background': True})['targetId']
                targets.append(tid)
                t = Session(page_ws + tid)
                if block:
                    t.call('Network.enable')
                    # Niets van buiten (geen volg-pixels, geen lettertypes). Niet '*': dat blokkeert ook data:-adressen, en
                    # het logo van de bon is een data:-adres in de bon zelf (tot nu toe kwam het logo niet op de bon)
                    t.call('Network.setBlockedURLs', {'urls': BLOCKED_URLS})
                return t
            css_w = width_mm * 96 / 25.4
            scale = dots / css_w
            p = tab(True)
            try:
                p.call('Page.enable')
                p.call('Emulation.setScriptExecutionDisabled', {'value': True})
                p.call('Emulation.setEmulatedMedia', {'media': 'print'})
                p.call('Emulation.setScrollbarsHidden', {'hidden': True})
                p.call('Emulation.setDefaultBackgroundColorOverride', {'color': {'r': 255, 'g': 255, 'b': 255, 'a': 1}})
                # Laag venster: de hoogte is dan die van de bon zelf (niet aangevuld tot het venster)
                p.call('Emulation.setDeviceMetricsOverride', {'width': int(css_w), 'height': 50, 'deviceScaleFactor': scale, 'mobile': False})
                frame = p.call('Page.getFrameTree')['frameTree']['frame']['id']
                p.call('Page.setDocumentContent', {'frameId': frame, 'html': doc})
                time.sleep(0.3)   # opmaak
                root = p.call('DOM.getDocument', {'depth': 0})['root']['nodeId']
                html_node = p.call('DOM.querySelector', {'nodeId': root, 'selector': 'html'})['nodeId']
                h_css = p.call('DOM.getBoxModel', {'nodeId': html_node})['model']['height']
                height = int(h_css * scale + 0.5)
                if height > printer.MAX_DOTS_HIGH:
                    raise PrintProblem('Bon te lang')
                if height < 8:
                    raise PrintProblem('Lege bon')
                cuts = []
                for node in p.call('DOM.querySelectorAll', {'nodeId': root, 'selector': '.own'})['nodeIds']:
                    try:
                        cuts.append(int(p.call('DOM.getBoxModel', {'nodeId': node})['model']['border'][1] * scale + 0.5))
                    except RuntimeError:
                        pass   # niet zichtbaar
                shot = p.call('Page.captureScreenshot', {'format': 'png', 'captureBeyondViewport': True, 'fromSurface': True,
                                                         'clip': {'x': 0, 'y': 0, 'width': css_w, 'height': h_css, 'scale': 1}}, timeout=60)['data']
            finally:
                p.close()
            # Naar 1 bit per punt in een tweede, leeg tabblad: daar mogen scripts (de bon zelf komt er niet in) en het
            # plaatje als data:-adres (dat blokkeert setBlockedURLs ook); alleen dit eigen script draait er
            c = tab(False)
            try:
                res = c.call('Runtime.evaluate', {'expression': TO_BITS + f'({json.dumps(shot)}, {dots}, {height})',
                                                  'awaitPromise': True, 'returnByValue': True}, timeout=60)
            finally:
                c.close()
            if 'exceptionDetails' in res:
                raise RuntimeError('omzetten mislukt: ' + str((res['exceptionDetails'].get('exception') or {}).get('description') or res['exceptionDetails'].get('text'))[:120])
            bits = base64.b64decode(res['result']['value'])
            return bits, height, cuts
        finally:
            for tid in targets:
                try:
                    b.call('Target.closeTarget', {'targetId': tid})
                except (ConnectionError, RuntimeError):
                    pass
            b.close()

    # --- verbinding met Chromium ---

    def connect(self):
        """De pagina zoeken en window.WebKiosk erin zetten (ook voor elke volgende pagina)"""
        targets = json.loads(urllib.request.urlopen(CDP + '/json/list', timeout=5).read())
        pages = [t for t in targets if t.get('type') == 'page' and t.get('webSocketDebuggerUrl')]
        if not pages:
            return
        # De scanterminal als die open is, anders de eerste pagina (in de kiosk is er maar één)
        target = next((t for t in pages if self.page_match.search(t.get('url', ''))), pages[0])
        if self.page and self.page.alive and self.page_id == target['id']:
            return
        if self.page:
            self.page.close()
        self.page = Session(target['webSocketDebuggerUrl'], self.on_event)
        self.page_id = target['id']
        self.last_push = None
        source = self.bridge.replace('__EVX_PI_STATE__', json.dumps(self.page_state()))
        # Alleen op de scanterminal (een andere pagina, zoals een foutpagina, krijgt niets)
        guarded = f'if (new RegExp({json.dumps(self.page_match.pattern)}).test(location.href)) {{ {source} }}'
        self.page.call('Runtime.enable')
        self.page.call('Page.enable')
        self.page.call('Runtime.addBinding', {'name': '__evxPi'})
        self.page.call('Page.addScriptToEvaluateOnNewDocument', {'source': guarded})
        self.log.add('Verbonden met Chromium: ' + re.sub(r'\?.*', '', target.get('url', '')))
        if self.page_match.search(target.get('url', '')):
            # De scanterminal was al geladen (en heeft misschien al een heartbeat zonder deze staat gestuurd):
            # één keer opnieuw laden, zodat window.WebKiosk er is vóór de scripts van de pagina
            self.page.call('Page.reload')
        else:
            self.page.call('Runtime.evaluate', {'expression': guarded})

    def check_clock(self):
        """Klok van de Pi min die van de website (Date-header), elk half uur; een Pi zonder netwerk-tijd loopt weg"""
        if time.time() - self.clock_checked < 1800:
            return
        self.clock_checked = time.time()
        url = self.cfg.get('URL', 'https://eventvox.nl/scanterminal/').replace('{serial}', '')
        try:
            req = urllib.request.Request(re.sub(r'\?.*', '', url), method='HEAD')
            with urllib.request.urlopen(req, timeout=10) as r:
                date = r.headers.get('Date')
            if date:
                server = datetime.datetime.strptime(date, '%a, %d %b %Y %H:%M:%S GMT').replace(tzinfo=datetime.timezone.utc)
                self.clock_skew = int(time.time() - server.timestamp())
        except (OSError, ValueError):
            pass

    def nightly(self):
        """Elke nacht om nightly_hour: bijwerken (auto_update) of anders de browser herstarten (geheugen)"""
        if not self.setting('nightly_reload') and not self.setting('auto_update'):
            return
        now = datetime.datetime.now()
        today = now.strftime('%Y-%m-%d')
        if now.hour != self.setting('nightly_hour') or self.state.get('nightly_day') == today:
            return
        if self.idle_seconds() < 300:
            return  # er wordt gescand: later in dit uur opnieuw proberen
        self.state['nightly_day'] = today
        self.save()
        if self.setting('auto_update'):
            self.root('update')  # herstart de Pi alleen als er iets nieuws is
        if self.setting('nightly_reload'):
            self.restart_browser('nachtelijk herladen')

    def idle_seconds(self):
        """Seconden sinds de laatste scan of tik op de scanterminal (onbekend: als rustig)"""
        if not self.page or not self.page.alive:
            return 10 ** 6
        try:
            r = self.page.call('Runtime.evaluate', {'expression': 'window.__evxPiIdleSeconds ? window.__evxPiIdleSeconds() : 1000000',
                                                     'returnByValue': True})
            return int(r.get('result', {}).get('value', 10 ** 6))
        except (ConnectionError, RuntimeError, ValueError, TypeError):
            return 10 ** 6

    # --- onderhoud op het scherm ---

    def show_maintenance(self, text, force=False):
        """Onderhoud op het scherm (text) of weer weg (None)"""
        if text == self.maintenance and not force:
            return
        self.maintenance = text
        if self.page and self.page.alive and self.maintenance_js:
            try:
                self.page.call('Runtime.evaluate', {'expression': self.maintenance_js + f'window.__evxMaintenance({json.dumps(text)})'})
            except (ConnectionError, RuntimeError):
                pass

    def update_running(self):
        """Of eventvox-pi-update.service bezig is. Niet de afsluitcode van is-active: die is alleen 0 bij "active", en een
        eenmalige dienst is tijdens het bijwerken "activating" (daardoor stond er tot v0.0.12 nooit Onderhoud)."""
        try:
            out = subprocess.run([SYSTEMCTL, 'is-active', 'eventvox-pi-update.service', 'eventvox-pi-update-app.service'],
                                 capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None  # weet niet (de Pi heeft het druk met bijwerken): niets veranderen
        states = [line.strip() for line in out.stdout.splitlines() if line.strip()]
        if not states:
            return None
        return any(state in UPDATE_BUSY for state in states)

    def check_maintenance(self):
        """Onderhoud op het scherm zolang het bijwerken loopt. Pas weg na drie keer achter elkaar "loopt niet": tijdens het
        bijwerken antwoordt systemctl soms traag of niet, en dan ging het scherm even weg en weer terug."""
        running = self.update_running()
        if running is None:
            return
        if running:
            self.maintenance_idle = 0
            if self.maintenance != MAINTENANCE_UPDATE:
                self.log.add('Onderhoud: bijwerken loopt')
                self.show_maintenance(MAINTENANCE_UPDATE)
        elif self.maintenance == MAINTENANCE_UPDATE:
            self.maintenance_idle = getattr(self, 'maintenance_idle', 0) + 1
            if self.maintenance_idle >= 3:
                self.maintenance_idle = 0
                self.log.add('Onderhoud klaar')
                self.show_maintenance(None)

    # --- NFC-lezers zonder toetsenbord-modus (PC/SC, bijvoorbeeld de ACS ACR122U) ---

    def type_text(self, text):
        """Typen in de scanterminal, met Enter erachter, zoals een scanner-toetsenbord"""
        page = self.page
        if not page or not page.alive:
            return
        try:
            # Elk teken als echte toetsaanslag: de scanterminal leest keydown, zoals van een scanner-toetsenbord
            for ch in text:
                page.call('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': ch, 'text': ch, 'unmodifiedText': ch})
                page.call('Input.dispatchKeyEvent', {'type': 'keyUp', 'key': ch})
            for kind in ('keyDown', 'keyUp'):
                page.call('Input.dispatchKeyEvent', {'type': kind, 'key': 'Enter', 'code': 'Enter', 'windowsVirtualKeyCode': 13,
                                                     'nativeVirtualKeyCode': 13, **({'text': '\r'} if kind == 'keyDown' else {})})
        except (ConnectionError, RuntimeError):
            pass

    def nfc_uids(self):
        """Elke ronde: het nummer van de kaart op een lezer (of None). Echt: PC/SC (pcscd + pyscard); tests: een bestand."""
        if NFC_FAKE:
            offset = 0
            while True:
                try:
                    with open(NFC_FAKE, encoding='utf-8') as f:
                        f.seek(offset)
                        line = f.readline()
                        if line.endswith('\n'):
                            offset = f.tell()
                            yield line.strip() or None
                            continue
                except OSError:
                    pass
                yield None
                time.sleep(0.25)
        try:
            from smartcard.System import readers
        except ImportError:
            self.log.add('NFC: pyscard ontbreekt (alleen lezers die zelf typen werken)')
            return
        warned = False
        while True:
            uid = None
            try:
                for r in readers():
                    try:
                        c = r.createConnection()
                        c.connect()
                        data, sw1, sw2 = c.transmit([0xFF, 0xCA, 0x00, 0x00, 0x00])  # het nummer (UID) van de kaart
                        c.disconnect()
                        if (sw1, sw2) == (0x90, 0x00) and data:
                            uid = ''.join('%02X' % b for b in data)
                            break
                    except Exception:  # geen kaart op deze lezer, of de lezer is net weg
                        continue
            except Exception as e:  # pcscd niet bereikbaar
                if not warned:
                    self.log.add('NFC: PC/SC niet bereikbaar (' + type(e).__name__ + ')')
                    warned = True
            yield uid
            time.sleep(0.25)

    def nfc_loop(self):
        """Een kaart die op de lezer komt één keer typen (blijft hij liggen: niet opnieuw); nooit het nummer in het logboek"""
        present, gone_at = None, 0.0
        for uid in self.nfc_uids():
            now = time.time()
            if uid is None:
                if present and now - gone_at > 1.0:
                    present = None
                continue
            gone_at = now
            if uid != present:
                present = uid
                self.log.add('NFC-kaart gelezen')
                self.type_text(uid)

    def run(self):
        self.log.add('EventVOX-Pi ' + self.version + ' gestart')
        threading.Thread(target=self.nfc_loop, daemon=True).start()
        threading.Thread(target=self.printer_loop, daemon=True).start()
        while True:
            try:
                self.connect()
                self.start_wake()
                self.push()
                self.check_maintenance()
                self.check_clock()
                self.nightly()
            except (OSError, ValueError, ConnectionError, RuntimeError):
                pass  # Chromium (nog) niet bereikbaar: volgende ronde opnieuw
            time.sleep(TICK)


if __name__ == '__main__':
    Agent().run()
