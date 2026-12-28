# EventVOX-Pi: instructies voor agents

Een Raspberry Pi als EventVOX-scanterminal (`https://eventvox.nl/scanterminal/?serial=…`, Voxxie/eventvox-frontend
`public/scanterminal/`), op afstand te zien en te bedienen vanuit EventVOX. Teksten voor gebruikers en commentaar in de code
zijn **Nederlands**. Handleiding: `docs/` (werk die bij bij elke zichtbare wijziging).

## Harde regels
1. **Openbaar**: nooit wachtwoorden, wifi-sleutels, Connect auth keys of tokens in git, ook niet als voorbeeld.
2. **`update.json`** blijft op dezelfde plek (`releases/latest/download/update.json`, `releases/download/beta/update.json`)
   en in hetzelfde formaat `{ versionCode, versionName, url, sha256, notes }`: velden erbij mag, eruit of hernoemen nooit.
3. **versionCode stijgt altijd**: tag `vMAJOR.MINOR.PATCH` (MINOR, PATCH 0–99) → `MAJOR*10000+MINOR*100+PATCH`. Lokaal
   `0.0.0-dev` (0).
4. **Elke oudere versie werkt rechtstreeks bij naar de nieuwste**: `pi/update.sh` van een oude versie pakt het pakket uit
   en draait `eventvox-pi/install.sh --update` daaruit. Houd die indeling van het pakket (`release.yml`) en die aanroep
   werkend; `--update` behoudt `/etc/eventvox-pi/config` en `/var/lib/eventvox-pi` (oude sleutels in `state.json` blijven
   geldig, ontbrekende krijgen een standaard).
5. **`window.WebKiosk`** (`pi/bridge.js`) volgt het contract van de kiosk-app (Voxxie/eventvox-kioskapp, AGENTS.md):
   alleen toevoegen. `getStatus()` geeft `app: 'pi'` en `pi { model, temperature_c, undervoltage, undervoltage_seen,
   throttled, disk_free_mb, disk_total_mb }`, `ethernet { connected, speed_mbps }` en `uplink` (`ethernet`|`wifi`); `getNetwork()` geeft `{ uplink, ethernet }` (de scanterminal toont via de kabel een kabel-icoon). De backend (`Helpers\Terminals::kioskStatus`) laat onbekende velden vallen: een nieuw veld
   eerst daar, dan in de frontend. Ook `wifi_version` (altijd, ook leeg) en `wifi_result`; `setWifiProfiles(json)` zet de
   wifi-netwerken uit EventVOX; `ssh_version`/`ssh_result` en `setSshKeys(json)` de SSH-sleutels van de beheerders. Opdrachten: `reload`, `restart` (browser), `reboot`, `update` (alles: EventVOX-Pi en apt, herstart bij iets nieuws), `update_app` (alleen EventVOX-Pi: agent en browser opnieuw, geen herstart), `locate`, `refresh_screen` (Scherm opfrissen, `pi/refresh.js`), `scan_printers` (nu netwerkprinters zoeken), `connect_signin`, `connect_signout`.
   `connect { installed, signed_in, verify_url?, verify_until? }`: Raspberry Pi Connect; de koppellink alleen zolang hij
   op goedkeuring wacht en nooit in het logboek.
   Bonprinter (`pi/printer.py`): `print(json { id, document, width_mm, printer? { uid, lang, cut }, drawer? })` print een kassabon
   op de printer met dat uid (alleen een printer die de Pi zelf kent, nooit een apparaat uit EventVOX; zonder `printer` of
   met `legacy:`: de printer uit de config of de eerste die hij ziet) via USB (`/dev/usb/lpN`) of het netwerk (9100), in
   Star Graphic Mode of ESC/POS (`GS v 0`; `lang` uit EventVOX, anders `PRINTER_LANG`, anders USB-fabrikant 0519 = Star,
   de rest ESC/POS), het antwoord als event `webkiosk-print { id, ok, error? }`; `drawer: true` opent eerst de kassalade
   (Star BEL, ESC/POS `ESC p 0`), `document: null` met `drawer`: alleen de lade; `hasPrinter()`;
   `getStatus().printers [{ uid, kind usb|network, model?, address?, device, connected, error? }]` (hoogstens 16; `error`
   ook wat de printer zelf meldt, elke 20 s gevraagd: USB via usblp, netwerk ESC/POS `DLE EOT 1/2/4`, Star `ESC ACK SOH`
   (ASB), niet tijdens een bon; een ongeldige opdracht is geen printerfout; na een Star-bon op het netwerk de ASB die de printer zelf stuurt (`printer.star_after()`): papier op, klep open of een fout is geen *geprint*): USB op
   `usb:<vid>:<pid>:<serienummer>` (anders `usbport:<serienummer Pi>:<poort>`), netwerk op `net:<MAC>` (alleen met de instelling
   `printer_scan` uit EventVOX, standaard uit: de /24 op 9100 afzoeken bij het starten (en het aanzetten) en op verzoek (opdracht `scan_printers`), alleen wat als bonprinter antwoordt (`identify()`: ESC/POS `DLE EOT 1` of Star ASB, anders `receipt_title()` van de webpagina; nooit een kantoorprinter, die zou onzin printen; noemt de webpagina een kantoorprinter of MFP (`office_title()`, eerst gevraagd), dan niets naar 9100, ook geen statusvraag); `PRINTER_SCAN=1|0` in de
   config gaat voor; `PRINTER_DEVICE=host[:poort]` werkt altijd, ook achter een router);
   `getStatus().printer { connected, model?, error?, printed, last_printed_at?, wake_ip?, wake_port?, drawer: true, woken?, polled?, counted_on? }` (drawer: deze Pi kan de lade openen, dan geeft EventVOX ook een opdracht zonder bon; woken/polled: bonnen van vandaag (`counted_on`) na een seintje van de kassa, of over de directe lijn `job.woken`, en bij de eigen ronde) (backend
   `KioskDevices::kioskStatus`). Wekker: met een printer luistert de agent op het LAN (poort 8787, `WAKE_PORT`, 0 = uit)
   naar `/wake`; dat roept alleen `window.__evxPiWake` aan (event `webkiosk-print-wake`, de scanterminal haalt meteen
   op), hoogstens elke 0,3 s, nooit een bon of gegevens; een TLS ClientHello (eerste byte 0x16, `https://ip:8787/wake`
   van Safari/Firefox) is ook een seintje, daarna dicht (`WakeHandler.handle`, geen certificaat); `wake_ip` alleen een RFC 1918-adres. De enige poort op het LAN.
   De bon wordt getekend in een eigen tabblad op de achtergrond: scripts uit, netwerk dicht (`Network.setBlockedURLs` met `BLOCKED_URLS`: alles behalve `data:`, want het logo zit als `data:`-plaatje in de bon; `*` blokkeerde ook dat),
   nooit in de scanterminal zelf; niets van de bon in het logboek.
6. Root alleen via `pi/eventvox-pi-root` (`reboot`, `update`, `update-app`, `wifi`, `ssh`). Nachtelijk bijwerken (`auto_update`) staat standaard uit. `ssh` (`pi/ssh.py`): alleen publieke sleutels
   zonder opties, in een eigen blok van authorized_keys; sleutels daarbuiten nooit aanraken. `wifi` leest de netwerken uit EventVOX van stdin
   (`pi/wifi.py`: strenge controle, nmcli zonder shell, alleen eigen `evx-`-verbindingen); nooit wachtwoorden in een
   bestand of logboek. Bestanden in `/opt/eventvox-pi` zijn van root. De debugpoort van Chromium alleen op 127.0.0.1.
7. Geen locatie (een Pi heeft geen GPS en dat blijft zo), geen geheimen of gescande codes in het logboek.
8. Onderspanning (`undervoltage`, `undervoltage_seen`, `throttled`) staat in EventVOX op de terminalpagina bij *Voeding* (frontend `piPowerText`).

## Opbouw
| Pad | Wat |
|---|---|
| `install.sh` | Installeren (root); los gedownload haalt hij eerst het pakket van de nieuwste release |
| `pi/agent.py` | De agent: Chrome DevTools Protocol (eigen kleine websocket, standaardbibliotheek van Python 3); leest ook NFC-lezers zonder toetsenbord-modus (PC/SC, pyscard) en typt het nummer als toetsaanslagen + Enter (de scanterminal leest `keydown`) |
| `pi/bridge.js` / `pi/locate.js` / `pi/maintenance.js` / `pi/refresh.js` | `window.WebKiosk` in de scanterminal / Zoek mij / Onderhoud op het scherm (tijdens bijwerken en voor herstarten) / Scherm opfrissen |
| `pi/printer.py` | Bonprinter: Star Graphic Mode of ESC/POS (raster, snijden tussen de tickets), USB of netwerk (9100), printerstatus (usblp), schrijven met een time-out; printers vinden (`usb_printers`, `scan`, `arp_mac`, `http_title`); de agent tekent de bon (`render()`) en kiest de printer (`target()`) |
| `pi/kiosk.sh` | Chromium-lus (labwc autostart) |
| `pi/splash.py` / `pi/logo.tga` | Het logo bij opstarten en afsluiten, rechtstreeks op de framebuffer (`eventvox-pi-splash.service`), met een voortgangsbalk naar de vorige opstartduur (`--progress`, eigen dienst die niets ophoudt). Nooit via de initramfs, `config.txt` of `cmdline.txt` (0.0.6 tot 0.0.9 startten daardoor niet) |
| `pi/update.sh` | Bijwerken: pakket (SHA-256) en apt; herstart alleen als er iets nieuws was |
| `pi/cleanup.sh` | Wekelijks opruimen als root (`eventvox-pi-cleanup.timer`); raakt nooit de opstart, instellingen of het Chromium-profiel (behalve crashrapporten) |
| `pi/wifi.py` | Wifi-netwerken uit EventVOX zetten (als root, nmcli) |
| `pi/ssh.py` | SSH-sleutels uit EventVOX in authorized_keys (als root) |
| `pi/identity.sh` | `/usr/local/sbin/eventvox-pi-identity` (als root, bij elke start): eigen naam en SSH-sleutels per toestel; op een pc ook het serienummer (BIOS, anders product-UUID of machine-id) in `/var/lib/eventvox-pi/serial` |
| `image/` | Het SD-kaart-image (`qemu-test.sh`: opstarttest in een nagebootste Pi 3B, met en zonder gebruiker uit Imager (`QEMU_NO_USER=1`), in `image.yml` vóór het uploaden; mislukt hij, dan komt het image niet bij de release; `build.sh`: officieel Raspberry Pi OS Lite 64-bit + pakketten + `/opt/eventvox-pi-kit`; `firstboot.sh`: wacht op gebruiker uit Imager, `install.sh --firstboot`, herstart; `userconfig.sh` vervangt `userconfig.service` van Raspberry Pi OS: met een gebruiker uit Imager (user-data, userconf.txt) het origineel, zonder wordt de standaardgebruiker zonder vraag `eventvox` (wachtwoord geblokkeerd); standaard tijdzone Europe/Amsterdam en toetsenbord us, bewust niet US-International (dode toetsen verminken scans; Imager gaat voor); `manifest.py`: beschrijving voor Imager met `init_format` van het basis-image). Workflow `image.yml` (arm64-runner). |
| `.github/workflows/` | `check.yml` (tests), `pc-test.yml` (`image/pc-test.sh`: kale Debian 13 in QEMU/KVM, install.sh, herstart, controle dat Chromium met het BIOS-serienummer start en WebKiosk het pc-model geeft; schermafbeelding als artifact; bij elke PR die install.sh of pi/ raakt), `release.yml` (pakket + update.json), `image.yml` (SD-kaart-image), `new-release.yml` (*Release maken*: eerst `pc-test.yml`, dan één knop, volgend versienummer, notities, release, roept `release.yml` en `image.yml` aan via `workflow_call`) |
| `tests/` | `run.sh`: shellcheck, `update.test.sh`, `wifi.test.sh`, `ssh.test.sh`, `cleanup.test.sh`, `firstboot.test.sh`, `userconfig.test.sh`, `install-connect.test.sh`, `install-packages.test.sh` (installable() met pipefail), `splash.test.sh`, `identity.test.sh` (naam, serienummer, model, wifi-interface op Pi en pc), `printer.test.py` (ESC/POS, netwerkprinter), `settings.test.py` (instellingen uit EventVOX: één keer per versie, opnieuw als de agent er sleutels bij kent), `agent.test.mjs` |

## Pi of pc
`install.sh` werkt ook op een x86-pc met Debian 13+ zonder bureaublad (`PLATFORM=pc`: geen Raspberry Pi in
`/proc/device-tree/model`). Daar geen `raspi-config` (automatisch inloggen via een getty-override, wifi-land via
`cfg80211`, naam via `hostnamectl`), geen `config.txt`/`cmdline.txt`, geen Raspberry Pi Connect; extra pakketten `sudo`,
`network-manager`, `alsa-utils`. Het serienummer komt uit `/var/lib/eventvox-pi/serial` (`pi/identity.sh`), het model uit DMI
(`agent.model()`), de wifi-interface is niet altijd `wlan0` (`wlan()`). Op een Pi verandert niets: houd die paden gelijk.
De proef op een pc (`image/pc-test.sh`, workflow *Proef op een pc*) draait de echte installatie op een nagebootste pc: de nieuwste
release (als die een pc kan) installeren, met `update.sh` bijwerken naar deze code als 99.0.0, herstarten. *Release maken*
draait hem eerst; bij rood geen release (`zonder_proef` alleen in nood). `zonder_image`: geen nieuw SD-kaart-image; job
`keep-image` hangt dan `eventvox-pi.json` en het manifest van de vorige gewone release eraan (Imager via `releases/latest` blijft werken).
*Release maken* maakt de release als concept; `release.yml` publiceert hem pas als `update.json` en het pakket eraan hangen
(anders zou `releases/latest/download/update.json` een 404 geven en vond geen Pi een update, zoals bij v0.0.31 en v0.0.32).

## Testen
Er is geen Pi: test wat kan (`tests/run.sh`, ook in CI) en zeg eerlijk wat alleen op een Pi te testen is (labwc, HDMI,
Connect, echt herstarten en apt). `FRONTEND=/pad/naar/eventvox-frontend tests/run.sh` test de agent ook tegen de echte
scanterminal.
