"""
EventVOX-Pi: een bonprinter via USB of het netwerk: Star (TSP100III/IV, TSP650II, TSP700II, TSP800II, mC-Print3: Star
Graphic Mode) of ESC/POS (Epson TM-T20/TM-T88/TM-m30, Bixolon, Citizen, Xprinter, Rongta, ...: GS v 0). De kassa's van
de organisatie sturen hun kassabon naar EventVOX; de scanterminal haalt hem op en geeft hem met window.WebKiosk.print() aan de agent. De agent tekent de bon in
Chromium (render() in agent.py: zonder scripts en zonder netwerk) en dit bestand maakt er printeropdrachten van.

Welke taal: PRINTER_LANG (star of escpos) in de config, anders bij USB de fabrikant (Star: 0519, anders ESC/POS) en
bij een netwerkprinter ESC/POS. Een netwerkprinter: PRINTER_DEVICE=192.168.1.60 (poort 9100, of 192.168.1.60:9100).

De printer krijgt geen tekst, alleen afbeeldingen. Star Graphic Mode (raster), regel voor regel 1 bit per punt, 203 dpi
(8 punten per mm), 576 punten breed op papier van 80 mm (72 mm bedrukbaar). Tussen de tickets (.own in de bon, een
eigen pagina per ticket) snijdt hij (ESC FF NUL met FF-modus snijden), aan het eind ook (EOT-modus). ESC/POS: dezelfde
regels als afbeelding (GS v 0) en snijden met GS V. De kassalade (drawer()) gaat vóór de bon open: Star BEL, ESC/POS
ESC p 0. Hoe de printer ervoor staat (Papier op, Klep open): USB via usblp (status_error), netwerk met net_status()
(ESC/POS DLE EOT, Star ESC ACK SOH).

Alleen de standaardbibliotheek van Python 3. Getest zonder printer (tests/agent.test.mjs: de bytes in een bestand;
tests/printer.test.py: ESC/POS en een nagebootste netwerkprinter); op een echte printer nog na te kijken: de snijmodus
(PRINTER_CUT) en de breedte op 58 mm (PRINTER_DOTS_58).
"""
import fcntl
import os
import re
import socket
import struct
import threading
import time

ESC = b'\x1b'
# Punten per regel per papierbreedte (8 per mm); 58 mm: veilig smal, in te stellen in de config
DOTS = {80: 576, 58: 384}
# Bit 5: papier op, bit 4: online (selected), bit 3: geen fout (IEEE 1284-status van usblp, LPGETSTATUS)
LPGETSTATUS = 0x060b
MAX_DOTS_HIGH = 40000   # een bon van hoogstens 5 meter
WRITE_TIMEOUT_S = 30


NET_PORT = 9100           # raw printen (JetDirect), bij vrijwel elke netwerk-bonprinter
NET_CONNECT_S = 3
NET_FINISH_S = 5          # na een bon hoogstens zo lang wachten tot de netwerkprinter ophangt
STAR_VENDOR = '0519'      # USB-fabrikantcode van Star Micronics
LANGS = ('star', 'escpos')


def device_path(cfg):
    return os.environ.get('EVX_PI_PRINTER') or cfg.get('PRINTER_DEVICE') or '/dev/usb/lp0'


def network(dev):
    """(host, poort) als de printer op het netwerk staat (PRINTER_DEVICE=host of host:poort of tcp://host:poort), anders None"""
    if dev.startswith('/'):
        return None
    m = re.fullmatch(r'(?:tcp://)?([A-Za-z0-9.-]{1,253})(?::(\d{1,5}))?/?', dev.strip())
    if not m:
        return None
    port = int(m.group(2) or NET_PORT)
    return (m.group(1), port) if 0 < port < 65536 else None


def reachable(dev, timeout=1.5):
    """Of de printer er is: USB-apparaat bestaat, of de netwerkprinter neemt een verbinding aan"""
    net = network(dev)
    if not net:
        return os.path.exists(dev)
    try:
        socket.create_connection(net, timeout=timeout).close()
        return True
    except OSError:
        return False


def vendor(dev, sysfs='/sys'):
    """De USB-fabrikantcode (4 hex) van de printer achter /dev/usb/lpN, of None"""
    base = os.path.join(sysfs, 'class', 'usbmisc', os.path.basename(dev), 'device')
    try:
        p = os.path.join(os.path.dirname(os.path.realpath(base)), 'idVendor')
        with open(p, encoding='ascii', errors='replace') as fh:
            v = fh.read().strip().lower()
        return v if re.fullmatch(r'[0-9a-f]{4}', v) else None
    except OSError:
        return None


def language(cfg, dev, sysfs='/sys'):
    """'star' of 'escpos': PRINTER_LANG in de config, anders Star alleen als de USB-fabrikant Star is"""
    chosen = (os.environ.get('EVX_PI_PRINTER_LANG') or cfg.get('PRINTER_LANG') or '').strip().lower()
    if chosen in LANGS:
        return chosen
    if network(dev):
        return 'escpos'
    return 'star' if vendor(dev, sysfs) == STAR_VENDOR else 'escpos'


def dots_for(width_mm, cfg):
    if width_mm == 58:
        try:
            return max(64, min(576, int(cfg.get('PRINTER_DOTS_58') or DOTS[58]) // 8 * 8))
        except ValueError:
            return DOTS[58]
    return DOTS[80]


def cut_mode(cfg):
    """De snijmodus van Star (FF- en EOT-modus): 13 = gedeeltelijk snijden (standaard), 9 = helemaal; 0 = niet snijden"""
    value = str(cfg.get('PRINTER_CUT') or '13')
    return value if value.isdigit() and len(value) <= 2 else '13'


def model(dev, sysfs='/sys'):
    """Fabrikant en model van de USB-printer achter /dev/usb/lpN (sysfs), of None; een netwerkprinter: zijn adres"""
    net = network(dev)
    if net:
        return ('Netwerkprinter ' + net[0] + ('' if net[1] == NET_PORT else f':{net[1]}'))[:60]
    name = os.path.basename(dev)
    base = os.path.join(sysfs, 'class', 'usbmisc', name, 'device')
    try:
        usb = os.path.dirname(os.path.realpath(base))
        parts = []
        for f in ('manufacturer', 'product'):
            p = os.path.join(usb, f)
            if os.path.exists(p):
                with open(p, encoding='utf-8', errors='replace') as fh:
                    parts.append(fh.read().strip())
        text = ' '.join(x for x in parts if x)
        return text[:60] or None
    except OSError:
        return None


def status_error(dev):
    """Wat de printer zelf meldt (usblp): 'Papier op', 'Printer staat offline', of None (goed, of niet te vragen)"""
    if network(dev):
        return None   # over het netwerk niet te vragen (alleen of hij een verbinding aanneemt)
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        buf = fcntl.ioctl(fd, LPGETSTATUS, struct.pack('i', 0))
        st = struct.unpack('i', buf)[0]
    except OSError:
        return None   # geen usblp (een gewoon bestand in de tests): niet te vragen
    finally:
        os.close(fd)
    if st & 0x20:
        return 'Papier op'
    if not st & 0x10:
        return 'Printer staat offline (klep open?)'
    if not st & 0x08:
        return 'Printer meldt een fout'
    return None


def raster(bits, width_bytes, height, cuts, cut):
    """
    Star Graphic Mode: bits = height regels van width_bytes bytes (1 = zwart, links het hoogste bit); cuts = de regels
    waar een nieuw ticket begint (daar snijden). Lege regels worden overgeslagen (ESC * r Y), een regel stopt na zijn
    laatste zwarte byte.
    """
    out = bytearray()
    out += ESC + b'*rR'                       # raster: standaardinstellingen
    out += ESC + b'*rA'                       # raster aan
    out += ESC + b'*rP0\x00'                  # doorlopend papier (geen paginalengte)
    out += ESC + b'*rF' + cut.encode() + b'\x00'   # bij ESC FF: snijden
    out += ESC + b'*rE' + cut.encode() + b'\x00'   # aan het eind: snijden
    cuts = sorted({c for c in cuts if 0 < c < height})
    skip = 0

    def flush_skip():
        nonlocal skip
        while skip > 0:
            n = min(skip, 255)
            out.extend(ESC + b'*rY' + str(n).encode() + b'\x00')
            skip -= n

    for y in range(height):
        if cuts and y == cuts[0]:
            cuts.pop(0)
            skip = 0                          # wit vóór het snijden hoeft niet
            out.extend(ESC + b'\x0c\x00')     # einde ticket: snijden
        row = bits[y * width_bytes:(y + 1) * width_bytes]
        end = len(row.rstrip(b'\x00'))
        if not end:
            skip += 1
            continue
        flush_skip()
        out.extend(b'b' + bytes((end & 0xff, end >> 8)) + row[:end])
    out += ESC + b'*rB'                       # raster uit: einde (snijden)
    return bytes(out)


def escpos(bits, width_bytes, height, cuts, cut):
    """
    ESC/POS: dezelfde regels als raster() als afbeelding (GS v 0) in stroken van hoogstens 128 regels; witte regels
    als papier doorvoeren (ESC J). Snijden (GS V, eerst door tot het mes): cut '0' niet, '9' helemaal, anders
    gedeeltelijk (zoals PRINTER_CUT bij Star).
    """
    out = bytearray(ESC + b'@')               # printer in de begintoestand
    cuts = sorted({c for c in cuts if 0 < c < height})
    blank = 0
    rows = []

    def flush_rows():
        while rows:
            part = rows[:128]
            del rows[:128]
            n = len(part)
            out.extend(b'\x1dv0\x00' + bytes((width_bytes & 0xff, width_bytes >> 8, n & 0xff, n >> 8)))
            for r in part:
                out.extend(r)

    def flush_blank():
        nonlocal blank
        while blank > 0:
            n = min(blank, 255)
            out.extend(ESC + b'J' + bytes((n,)))
            blank -= n

    def cut_here():
        if cut == '0':
            out.extend(ESC + b'd\x04')       # niet snijden: 4 regels door om af te scheuren
        else:
            out.extend(b'\x1dV' + (b'A' if cut == '9' else b'B') + b'\x00')   # 65 helemaal, 66 gedeeltelijk

    for y in range(height):
        if cuts and y == cuts[0]:
            cuts.pop(0)
            flush_rows()
            blank = 0                         # wit vóór het snijden hoeft niet
            cut_here()
        row = bytes(bits[y * width_bytes:(y + 1) * width_bytes]).ljust(width_bytes, b'\x00')
        if not row.strip(b'\x00'):
            flush_rows()
            blank += 1
            continue
        flush_blank()
        rows.append(row)
    flush_rows()
    cut_here()
    return bytes(out)


def finish(s, wait=NET_FINISH_S):
    """
    Netjes ophangen na een bon: eerst onze kant dicht (de printer ziet het einde van de opdracht), dan lezen wat de
    printer terugstuurt tot hij zelf ophangt (hoogstens wait seconden). Een Star-printer stuurt uit zichzelf zijn status
    (ASB); sluiten met ongelezen bytes is voor Linux een harde reset (RST), en dan liet een TSP100III de bon liggen
    (0.0.30: "Bon geprint", er kwam niets uit). Geeft wat de printer stuurde (hoogstens 4 KB).
    """
    got = bytearray()
    try:
        s.shutdown(socket.SHUT_WR)
    except OSError:
        return bytes(got)
    deadline = time.monotonic() + wait
    while len(got) < 4096:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        s.settimeout(min(left, 1.0))
        try:
            chunk = s.recv(4096)
        except socket.timeout:
            continue
        except OSError:
            break
        if not chunk:
            break   # de printer hing op: alles is binnen
        got += chunk
    return bytes(got)


def write(dev, data, timeout=WRITE_TIMEOUT_S):
    """
    Naar de printer (USB of netwerk); een printer die niets aanneemt (vastgelopen) mag de agent niet ophouden. Geeft
    wat een netwerkprinter terugstuurde (Star: zijn status, star_after()), bij USB b''.
    """
    result = {}
    net = network(dev)

    def go():
        try:
            if net:
                with socket.create_connection(net, timeout=NET_CONNECT_S) as s:
                    s.settimeout(timeout)
                    s.sendall(data)
                    result['reply'] = finish(s)
                result['ok'] = True
                return
            with open(dev, 'wb', buffering=0) as f:
                view = memoryview(data)
                while view:
                    n = f.write(view)
                    view = view[n:]
            result['ok'] = True
        except OSError as e:
            result['error'] = e

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError('Printer reageert niet')
    if 'error' in result:
        raise result['error']
    return result.get('reply', b'')


# --- printers vinden ---
# Elke Pi meldt alle printers die hij vindt (getStatus().printers); EventVOX maakt er één printer van per uid, ook als
# meer Pi's dezelfde netwerkprinter zien. uid: usb:<fabrikant>:<product>:<serienummer> (blijft gelijk op een andere
# Pi of een andere USB-poort), usbport:<serienummer van de Pi>:<poort> zonder serienummer (alleen deze Pi, deze poort),
# net:<MAC-adres> op het netwerk (net:<adres> als het MAC-adres niet te vinden is: een printer achter een router).

CUTS = {'partial': '13', 'full': '9', 'none': '0'}   # EventVOX (cut) -> PRINTER_CUT
SCAN_CONNECT_S = 0.4
SCAN_THREADS = 64
UID_SAFE = re.compile(r'[^A-Za-z0-9._-]')


def _read(path, limit=200):
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            return fh.read(limit).strip()
    except OSError:
        return ''


def _safe(text, n=40):
    return UID_SAFE.sub('', text)[:n]


def usb_printers(sysfs='/sys', devdir='/dev/usb', host=''):
    """
    De printers via USB die de kernel kent (usblp: /sys/class/usbmisc/lpN):
    [{ uid, kind: 'usb', model, device, connected }]. host: het serienummer van deze Pi (voor usbport:)
    """
    base = os.path.join(sysfs, 'class', 'usbmisc')
    try:
        names = sorted(n for n in os.listdir(base) if re.fullmatch(r'lp\d{1,2}', n))
    except OSError:
        return []
    out = []
    for name in names:
        dev = os.path.join(devdir, name)
        try:
            usb = os.path.dirname(os.path.realpath(os.path.join(base, name, 'device')))
        except OSError:
            continue
        vid = _read(os.path.join(usb, 'idVendor')).lower()
        pid = _read(os.path.join(usb, 'idProduct')).lower()
        ser = _safe(_read(os.path.join(usb, 'serial')))
        if re.fullmatch(r'[0-9a-f]{4}', vid) and re.fullmatch(r'[0-9a-f]{4}', pid) and len(ser) >= 4:
            uid = f'usb:{vid}:{pid}:{ser}'
        else:
            uid = f'usbport:{_safe(host, 40) or "pi"}:{_safe(os.path.basename(usb), 40) or name}'
        out.append({'uid': uid, 'kind': 'usb', 'model': model(dev, sysfs), 'device': dev, 'connected': os.path.exists(dev)})
    return out


def scan(hosts, port=NET_PORT, timeout=SCAN_CONNECT_S):
    """De adressen uit hosts die een verbinding aannemen op port (raw printen): netwerkprinters zoeken"""
    found = []
    lock = threading.Lock()
    todo = list(hosts)

    def worker():
        while True:
            with lock:
                if not todo:
                    return
                host = todo.pop()
            try:
                socket.create_connection((host, port), timeout=timeout).close()
            except OSError:
                continue
            with lock:
                found.append(host)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(SCAN_THREADS, len(todo)) or 0)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(found, key=lambda h: [int(x) if x.isdigit() else 0 for x in h.split('.')])


def lan_hosts(ip):
    """De andere adressen in de /24 van ip (een privé-adres); leeg zonder adres"""
    m = re.fullmatch(r'(\d+\.\d+\.\d+)\.(\d+)', ip or '')
    if not m:
        return []
    return [f'{m.group(1)}.{i}' for i in range(1, 255) if str(i) != m.group(2)]


def arp_mac(ip, path='/proc/net/arp'):
    """Het MAC-adres van ip uit de ARP-tabel (na een verbinding staat het erin), of None"""
    try:
        with open(path, encoding='ascii', errors='replace') as fh:
            for line in fh.read(65536).splitlines()[1:]:
                cols = line.split()
                if len(cols) >= 4 and cols[0] == ip:
                    mac = cols[3].lower()
                    if re.fullmatch(r'([0-9a-f]{2}:){5}[0-9a-f]{2}', mac) and mac != '00:00:00:00:00:00':
                        return mac
    except OSError:
        pass
    return None


def http_title(host, port=80, timeout=2):
    """Het model van een netwerkprinter: de <title> van zijn webpagina (de meeste bonprinters hebben er een), of None"""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(b'GET / HTTP/1.0\r\nHost: ' + host.encode('ascii', 'replace') + b'\r\nUser-Agent: EventVOX-Pi\r\n\r\n')
            data = b''
            while len(data) < 65536:
                chunk = s.recv(8192)
                if not chunk:
                    break
                data += chunk
                if b'</title>' in data.lower():
                    break
    except OSError:
        return None
    m = re.search(rb'<title[^>]*>([^<]{1,200})', data, re.I)
    if not m:
        return None
    text = re.sub(r'\s+', ' ', m.group(1).decode('utf-8', 'replace'))
    text = ''.join(c for c in text if c.isprintable()).strip()
    return text[:60] or None


def net_uid(host, mac):
    return 'net:' + (mac if mac else _safe(host.lower(), 100))


# --- kassalade en status over het netwerk ---

# De kassalade aan de printer (de aansluiting "DK"/"drawer kick"): Star: BEL (extern apparaat 1); ESC/POS: ESC p 0 met
# een puls van 50 ms aan en 500 ms uit (25 en 250 keer 2 ms). Vóór de bon gestuurd: de lade gaat open terwijl hij print.
DRAWER = {'star': b'\x07', 'escpos': ESC + b'p\x00\x19\xfa'}
STATUS_READ_S = 1.5


def drawer(lang):
    """De bytes die de kassalade openen ('star' of 'escpos')"""
    return DRAWER['star' if lang == 'star' else 'escpos']


def escpos_status(printer_st, offline_st, paper_st):
    """
    Wat ESC/POS antwoordt op DLE EOT 1, 2 en 4 (één byte elk; bits 1 en 4 altijd 1, 0 en 7 altijd 0): 'Papier op',
    'Klep open', 'Printer staat offline', 'Printer meldt een fout', None (goed), of False (geen geldig antwoord)
    """
    if any(b is None or b & 0x93 != 0x12 for b in (printer_st, offline_st, paper_st)):
        return False
    if paper_st & 0x60 or offline_st & 0x20:
        return 'Papier op'
    if offline_st & 0x04:
        return 'Klep open'
    if offline_st & 0x40:
        return 'Printer meldt een fout'
    if printer_st & 0x08:
        return 'Printer staat offline'
    return None


def star_status(asb):
    """
    De automatische status van Star (ASB, antwoord op ESC ACK SOH): byte 1 de lengte (bit 0 is 1, bits 4 en 7 zijn 0),
    byte 3 klep open (bit 5) en offline (bit 3), byte 4 fouten, byte 6 papier op (bit 3). Zoals escpos_status.
    """
    if not asb or asb[0] & 0x91 != 0x01:
        return False
    size = ((asb[0] >> 2) & 0x08) | ((asb[0] >> 1) & 0x07)
    if size < 6 or len(asb) < size:
        return False
    if asb[5] & 0x08:
        return 'Papier op'
    if asb[2] & 0x20:
        return 'Klep open'
    if asb[3] & 0x68:
        return 'Printer meldt een fout'
    if asb[2] & 0x08:
        return 'Printer staat offline'
    return None


def star_after(reply):
    """
    Wat een Star-printer na de bon meldt: hij stuurt zijn status (ASB) bij de verbinding en bij elke verandering, dus
    de laatste volledige ASB is de stand na de bon. 'Papier op', 'Klep open' of 'Printer meldt een fout', anders None
    (ook als er niets of onzin kwam: een printer die niets terugstuurt, printte gewoon). Offline alleen telt niet: dat
    is een Star even tijdens het snijden.
    """
    last, i = None, 0
    while i < len(reply):
        b = reply[i]
        size = ((b >> 2) & 0x08) | ((b >> 1) & 0x07)
        if b & 0x91 != 0x01 or size < 6 or i + size > len(reply):
            i += 1
            continue
        last = star_status(reply[i:i + size])
        i += size
    return last if last in ('Papier op', 'Klep open', 'Printer meldt een fout') else None


def _recv(sock, n, deadline):
    out = b''
    while len(out) < n:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        sock.settimeout(left)
        try:
            chunk = sock.recv(n - len(out))
        except (socket.timeout, OSError):
            break
        if not chunk:
            break
        out += chunk
    return out


# Merken en typen van bonprinters in de titel van hun webpagina: voor een bonprinter die de statusvraag niet beantwoordt
RECEIPT_TITLE = re.compile(r'star micronics|\btsp ?\d|\btm-?[a-z]?\d|bixolon|\bsrp-|citizen|\bct-[se]\d|sewoo|xprinter|rongta'
                           r'|\bhprt\b|posiflex|bonprinter|receipt|thermal', re.I)


# Kantoor- en multifunctionele printers (MFP) in de titel van hun webpagina. Die krijgen bij het zoeken niets op poort
# 9100, ook geen statusvraag: alles wat daar binnenkomt is voor hen een printopdracht (een MFP wordt er wakker van en
# kalibreert zijn scanner, soms komt er een vel uit). Bonprinters gaan voor (receipt_title); Brother-labelprinters
# (QL-, TD-) en Epson TM horen er niet bij.
OFFICE_TITLE = re.compile(r'laserjet|officejet|deskjet|pagewide|\bhp (color|envy|smart ?tank|neverstop|tango|photosmart)'
                          r'|\bmfc-?[a-z]?\d|\bdcp-?[a-z]?\d|\bhl-?[a-z]?\d|imagerunner|\bir-adv|i-sensys|imageclass|pixma|maxify'
                          r'|remote ui|ricoh|aficio|kyocera|ecosys|taskalfa|command center|xerox|workcentre|versalink'
                          r'|altalink|phaser|bizhub|pagescope|konica|lexmark|syncthru|samsung (xpress|clx|clp|scx|ml-)'
                          r'|\bsharp\b|\boki\b|e-studio|workforce|ecotank|\bwf-\d|\bet-\d|\bl\d{4}\b'
                          r'|\bmfp\b|multifunction|all-in-one', re.I)


def office_title(title):
    """Noemt de webpagina een kantoorprinter of MFP (en geen bonprinter)? Dan stuurt het zoeken hem niets."""
    return bool(title and OFFICE_TITLE.search(title)) and not receipt_title(title)


def receipt_title(title):
    """Lijkt de titel van een webpagina op die van een bonprinter (niet een kantoorprinter)?"""
    return bool(title and RECEIPT_TITLE.search(title))


# Star-modellen in de titel van hun webpagina (TSP100III: "TSP100III Network Utility"; TSP143IIILAN, mC-Print3, SM-L200).
# Een TSP100 kent alleen Star Graphic Mode: ESC/POS laat hij zonder iets te zeggen liggen.
STAR_TITLE = re.compile(r'\bstar\b|star micronics|\btsp ?\d|\bmc-?print|\bmcp ?\d|\bsm-[slt]\d', re.I)


def title_lang(title):
    """'star' als de webpagina een Star-printer noemt, anders None (dan ESC/POS, zoals de meeste andere merken)"""
    return 'star' if title and STAR_TITLE.search(title) else None


def identify(host, port=NET_PORT, timeout=STATUS_READ_S):
    """
    Is wat op host:port een verbinding aanneemt een bonprinter? 'escpos' als hij een geldig antwoord geeft op DLE EOT 1,
    'star' op ESC ACK SOH (ASB), anders None (een kantoorprinter of iets anders op 9100: die krijgt nooit een bon,
    het zouden pagina's onzin worden). Alleen statusvragen, nooit iets dat print.
    """
    for lang, ask in (('escpos', b'\x10\x04\x01'), ('star', ESC + b'\x06\x01')):
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
        except OSError:
            return None
        try:
            deadline = time.monotonic() + timeout
            sock.sendall(ask)
            head = _recv(sock, 1, deadline)
            if not head:
                continue
            if lang == 'escpos':
                if head[0] & 0x93 == 0x12:
                    return 'escpos'
                continue
            size = ((head[0] >> 2) & 0x08) | ((head[0] >> 1) & 0x07)
            if star_status(head + _recv(sock, max(0, size - 1), deadline)) is not False:
                return 'star'
        except OSError:
            continue
        finally:
            sock.close()
    return None


def net_status(dev, lang, timeout=STATUS_READ_S):
    """
    Een netwerkprinter vragen hoe hij ervoor staat (over dezelfde poort als printen): (bereikbaar, fout of None).
    ESC/POS: DLE EOT 1, 2, 4 (realtime, ook midden in een bon). Star: ESC ACK SOH (ASB). Geeft de printer geen geldig
    antwoord (een printer die het niet kent), dan alleen of hij bereikbaar is.
    """
    net = network(dev)
    if not net:
        return os.path.exists(dev), None
    try:
        sock = socket.create_connection(net, timeout=timeout)
    except OSError:
        return False, None
    try:
        deadline = time.monotonic() + timeout
        if lang == 'star':
            sock.sendall(ESC + b'\x06\x01')
            head = _recv(sock, 1, deadline)
            if not head:
                return True, None
            size = ((head[0] >> 2) & 0x08) | ((head[0] >> 1) & 0x07)
            got = star_status(head + _recv(sock, max(0, size - 1), deadline))
        else:
            answers = []
            for n in (1, 2, 4):
                sock.sendall(b'\x10\x04' + bytes([n]))
                b = _recv(sock, 1, deadline)
                answers.append(b[0] if b else None)
                if not b:
                    break
            got = escpos_status(*(answers + [None] * (3 - len(answers))))
        return True, (None if got is False else got)
    except OSError:
        return True, None
    finally:
        sock.close()
