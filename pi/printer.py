"""
EventVOX-Pi: een bonprinter via USB (Star TSP100III, TSP143IIIU). De kassa's van de organisatie sturen hun kassabon naar
EventVOX; de scanterminal haalt hem op en geeft hem met window.WebKiosk.print() aan de agent. De agent tekent de bon in
Chromium (render() in agent.py: zonder scripts en zonder netwerk) en dit bestand maakt er printeropdrachten van.

De TSP100 kent geen tekst, alleen afbeeldingen: Star Graphic Mode (raster), regel voor regel 1 bit per punt, 203 dpi
(8 punten per mm), 576 punten breed op papier van 80 mm (72 mm bedrukbaar). Tussen de tickets (.own in de bon, een
eigen pagina per ticket) snijdt hij (ESC FF NUL met FF-modus snijden), aan het eind ook (EOT-modus).

Alleen de standaardbibliotheek van Python 3. Getest zonder printer (tests/agent.test.mjs: de bytes in een bestand);
op een echte TSP100III nog na te kijken: de snijmodus (PRINTER_CUT) en de breedte op 58 mm (PRINTER_DOTS_58).
"""
import fcntl
import os
import struct
import threading

ESC = b'\x1b'
# Punten per regel per papierbreedte (8 per mm); 58 mm: veilig smal, in te stellen in de config
DOTS = {80: 576, 58: 384}
# Bit 5: papier op, bit 4: online (selected), bit 3: geen fout (IEEE 1284-status van usblp, LPGETSTATUS)
LPGETSTATUS = 0x060b
MAX_DOTS_HIGH = 40000   # een bon van hoogstens 5 meter
WRITE_TIMEOUT_S = 30


def device_path(cfg):
    return os.environ.get('EVX_PI_PRINTER') or cfg.get('PRINTER_DEVICE') or '/dev/usb/lp0'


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
    """Fabrikant en model van de USB-printer achter /dev/usb/lpN (sysfs), of None"""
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


def write(dev, data, timeout=WRITE_TIMEOUT_S):
    """Naar de printer; een printer die niets aanneemt (vastgelopen) mag de agent niet ophouden"""
    result = {}

    def go():
        try:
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
