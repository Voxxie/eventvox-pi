#!/usr/bin/env python3
"""printer.py zonder printer: netwerkadressen, Star of ESC/POS, de ESC/POS-bytes en printen naar een netwerkprinter
(een nagebootste printer op 127.0.0.1)."""
import os
import socket
import sys
import tempfile
import threading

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
