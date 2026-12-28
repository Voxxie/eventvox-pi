#!/usr/bin/env python3
"""printer.py zonder printer: netwerkadressen, Star of ESC/POS, de ESC/POS-bytes en printen naar een netwerkprinter
(een nagebootste printer op 127.0.0.1)."""
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'pi'))
import printer  # noqa: E402

os.environ.pop('EVX_PI_PRINTER_LANG', None)


def check(cond, what):
    if not cond:
        print('FOUT', what)
        sys.exit(1)
    print('ok  ', what)


# --- adressen ---
check(printer.network('/dev/usb/lp0') is None, 'een pad is USB')
check(printer.network('192.168.1.60') == ('192.168.1.60', 9100), 'alleen een adres: poort 9100')
check(printer.network('192.168.1.60:9101') == ('192.168.1.60', 9101), 'adres met poort')
check(printer.network('tcp://bon-bar.local:9100') == ('bon-bar.local', 9100), 'tcp:// en een naam')
for bad in ('192.168.1.60:0', '192.168.1.60:70000', 'host;rm -rf /', 'a b', 'http://x/y'):
    check(printer.network(bad) is None, f'geen netwerkprinter: {bad!r}')
check(printer.model('192.168.1.60', '/nergens') == 'Netwerkprinter 192.168.1.60', 'model van een netwerkprinter')
check(printer.status_error('192.168.1.60') is None, 'netwerkprinter: geen usblp-status')

# --- taal ---
with tempfile.TemporaryDirectory() as d:
    usb = os.path.join(d, 'devices', 'usb1', '1-1')
    os.makedirs(os.path.join(usb, '1-1:1.0'))
    os.makedirs(os.path.join(d, 'class', 'usbmisc', 'lp0'))
    os.symlink(os.path.join(usb, '1-1:1.0'), os.path.join(d, 'class', 'usbmisc', 'lp0', 'device'))
    with open(os.path.join(usb, 'idVendor'), 'w') as f:
        f.write('0519\n')
    check(printer.language({}, '/dev/usb/lp0', d) == 'star', 'USB van Star: Star Graphic Mode')
    with open(os.path.join(usb, 'idVendor'), 'w') as f:
        f.write('04B8\n')
    check(printer.language({}, '/dev/usb/lp0', d) == 'escpos', 'USB van Epson: ESC/POS')
    check(printer.language({'PRINTER_LANG': 'star'}, '/dev/usb/lp0', d) == 'star', 'PRINTER_LANG gaat voor')
    check(printer.language({'PRINTER_LANG': 'iets'}, '/dev/usb/lp0', d) == 'escpos', 'onbekende PRINTER_LANG: automatisch')
check(printer.language({}, '/dev/usb/lp0', '/nergens') == 'escpos', 'onbekende fabrikant: ESC/POS (de meeste printers)')
check(printer.language({}, '10.0.0.5', '/nergens') == 'escpos', 'netwerkprinter: ESC/POS')
check(printer.language({'PRINTER_LANG': 'Star'}, '10.0.0.5') == 'star', 'Star op het netwerk met PRINTER_LANG=star')

# --- ESC/POS-bytes ---
W = 2   # 16 punten breed
rows = [b'\x00\x00'] * 3 + [b'\xff\x01'] * 2 + [b'\x00\x00'] * 300 + [b'\x80\x00'] * 200 + [b'\x00\x00'] * 4
bits = b''.join(rows)
out = printer.escpos(bits, W, len(rows), [305], '13')
check(out.startswith(b'\x1b@'), 'ESC @ eerst')
check(out.startswith(b'\x1b@\x1bJ\x03\x1dv0\x00\x02\x00\x02\x00\xff\x01\xff\x01'), 'wit als doorvoer (ESC J), dan een strook')
check(b'\x1bJ\xff\x1bJ\x2d' not in out and out.count(b'\x1dVB\x00') == 2, 'wit vóór het snijden overgeslagen, twee keer snijden')
check(out.endswith(b'\x1dVB\x00'), 'gedeeltelijk snijden aan het eind')
check(out.count(b'\x1dv0\x00') == 3, '200 regels in stroken van hoogstens 128')
check(printer.escpos(bits, W, len(rows), [], '9').endswith(b'\x1dVA\x00'), "PRINTER_CUT=9: helemaal snijden")
check(printer.escpos(bits, W, len(rows), [], '0').endswith(b'\x1bd\x04'), "PRINTER_CUT=0: niet snijden, doorvoeren")

# --- netwerkprinter ---
srv = socket.socket()
srv.bind(('127.0.0.1', 0))
srv.listen(5)
port = srv.getsockname()[1]
got = []


def serve():
    while True:
        try:
            c, _ = srv.accept()
        except OSError:
            return
        data = b''
        while True:
            chunk = c.recv(65536)
            if not chunk:
                break
            data += chunk
        got.append(data)
        c.close()


threading.Thread(target=serve, daemon=True).start()
dev = f'127.0.0.1:{port}'
check(printer.reachable(dev), 'netwerkprinter bereikbaar')
printer.write(dev, out)
for _ in range(50):
    if any(got):
        break
    threading.Event().wait(0.05)
check(out in got, 'de bon komt in één verbinding bij de printer aan')

# Een Star-printer (TSP100III) stuurt bij de verbinding uit zichzelf zijn status (ASB) en leest wat later. De Pi moet
# netjes ophangen: sluiten met die ongelezen status is een harde reset (RST), en dan gaat de bon verloren.
star_srv = socket.socket()
star_srv.bind(('127.0.0.1', 0))
star_srv.listen(1)
star_got = []


def serve_star():
    c, _ = star_srv.accept()
    c.sendall(b'\x23\x86\x00\x00\x00\x00\x00\x00\x00')   # ASB: 9 bytes status
    threading.Event().wait(0.4)                                  # de printer is nog even bezig
    data = b''
    try:
        while True:
            chunk = c.recv(65536)
            if not chunk:
                break
            data += chunk
    except ConnectionResetError:
        data += b'<RST>'
    star_got.append(data)
    c.close()


threading.Thread(target=serve_star, daemon=True).start()
# Groter dan wat de buffers van het netwerk vasthouden: een deel staat nog bij de Pi als hij ophangt (een lange bon
# naar een trage printer)
big = out * (4 * 1024 * 1024 // len(out) + 1)
t0 = time.monotonic()
star_reply = printer.write(f'127.0.0.1:{star_srv.getsockname()[1]}', big)
for _ in range(50):
    if star_got:
        break
    threading.Event().wait(0.05)
check(star_got == [big], 'Star-printer met eigen status: de hele bon komt aan, geen harde reset')
check(time.monotonic() - t0 < 3, 'ophangen wacht niet langer dan nodig (de printer hangt zelf op)')
check(star_reply == b'\x23\x86\x00\x00\x00\x00\x00\x00\x00', 'write() geeft wat de printer terugstuurde (zijn status)')
star_srv.close()
try:
    srv.shutdown(socket.SHUT_RDWR)
except OSError:
    pass
srv.close()
check(not printer.reachable(dev), 'printer weg: niet bereikbaar')
try:
    printer.write(dev, b'x')
    check(False, 'printen naar een printer die er niet is')
except OSError:
    check(True, 'printen naar een printer die er niet is: een fout (de agent meldt "Netwerkprinter niet bereikbaar")')

# --- printers vinden ---
with tempfile.TemporaryDirectory() as d:
    def usb_dev(lp, port, vid, pid, serial, product):
        usb = os.path.join(d, 'devices', 'usb1', port)
        os.makedirs(os.path.join(usb, port + ':1.0'))
        os.makedirs(os.path.join(d, 'class', 'usbmisc', lp))
        os.symlink(os.path.join(usb, port + ':1.0'), os.path.join(d, 'class', 'usbmisc', lp, 'device'))
        for name, value in (('idVendor', vid), ('idProduct', pid), ('serial', serial), ('product', product)):
            if value is not None:
                with open(os.path.join(usb, name), 'w') as f:
                    f.write(value + '\n')
        open(os.path.join(d, lp), 'w').close()

    usb_dev('lp0', '1-1.2', '04B8', '0e28', 'X5ZK012345', 'TM-T20III')
    usb_dev('lp1', '1-1.3', '0519', '0003', None, 'TSP143IIIU')   # zonder serienummer
    os.makedirs(os.path.join(d, 'class', 'usbmisc', 'hiddev0'))  # geen printer
    found = printer.usb_printers(d, d, 'pi-serial 01')
    check([p['uid'] for p in found] == ['usb:04b8:0e28:X5ZK012345', 'usbport:pi-serial01:1-1.3'],
          'twee USB-printers: op serienummer, en zonder serienummer op de poort van deze Pi')
    check(found[0]['device'] == os.path.join(d, 'lp0') and found[0]['connected'] and found[0]['model'] == 'TM-T20III', 'apparaat, aangesloten, model')
    os.remove(os.path.join(d, 'lp1'))
    check(not printer.usb_printers(d, d, 'x')[1]['connected'], 'apparaat weg: niet aangesloten')
check(printer.usb_printers('/nergens') == [], 'geen usbmisc: geen printers')

check(printer.lan_hosts('192.168.1.50')[:2] == ['192.168.1.1', '192.168.1.2'] and len(printer.lan_hosts('192.168.1.50')) == 253
      and '192.168.1.50' not in printer.lan_hosts('192.168.1.50'), 'de /24 van de Pi, zonder zichzelf')
check(printer.lan_hosts(None) == [], 'zonder adres: niets afzoeken')

with tempfile.TemporaryDirectory() as d:
    arp = os.path.join(d, 'arp')
    with open(arp, 'w') as f:
        f.write('IP address       HW type     Flags       HW address            Mask     Device\n'
                '192.168.1.60     0x1         0x2         00:11:62:AA:BB:CC     *        eth0\n'
                '192.168.1.61     0x1         0x0         00:00:00:00:00:00     *        eth0\n')
    check(printer.arp_mac('192.168.1.60', arp) == '00:11:62:aa:bb:cc', 'MAC-adres uit de ARP-tabel')
    check(printer.arp_mac('192.168.1.61', arp) is None, 'onvolledig: geen MAC-adres')
    check(printer.arp_mac('192.168.1.6', arp) is None, 'niet in de tabel')
check(printer.net_uid('192.168.1.60', '00:11:62:aa:bb:cc') == 'net:00:11:62:aa:bb:cc', 'uid op MAC-adres')
check(printer.net_uid('Bon-Bar.local', None) == 'net:bon-bar.local', 'zonder MAC-adres: op adres')

# Zoeken: twee "printers" op 127.0.0.1 en 127.0.0.2 (dezelfde poort), 127.0.0.3 neemt niets aan
servers = []
for host in ('127.0.0.1', '127.0.0.2'):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((host, 0 if not servers else servers[0].getsockname()[1]))
    s.listen(5)
    servers.append(s)
sport = servers[0].getsockname()[1]
check(printer.scan(['127.0.0.3', '127.0.0.2', '127.0.0.1'], sport) == ['127.0.0.1', '127.0.0.2'], 'zoeken: wie een verbinding aanneemt, op volgorde')
for s in servers:
    s.close()

# Het model van een netwerkprinter: de <title> van zijn webpagina
web = socket.socket()
web.bind(('127.0.0.1', 0))
web.listen(1)


def serve_web():
    c, _ = web.accept()
    c.recv(4096)
    c.sendall(b'HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n<html><head><TITLE>\n  Star TSP143IIILAN \x07</TITLE></head></html>')
    c.close()


threading.Thread(target=serve_web, daemon=True).start()
check(printer.http_title('127.0.0.1', web.getsockname()[1]) == 'Star TSP143IIILAN', 'model uit de webpagina')
web.close()
check(printer.http_title('127.0.0.1', 1, timeout=0.5) is None, 'geen webpagina: geen model')
check(printer.CUTS == {'partial': '13', 'full': '9', 'none': '0'}, 'snijden uit EventVOX')

# --- kassalade en status ---
check(printer.drawer('star') == b'\x07', 'Star: BEL opent de lade')
check(printer.drawer('escpos') == b'\x1bp\x00\x19\xfa', 'ESC/POS: ESC p 0, 50 en 500 ms')
check(printer.drawer(None) == printer.drawer('escpos'), 'onbekend: ESC/POS')
check(printer.escpos_status(0x12, 0x12, 0x12) is None, 'ESC/POS: alles goed')
check(printer.escpos_status(0x12, 0x12, 0x72) == 'Papier op', 'ESC/POS: papier op (DLE EOT 4)')
check(printer.escpos_status(0x12, 0x16, 0x12) == 'Klep open', 'ESC/POS: klep open (DLE EOT 2)')
check(printer.escpos_status(0x1a, 0x12, 0x12) == 'Printer staat offline', 'ESC/POS: offline (DLE EOT 1)')
check(printer.escpos_status(0x12, 0x52, 0x12) == 'Printer meldt een fout', 'ESC/POS: fout')
check(printer.escpos_status(0x41, 0x12, 0x12) is False and printer.escpos_status(0x12, None, None) is False, 'ESC/POS: geen geldig antwoord')
asb = bytearray([0x23, 0x86, 0, 0, 0, 0, 0, 0, 0])   # 9 bytes
check(printer.star_status(bytes(asb)) is None, 'Star: alles goed')
asb[5] = 0x08
check(printer.star_status(bytes(asb)) == 'Papier op', 'Star: papier op')
asb[5] = 0
asb[2] = 0x20
check(printer.star_status(bytes(asb)) == 'Klep open', 'Star: klep open')
check(printer.star_status(b'\x23\x86\x00') is False and printer.star_status(b'Hello') is False and printer.star_status(b'') is False, 'Star: geen geldig antwoord')

# Na de bon (star_after): de laatste volledige ASB telt, ruis en halve stukken worden overgeslagen
ok_asb = bytes([0x23, 0x86, 0, 0, 0, 0, 0, 0, 0])
paper_out = bytes([0x23, 0x86, 0, 0, 0, 0x08, 0, 0, 0])
offline = bytes([0x23, 0x86, 0x08, 0, 0, 0, 0, 0, 0])
check(printer.star_after(b'') is None and printer.star_after(b'onzin') is None, 'Star na de bon: niets of onzin is geen fout')
check(printer.star_after(ok_asb + paper_out) == 'Papier op', 'Star na de bon: papier op aan het eind')
check(printer.star_after(paper_out + ok_asb) is None, 'Star na de bon: papier op, daarna weer goed: geen fout')
check(printer.star_after(b'\x00' + paper_out + ok_asb[:4]) == 'Papier op', 'Star na de bon: ruis ervoor, half stuk erna')
check(printer.star_after(ok_asb + offline) is None, 'Star na de bon: alleen offline (even bij het snijden) is geen fout')

status_srv = socket.socket()
status_srv.bind(('127.0.0.1', 0))
status_srv.listen(5)
status_port = status_srv.getsockname()[1]
answers = {'escpos': lambda q: bytes([0x72 if q[2] == 4 else 0x12]), 'star': lambda q: bytes([0x23, 0x86, 0x20, 0, 0, 0, 0, 0, 0]), 'stil': lambda q: b''}
mode = {'now': 'escpos'}


def serve_status():
    while True:
        try:
            c, _ = status_srv.accept()
        except OSError:
            return
        try:
            while True:
                q = c.recv(16)
                if not q:
                    break
                c.sendall(answers[mode['now']](q))
        except OSError:
            pass   # de Pi sloot de verbinding (zoeken: geen bonprinter)
        c.close()


threading.Thread(target=serve_status, daemon=True).start()
dev = f'127.0.0.1:{status_port}'
check(printer.net_status(dev, 'escpos') == (True, 'Papier op'), 'netwerk ESC/POS: papier op')
mode['now'] = 'star'
check(printer.net_status(dev, 'star') == (True, 'Klep open'), 'netwerk Star (ASB): klep open')
mode['now'] = 'stil'
check(printer.net_status(dev, 'escpos', timeout=0.3) == (True, None), 'geen antwoord: alleen bereikbaar')
# Bonprinter of niet (netwerk zoeken): een geldig antwoord op de statusvraag
mode['now'] = 'escpos'
check(printer.identify('127.0.0.1', status_port) == 'escpos', 'zoeken: ESC/POS antwoordt op DLE EOT 1')
answers['star-only'] = lambda q: answers['star'](q) if q.startswith(b'\x1b\x06\x01') else b''
mode['now'] = 'star-only'
check(printer.identify('127.0.0.1', status_port, timeout=0.3) == 'star', 'zoeken: Star antwoordt op ESC ACK SOH')
mode['now'] = 'stil'
check(printer.identify('127.0.0.1', status_port, timeout=0.3) is None, 'zoeken: geen antwoord is geen bonprinter')
answers['kantoor'] = lambda q: b'@PJL INFO STATUS\r\n'
mode['now'] = 'kantoor'
check(printer.identify('127.0.0.1', status_port, timeout=0.3) is None, 'zoeken: een ander antwoord is geen bonprinter')
check(printer.identify('127.0.0.1', 1, timeout=0.3) is None, 'zoeken: niet bereikbaar')
for t in ('Star Micronics TSP143IIILAN', 'EPSON TM-m30III', 'TM-T20III', 'BIXOLON SRP-350plusIII', 'Xprinter XP-Q80'):
    check(printer.receipt_title(t), f'webpagina van een bonprinter: {t}')
for t in ('HP LaserJet Pro M404', 'EPSON WF-3820 Series', 'Brother MFC-L2710DW', 'Canon iR-ADV C3530', None, ''):
    check(not printer.receipt_title(t), f'webpagina van een kantoorprinter: {t!r}')
# Kantoorprinter of MFP op de webpagina: bij het zoeken niets op 9100 (ook geen statusvraag)
for t in ('HP LaserJet Pro MFP M428fdw', 'HP Color LaserJet Pro M454dw', 'HP OfficeJet Pro 9010 series', 'EPSON WF-3820 Series',
          'EPSON ET-2850 Series', 'Brother MFC-L2710DW series', 'Brother DCP-L2530DW', 'Brother HL-L2350DW series',
          'Remote UI: Portal: imageRUNNER ADVANCE', 'Canon iR-ADV C3530', 'KYOCERA ECOSYS M2540dn', 'Command Center RX',
          'Xerox VersaLink C405', 'Web Image Monitor - RICOH IM C3000', 'bizhub C258', 'Lexmark MX521', 'SyncThru Web Service',
          'Samsung Xpress M2070', 'TOSHIBA e-STUDIO2505AC', 'EPSON L3150 Series'):
    check(printer.office_title(t), f'webpagina van een kantoorprinter of MFP: {t}')
for t in ('Star Micronics TSP143IIILAN', 'EPSON TM-m30III', 'TM-T20III', 'BIXOLON SRP-350plusIII', 'Xprinter XP-Q80',
          'Xprinter XP-365B', 'XP-365B', 'TSP100III Network Utility', 'Brother QL-820NWB', 'Brother TD-4550DNWB', 'mC-Print3',
          'Epson TM-L90', 'Citizen CT-S310II', 'Thermal Receipt Printer', 'Home', None, ''):
    check(not printer.office_title(t), f'geen kantoorprinter (wel vragen): {t!r}')
# Geen antwoord op de statusvraag: de taal uit het model op de webpagina (een TSP100III kent alleen Star Graphic Mode)
for t in ('TSP100III Network Utility', 'Star TSP143IIILAN', 'Star Micronics TSP654II', 'mC-Print3', 'SM-L200'):
    check(printer.title_lang(t) == 'star', f'Star uit de webpagina: {t}')
for t in ('EPSON TM-m30III', 'TM-T20III', 'BIXOLON SRP-350plusIII', 'Xprinter XP-Q80', 'Thermal Receipt Printer', None, ''):
    check(printer.title_lang(t) is None, f'geen Star (dus ESC/POS): {t!r}')
status_srv.close()
check(printer.net_status('127.0.0.1:1', 'escpos', timeout=0.3) == (False, None), 'niet bereikbaar')
