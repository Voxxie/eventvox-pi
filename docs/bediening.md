# Bediening vanuit EventVOX

Een Pi met EventVOX-Pi werkt in EventVOX zoals een Zebra met de kiosk-app. Ga naar **Toegang → Terminals** en open de
terminal.

## Wat je ziet

De kaart **EventVOX-Pi (Raspberry Pi)** op de pagina van de terminal:

- **Raspberry Pi**: het model, de temperatuur en de vrije ruimte op de SD-kaart
- **Versie** van EventVOX-Pi (met *testkanaal* als hij op het testkanaal staat)
- **Netwerk**: of de **kabel** is aangesloten (met snelheid), het **wifi**-netwerk en de sterkte, en via welke van de
  twee de Pi nu **internet** heeft. In de lijst staat daarvoor een label *Kabel* of *Wifi*
- **Stabiliteit**: hoe vaak de browser vastliep en opnieuw startte, en hoe lang de Pi aan staat
- **Laatste update-controle** en de uitkomst
- **Klok**: of de klok van de Pi gelijk loopt met EventVOX

In de lijst krijgt een Pi met een oudere versie een oranje label (*App 1.0.0*); bovenaan staat hoeveel het er zijn, met
**Alle bijwerken**.

## NFC-lezer

Een USB-NFC-lezer werkt op twee manieren:

- **Een lezer die zelf typt** ("keyboard emulation", zoals de ACS ACR1281U-C2 of R80UF): typt het nummer met Enter, net
  als een barcodescanner. Werkt meteen (NumLock staat aan: veel lezers typen hun cijfers op het numerieke toetsenblok).
- **Een gewone kaartlezer** (PC/SC, zoals de veelgebruikte **ACS ACR122U**): die piept alleen. EventVOX-Pi leest het
  nummer zelf uit en typt het met Enter in de scanterminal. Een kaart die op de lezer blijft liggen telt één keer.

De scanterminal herkent een polsbandje ook als het nummer decimaal of in omgekeerde volgorde binnenkomt.

## Bonprinter

Een Pi kan ook de **bonprinter** bedienen voor alle kassa's van de organisatie: sluit een of meer bonprinters via USB
aan, of zet een bonprinter op hetzelfde netwerk. De Pi vindt ze zelf en meldt ze aan EventVOX:

- **Via USB**: elke printer die als `/dev/usb/lp0`, `lp1`, ... verschijnt. EventVOX herkent hem aan zijn serienummer:
  sluit je hem aan een andere Pi aan, dan houdt hij zijn naam en instellingen. (Een printer zonder serienummer wordt
  herkend aan de USB-poort van die Pi.)
- **Op het netwerk**: alleen als je het per terminal aanzet in EventVOX: *Kiosk-instellingen* → **Netwerkprinters
  zoeken** (standaard uit). Dan zoekt de Pi bij het starten (en meteen bij het aanzetten) in zijn eigen netwerk (de /24, zoals
  192.168.1.1–254) naar printers op poort 9100, en herkent ze aan hun MAC-adres. Zet het alleen aan op een netwerk dat
  van jou is of waar het mag: op het netwerk van een locatie lijkt het op een poortscan. Zien meer Pi's dezelfde printer,
  dan is het in EventVOX **één printer**, en kan **elke** Pi die hem ziet de bon printen: valt er een uit, dan print een
  andere. Zet het daarom aan op twee Pi's bij dezelfde printer. Vastzetten op de Pi zelf: `PRINTER_SCAN=1` of `0` in
  `/etc/eventvox-pi/config` (gaat voor EventVOX). Zet je later een printer bij, kies dan bij die terminal
  **Printers zoeken** (of start de Pi opnieuw): de Pi zoekt niet steeds vanzelf, printers komen er zelden bij.

In EventVOX staan ze bij **Terminals → Bonprinters**, eerst als *Nieuw* en uit. Kies **Instellen en aanzetten**, geef
de printer een naam (bijvoorbeeld *Bonprinter bar*) en zet hem aan; daar kies je ook de printertaal en het snijden. Op
elke kassa kies je die printer bij *Kassa-instellingen* → *Bonprinter*. Een kassabon gaat dan via EventVOX naar een Pi
die de printer ziet, zonder printvenster, en meerdere kassa's printen op dezelfde printer.

- De scanterminal haalt elke 3 seconden de bonnen op; de Pi tekent elke bon (zoals de kassa hem zou printen) en stuurt
  hem als afbeelding naar de printer. Tussen de tickets snijdt hij (*Elk ticket op een eigen bon*).
- **Meteen printen**: staat de kassa op hetzelfde netwerk als de Pi, dan *wekt* de kassa de Pi direct na het versturen
  (poort 8787 op de Pi, alleen een seintje: de bon zelf gaat altijd via EventVOX). Dan begint de bon meteen in plaats
  van binnen 3 seconden. Chrome en Edge vragen daar de eerste keer toestemming voor (*apparaten op je lokale netwerk
  vinden*): kies **Toestaan**. Safari en Firefox proberen het via https (de Pi heeft geen certificaat; de poging zelf
  is het seintje). Daarnaast legt de kassa een directe lijn (WebRTC) naar de scanterminal op de Pi, die EventVOX
  alleen tot stand helpt brengen: dat werkt ook via een gastnetwerk of een ander netwerk. Lukt geen van die drie, dan
  print hij gewoon binnen 3 seconden. Het adres van de Pi hoeft niet vast te staan; de Pi meldt het zelf aan EventVOX.
- Bij *Bonprinters* en op de terminalpagina in EventVOX staan de printers: het model, welke Pi's ze zien, en of ze
  bereikbaar zijn. De Pi vraagt de printer elke 20 seconden hoe hij ervoor staat, ook zonder bon: *Papier op* of *Klep
  open* zie je dan meteen in EventVOX en op de kassa. De kassa meldt een bon die niet geprint is.
- **Proefbon**: bij *Bonprinters* in EventVOX print **Proefbon** een korte bon met de naam van de printer, via welke Pi
  en de tijd. Zo zie je of alles werkt zonder een verkoop.
- **Kassalade**: hangt de geldla aan de printer (de aansluiting *DK* of *Drawer*), zet dan bij de printer in EventVOX
  **Kassalade** aan. De lade gaat open bij een contante betaling (ook zonder bon) en met de knop **Lade** op de kassa.
  Star: het commando BEL; ESC/POS: `ESC p` (lade 1). Vanaf EventVOX-Pi 0.0.26.
- Valt een Pi uit terwijl hij een bon print, dan meldt de kassa dat de bon niet geprint is; die bon wordt niet vanzelf
  nog eens geprint (zo komt er nooit een dubbele bon).
- Een bon die niet binnen 10 minuten is opgehaald (Pi uit, geen netwerk) wordt nooit meer geprint: de kassa ziet dat.
- Papier van 80 mm (576 punten breed) of 58 mm.

### Welke printers

| Soort | Printers | Instellen |
|---|---|---|
| **Star** (Star Graphic Mode) | TSP100III/IV (TSP143), TSP650II, TSP700II, TSP800II, mC-Print3, mPOP | Vanzelf: via USB aan de fabrikant, op het netwerk aan het antwoord op de statusvraag of aan het model op de webpagina van de printer. Lukt dat niet (de bon heet *geprint*, maar er komt niets uit): kies *Star* bij de printer in EventVOX |
| **ESC/POS** | Epson TM-T20II/III, TM-T88V/VI/VII, TM-m30; Bixolon, Citizen (CT-S310, CT-S4000), Sewoo; de 80 mm-printers van Xprinter, Rongta, Munbyn, HPRT | Vanzelf (alles wat geen Star is) |

Een printer via USB moet op Linux als `/dev/usb/lp0` verschijnen (USB *Printer Class*; bij een TSP100III die op *Vendor
Class* staat niet). Zie je hem niet in EventVOX als aangesloten, kijk dan bij [problemen](problemen.md).

**Een printer op het netwerk** (bijvoorbeeld een TSP143IIILAN of een TM-T20III met netwerkaansluiting) vindt de Pi
vanzelf als hij in hetzelfde netwerk staat en *Netwerkprinters zoeken* aan staat. Een kantoorprinter (laser of inkjet)
in hetzelfde netwerk slaat hij over: alleen een printer die als bonprinter antwoordt komt bij *Bonprinters*. Noemt de
webpagina van zo'n printer zijn merk of model (HP LaserJet, Brother MFC, Canon, …), dan stuurt de Pi hem helemaal niets:
een multifunctional wordt dan niet meer wakker van het zoeken. Zonder zoeken, of in een ander netwerk
(achter een router), zet je zijn adres in
`/etc/eventvox-pi/config` (via SSH) en herstart de Pi (*Pi herstarten*):

```
PRINTER_DEVICE=192.168.1.60
```

De Pi print dan via poort 9100 (een andere poort: `192.168.1.60:9101`). Geef de printer een vast adres (in de router of
op de printer zelf). Een Star op het netwerk: kies bij die printer in EventVOX de printertaal *Star* (over het netwerk
kan de Pi het merk niet zien; anders gebruikt hij ESC/POS). Ook *Papier op* en *Klep open* vraagt de Pi in die taal
(ESC/POS: `DLE EOT`; Star: de automatische status). Antwoordt de printer daar niet op, dan ziet EventVOX alleen of
hij bereikbaar is.

Herkent de Pi het merk via USB verkeerd, kies dan de printertaal in EventVOX. (Oudere manier, voor alle printers van
die Pi: `PRINTER_LANG=star` of `PRINTER_LANG=escpos` in de config; wat in EventVOX gekozen is, gaat voor.)

## Onderhoud

Zolang de Pi bijwerkt (*EventVOX-Pi bijwerken*, *Alles bijwerken*, of 's nachts) en vlak voor *Pi herstarten*, staat er **Onderhoud** op het scherm.
Daarna verdwijnt het vanzelf, of start de Pi opnieuw.

## Opdrachten

Op de pagina van de terminal, of voor een selectie in de lijst met **Kiosk-opdracht**. Ze komen binnen een minuut aan
en worden één keer uitgevoerd.

| Opdracht | Wat er gebeurt |
|---|---|
| **Pagina herladen** | De scanterminal laadt opnieuw |
| **App herstarten** | De browser start opnieuw |
| **Pi herstarten** | De hele Pi start opnieuw op (ongeveer een minuut) |
| **EventVOX-Pi bijwerken** | Alleen de nieuwste EventVOX-Pi; daarna starten de agent en de browser opnieuw (de Pi niet) |
| **Alles bijwerken** | De nieuwste EventVOX-Pi en de updates van Raspberry Pi OS en Chromium; daarna herstart de Pi, alleen als er iets nieuws was |
| **Zoek mij** | 30 seconden een knipperend scherm en piepen via het scherm; een tik of toets stopt het. Een Pi heeft geen GPS: geen locatie |
| **Scherm opfrissen** | Tegen een "ingebrand" beeld (beeldretentie) op de monitor: hoogstens 3 uur wisselende kleuren over het hele scherm; een tik of toets stopt het |
| **Koppelen met Connect** | Zie hieronder |
| **Ontkoppelen van Connect** | De Pi verdwijnt uit je Raspberry Pi Connect-account |

## Raspberry Pi Connect koppelen vanuit EventVOX

Je kunt een Pi ook ná het inrichten aan [Raspberry Pi Connect](https://connect.raspberrypi.com) koppelen, zonder auth key:

1. Open de terminal in EventVOX. Bij *Raspberry Pi Connect* staat *niet gekoppeld*: klik op **Koppelen met Connect**.
2. Binnen een minuut verschijnt een koppellink (`connect.raspberrypi.com/verify/…`). Open hem, log in bij Raspberry Pi
   Connect en keur de Pi goed.
3. Daarna staat er *gekoppeld* en zie je de Pi in Connect.

De link is 15 minuten geldig. Wie hem als eerste goedkeurt, krijgt de Pi in zijn account: deel hem niet. EventVOX toont
hem alleen aan wie kiosk-opdrachten mag geven, en hij komt niet in het logboek.

## Wifi uit EventVOX

In de admin-tenant van EventVOX (**Platform → Alle terminals → Wifi-netwerken voor de terminals**) beheer je
wifi-netwerken voor alle organisaties of voor gekozen organisaties. Een Pi zet ze binnen een minuut zelf
(NetworkManager), en haalt een netwerk weg als het in EventVOX verwijderd wordt. Netwerken die je in Raspberry Pi Imager
of met de hand instelde, blijven altijd staan. De kaart van de terminal toont bij *Wifi uit EventVOX* welke netwerken
erop staan. Wachtwoorden komen nooit in het logboek.

## Inloggen met SSH

In de admin-tenant van EventVOX (**Platform → Alle terminals → SSH-sleutels voor de Raspberry Pi's**) zet je de
**publieke** SSH-sleutels van de beheerders. Elke Pi laat die binnen een minuut binnen, zonder wachtwoord:

```bash
ssh <gebruiker>@<naam van de Pi>.local      # de gebruiker uit Raspberry Pi Imager
```

Een verwijderde sleutel verdwijnt van alle Pi's. Een sleutel die je in Raspberry Pi Imager opgaf, blijft altijd staan.
Nog geen sleutel? Maak er een op je eigen computer met `ssh-keygen -t ed25519` en plak de inhoud van
`~/.ssh/id_ed25519.pub` in EventVOX (nooit het bestand zonder `.pub`: dat is je privésleutel). Zonder netwerk in de buurt
kan het ook via Raspberry Pi Connect (*Remote shell*), zonder sleutel of wachtwoord.

## Diagnose

**Diagnose opvragen** haalt het logboek van de Pi op (opstarten, opdrachten, bijwerken, browsercrashes, temperatuur,
schijfruimte). Er staan geen wachtwoorden of gescande codes in.

## Kiosk-instellingen

Een Pi gebruikt van de kiosk-instellingen alleen:

| Instelling | Standaard |
|---|---|
| **Kanaal** | Stabiel (*Test*: ook pre-releases) |
| **Automatisch bijwerken** | Uit (vanaf 0.0.14); aan: 's nachts alles bijwerken |
| **'s Nachts herladen** | Aan: 's nachts de browser opnieuw starten (geheugen) |
| **Herladen om** | 04:00 |

De rest (NFC, trillen, volume, dimmen) is voor een Zebra. 's Nachts gebeurt alleen iets als er 5 minuten niet gescand is.
