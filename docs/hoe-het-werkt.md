# Hoe het werkt

```
 scherm ── labwc ── Chromium (kiosk) ── scanterminal van EventVOX ── heartbeat ──► EventVOX
                       │ debugpoort 127.0.0.1:9222        ▲ window.WebKiosk
                       ▼                                  │
                    agent.py ──────────────────────────────┘
                       │ sudo (alleen reboot, update, wifi en ssh)
                       ▼
                 eventvox-pi-root ──► systemctl reboot / eventvox-pi-update.service (update.sh) / wifi.py (nmcli) / ssh.py
```

- **labwc** (Wayland) start na het automatisch inloggen op het scherm en start **`kiosk.sh`**: Chromium als kiosk op de
  scanterminal, met het serienummer in het adres. Stopt Chromium, dan start hij binnen een paar seconden opnieuw (een
  onverwachte stop telt als crash).
- De **agent** (`agent.py`, gebruikersdienst `eventvox-pi-agent`) verbindt met de debugpoort van Chromium. Die luistert
  alleen op de Pi zelf, niet op het netwerk. De agent zet in de scanterminal `window.WebKiosk` (`bridge.js`): dezelfde
  koppeling als de kiosk-app op een Zebra. De scanterminal geeft daarmee bij elke heartbeat de staat van de Pi mee aan
  EventVOX, en geeft opdrachten en instellingen uit EventVOX door aan de agent.
- Herstarten, bijwerken, wifi en SSH-sleutels gaan als root via **`eventvox-pi-root`**, het enige wat de agent met sudo mag.
- **`ssh.py`** zet de SSH-sleutels uit EventVOX in een eigen blok van `~/.ssh/authorized_keys`; andere sleutels blijven.
- **`wifi.py`** zet de wifi-netwerken uit EventVOX (verbindingen `evx-…` in NetworkManager). De lijst komt via stdin,
  nooit in een bestand; het script controleert hem streng en raakt alleen zijn eigen `evx-`-verbindingen aan.
- **`update.sh`** werkt bij (zie [bijwerken](bijwerken-en-releases.md)).

## Op de Pi

| Pad | Wat |
|---|---|
| `/opt/eventvox-pi/` | `agent.py`, `bridge.js`, `locate.js` (Zoek mij), `kiosk.sh`, `update.sh`, `cleanup.sh` (wekelijks opruimen), `wifi.py`, `ssh.py`, `VERSION` (alles van root, niet te wijzigen door de kiosk-gebruiker) |
| `/usr/local/sbin/eventvox-pi-root` | Herstarten, bijwerken, wifi en SSH-sleutels als root |
| `/etc/eventvox-pi/config` | Het adres (`URL`), de kiosk-gebruiker (`KIOSK_USER`) en eventueel `HDMI_AUDIO=0` (geluid niet naar HDMI) |
| `/var/lib/eventvox-pi/` | De staat: uitgevoerde opdrachten, instellingen uit EventVOX, `log.txt`, de uitkomst van het bijwerken en van wifi (zonder wachtwoorden) |
| `~/.config/eventvox-kiosk/` | Het Chromium-profiel (hier bewaart de scanterminal zijn koppeling met EventVOX) |
| `/etc/sudoers.d/zz-eventvox-pi` | Wat de agent als root mag (`zz-`: als laatste gelezen, zodat geen ander bestand alsnog een wachtwoord vraagt) |

## Wat het installatiescript nog meer doet

- Geen vertaalbalk, inlog- of wachtwoordvragen in Chromium (policy)
- Een rustige opstart met het **EventVOX-logo** (`splash.py`, `eventvox-pi-splash.service`): zodra Linux draait (zo'n
  5 tot 8 seconden na het aanzetten) staat het logo op het scherm tot de scanterminal verschijnt, en ook bij afsluiten en
  herstarten. Het gaat rechtstreeks naar de framebuffer en raakt de opstart niet (geen initramfs, `config.txt` of
  `cmdline.txt`): lukt het niet, dan is er gewoon geen logo. De eerste seconden na het aanzetten blijven zwart (de Pi
  en de kernel; dat kan alleen via de initramfs, en dat risico nemen we bewust niet). Het logo is `pi/logo.tga`
  (24-bit TGA, ongecomprimeerd); per schermformaat wordt het één keer omgezet en bewaard in `/var/cache/eventvox-pi`.
  Onder het logo loopt een **voortgangsbalk** (`eventvox-pi-splash-progress.service`): de Pi onthoudt hoe lang het
  opstarten de vorige keer duurde (`/var/cache/eventvox-pi/boot-seconds`) en vult de balk in die tijd. Weet hij het niet
  (de eerste keer) of duurt het langer dan de vorige keer, dan schuift er een blokje heen en weer: hij is nog bezig.
  Zodra de kiosk er is, is de balk vol. Onderaan staat klein het versienummer van EventVOX-Pi.
- NumLock aan in labwc (veel NFC-lezers en scanners typen hun cijfers op het numerieke toetsenblok)
- Een bonprinter via USB is van de kiosk-gebruiker (udev-regel `70-eventvox-pi-printer.rules` en de groep `lp`), zodat
  de agent erop print. De agent tekent elke bon in een tabblad op de achtergrond van Chromium (zonder scripts en zonder
  netwerk, in de printweergave), zet hem om naar 1 bit per punt en stuurt hem in Star Graphic Mode (raster) of als
  ESC/POS-afbeelding (`GS v 0`) naar de printer die EventVOX bij de bon noemt (`/dev/usb/lpN`, of een netwerkprinter
  op poort 9100) (`printer.py`). Star of ESC/POS: wat in EventVOX gekozen is, anders `PRINTER_LANG`, anders via USB de
  fabrikant (Star: 0519), op het netwerk het antwoord op de statusvraag of het model op zijn webpagina (`title_lang`: TSP,
  mC-Print, SM-; een TSP100III antwoordt niet en kent alleen Star). De agent meldt alle printers die hij vindt (`getStatus().printers`): USB via sysfs (uid op
  fabrikant, product en serienummer), en op het netwerk (alleen met de kiosk-instelling `printer_scan`, standaard uit):
  bij het starten (en het aanzetten) en op verzoek (*Printers zoeken* in EventVOX) de /24 van de Pi op poort 9100 (een verbinding
  openen en meteen sluiten, niets sturen). Eerst de titel van zijn webpagina: noemt die een kantoorprinter of
  multifunctional (HP LaserJet/OfficeJet, Brother MFC/DCP/HL, Canon, Ricoh, Kyocera, Xerox, bizhub, Lexmark, Epson
  WorkForce/EcoTank, …), dan krijgt hij niets op 9100, ook geen statusvraag (*Geen bonprinter op … (kantoorprinter, niets
  gestuurd)*): daar is alles een printopdracht, en een MFP werd er wakker van en kalibreerde zijn scanner.
  Wat poort 9100 openheeft telt alleen mee als het een bonprinter is: het
  beantwoordt de statusvraag (ESC/POS `DLE EOT 1`, Star `ESC ACK SOH`; dat antwoord bepaalt ook Star of ESC/POS als
  EventVOX en de config niets kiezen) of de titel van zijn webpagina noemt een bonprinter (Star, Epson TM, Bixolon, …).
  Een kantoorprinter krijgt zo nooit een bon (dat zou pagina's onzin geven); in het logboek *Geen bonprinter op …*,
  een uur niet opnieuw gevraagd. Het MAC-adres uit de ARP-tabel, het model uit de titel van de webpagina van de
  printer; gevonden printers elke 20 s nagaan. Met een printer aangesloten luistert de agent op het lokale netwerk op poort 8787
  (`WAKE_PORT` in `/etc/eventvox-pi/config`, 0 = uit) naar `/wake`: een kassa wekt zo de scanterminal, die dan meteen
  de bonnen ophaalt. Ook `https://<ip>:8787/wake` (Safari, Firefox): het begin van een TLS-verbinding (eerste byte 0x16)
  is het seintje, daarna gaat de verbinding dicht (geen certificaat, niets gelezen). De directe lijn (WebRTC) tussen
  kassa en scanterminal zit in de scanterminal zelf (de website), niet in de agent. Meer kan die poort niet (geen bon, geen gegevens, hoogstens een paar keer per seconde); de Pi meldt
  zijn adres (alleen een privé-adres) aan EventVOX
- Geen meldingen op het scherm, het scherm gaat nooit uit, geluid via HDMI (`kiosk.sh` kiest bij elke start
  de HDMI-geluidskaart van het aangesloten scherm)
- Eigen naam en SSH-sleutels per Pi (`eventvox-<serienummer>`), ook als je een SD-kaart kloont
  (`/usr/local/sbin/eventvox-pi-identity`, bij elke start). Op een pc zet hij daar ook het serienummer uit het BIOS
  (alleen root kan dat lezen) in `/var/lib/eventvox-pi/serial`, voor de agent en `kiosk.sh`
- Automatische beveiligingsupdates
- **Onderhoud** (ook bij bijwerken):
  - elke week, in de nacht van zondag op maandag (`eventvox-pi-cleanup.timer`, `cleanup.sh`): oude pakketten en
    apt-downloads, crashdumps, tijdelijke bestanden ouder dan een week en oude logboeken weg; de uitkomst staat in de
    Diagnose (*Onderhoud*);
  - **minder schrijven naar de SD-kaart** (de kaart gaat langer mee): het systeemlogboek en de cache van Chromium staan in
    het geheugen, niet op de kaart; na een herstart is het systeemlogboek weg (het logboek voor de Diagnose blijft). `/tmp`
    staat al in het geheugen en Raspberry Pi OS schrijft geen leestijden (`noatime`);
  - na het bijwerken de gedownloade pakketten weg;
  - diensten die een kiosk niet gebruikt uit (ModemManager, printen) en `cloud-init` na de eerste start; Bluetooth blijft
    aan (voor Bluetooth-scanners);
  - Chromium: cache hoogstens 32 MB (in het geheugen), geen eigen onderdelen-updates op de achtergrond.
- Wat het bewust **niet** doet: overklokken, `config.txt`, `cmdline.txt` of de initramfs wijzigen bij bijwerken. De SD-kaart
  vergroot Raspberry Pi OS zelf bij de eerste start tot de hele kaart; in EventVOX zie je vrije ruimte en totaal.
- Raspberry Pi Connect
