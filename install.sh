#!/bin/bash
# ---------------------------------------------------------------------------------------------------------------------
# EventVOX-Pi: maakt van een Raspberry Pi (3B of nieuwer, Raspberry Pi OS Lite Bookworm) een EventVOX-scanterminal.
# Ook op een gewone pc (x86, Debian 13 of nieuwer zonder bureaublad): install.sh ziet zelf of het een Pi of een pc is.
#
#   curl -fsSLO https://github.com/Voxxie/eventvox-pi/releases/latest/download/install.sh
#   sudo bash install.sh            eerste keer (na het flashen met Raspberry Pi Imager)
#   sudo bash install.sh --update   door de Pi zelf bij het bijwerken (update.sh): bestanden vernieuwen, instellingen houden
#   install.sh --firstboot          door het EventVOX-Pi-image bij de eerste start (image/firstboot.sh)
#
# Optioneel, alleen bij de eerste keer (nooit in dit bestand zetten, het staat in git):
#   CONNECT_AUTH_KEY=rpuak_...      Raspberry Pi Connect koppelen zonder inloggen (of: connect-auth.key op de bootpartitie)
#   WIFI_SSID=... WIFI_PASSWORD=... een (extra) wifi-netwerk; liever via Raspberry Pi Imager
#   URL=https://...{serial}         een ander adres dan https://eventvox.nl/scanterminal/?serial={serial}
#   KIOSK_USER=...                  standaard de eerste gebruiker (uid 1000), uit Imager of de Debian-installatie
#
# Zie README.md en docs/. Wat het doet: labwc (Wayland) + Chromium als kiosk op de scanterminal, geen popups, geluid via HDMI,
# een eigen hostname per Pi, de agent die EventVOX de Pi laat zien en bedienen, bijwerken via GitHub, automatische
# beveiligingsupdates en Raspberry Pi Connect (op afstand meekijken). Op een pc: geen config.txt/cmdline.txt en geen
# Connect; automatisch inloggen, wifi-land en de naam gaan daar zonder raspi-config.
# ---------------------------------------------------------------------------------------------------------------------
set -euo pipefail
cd "$(dirname "$0")"

# Los gedownload (alleen install.sh): eerst het hele pakket van de nieuwste release halen en dat installeren
if [ ! -d pi ]; then
  REPO="Voxxie/eventvox-pi"
  TMP="$(mktemp -d)"
  echo "==> Nieuwste EventVOX-Pi downloaden"
  curl -fsSL -o "$TMP/update.json" "https://github.com/$REPO/releases/latest/download/update.json"
  PKG_URL="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["url"])' "$TMP/update.json")"
  PKG_SHA="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["sha256"])' "$TMP/update.json")"
  curl -fsSL -o "$TMP/kit.tar.gz" "$PKG_URL"
  echo "$PKG_SHA  $TMP/kit.tar.gz" | sha256sum -c --quiet -
  tar -xzf "$TMP/kit.tar.gz" -C "$TMP"
  exec bash "$TMP/eventvox-pi/install.sh" "$@"
fi

UPDATE=0
FIRSTBOOT=0
[ "${1:-}" = "--update" ] && UPDATE=1
# --firstboot: vanuit het EventVOX-Pi-image bij de eerste start (image/firstboot.sh): alles staat al op de kaart
[ "${1:-}" = "--firstboot" ] && FIRSTBOOT=1
if [ "$(id -u)" -ne 0 ]; then
  echo "Draai dit met sudo: sudo bash install.sh" >&2
  exit 1
fi

OPT=/opt/eventvox-pi
# Een Raspberry Pi of een pc (alles zonder Raspberry Pi in de device tree: een x86-pc met Debian)
if grep -qa 'Raspberry Pi' /proc/device-tree/model 2>/dev/null; then PLATFORM=pi; else PLATFORM=pc; fi
STATE=/var/lib/eventvox-pi
CONF_DIR=/etc/eventvox-pi
CONF="$CONF_DIR/config"

# De kiosk-gebruiker: uit de config (bij bijwerken), anders KIOSK_USER of de eerste gewone gebruiker
# shellcheck disable=SC1090
[ -r "$CONF" ] && . "$CONF"
KIOSK_USER="${KIOSK_USER:-$(getent passwd 1000 | cut -d: -f1)}"
# Niet ${URL:-…{serial}}: de eerste } sluit de standaardwaarde af, en een eigen URL kreeg er dan een } achter
DEFAULT_URL='https://eventvox.nl/scanterminal/?serial={serial}'
URL="${URL:-$DEFAULT_URL}"
KIOSK_HOME="$(getent passwd "$KIOSK_USER" | cut -d: -f6)"
if [ -z "$KIOSK_USER" ] || [ ! -d "$KIOSK_HOME" ]; then
  echo "Geen kiosk-gebruiker gevonden. Maak er een in Raspberry Pi Imager (pc: bij de Debian-installatie), of geef KIOSK_USER=naam mee." >&2
  exit 1
fi
KIOSK_UID="$(id -u "$KIOSK_USER")"
# raspi-config kiest zijn gebruiker uit SUDO_USER (bij de eerste start van het image is er geen sudo)
export SUDO_USER="${SUDO_USER:-$KIOSK_USER}"
as_user() { sudo -u "$KIOSK_USER" XDG_RUNTIME_DIR="/run/user/$KIOSK_UID" "$@"; }
step() { echo "==> $*"; }

# --- pakketten ----------------------------------------------------------------------------------------------------------

PACKAGES="labwc seatd swayidle fonts-liberation python3 iw curl unattended-upgrades pcscd python3-pyscard"
# Een pakket dat apt echt kan installeren. Niet apt-cache show: die slaagt ook voor een naam die alleen genoemd wordt
# (chromium-browser op Debian 13: "has no installation candidate"). LC_ALL=C: anders staat er bijvoorbeeld "Kandidaat"
# Geen pijp naar grep -q: die stopt bij de eerste treffer, apt-cache krijgt SIGPIPE en met pipefail telt dat als "nee"
installable() {
  local policy
  policy="$(LC_ALL=C apt-cache policy "$1" 2>/dev/null)" || return 1
  [[ "$policy" == *"Candidate: "[!\(]* ]]
}
# Nog nooit een pakketlijst opgehaald (een verse Debian): eerst ophalen, anders lijkt alles te ontbreken
installable labwc || apt-get update -q || true
if ! installable labwc; then
  echo "labwc ontbreekt in de pakketbron. Op een pc: gebruik Debian 13 (trixie) of nieuwer; Debian 12 heeft geen labwc." >&2
  exit 1
fi
# Alleen als de pakketbron hem heeft: wlrctl zet de cursor na 15 s in de hoek (kiosk.sh), niet in elke Debian
installable wlrctl && PACKAGES="$PACKAGES wlrctl"
# Een kale Debian heeft geen sudo (als root een wachtwoord kreeg) en geen NetworkManager (wifi uit EventVOX gaat via nmcli)
[ "$PLATFORM" = pc ] && PACKAGES="$PACKAGES sudo network-manager alsa-utils"
if installable chromium-browser; then PACKAGES="$PACKAGES chromium-browser"; else PACKAGES="$PACKAGES chromium"; fi
MISSING=""
for p in $PACKAGES; do dpkg -s "$p" >/dev/null 2>&1 || MISSING="$MISSING $p"; done
if [ -n "$MISSING" ]; then
  step "Pakketten installeren:$MISSING"
  apt-get update -q
  # shellcheck disable=SC2086
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends $MISSING
fi

# --- EventVOX-Pi zelf -----------------------------------------------------------------------------------------------------

# Bijwerken betekent: de Pi is ingericht. Staat de eerste start van het image nog aan (bijvoorbeeld na de fout van 0.0.10
# bij Raspberry Pi Connect), dan zou die bij elke opstart de oude versie uit het image terugzetten: uit, en het oude
# pakket weg.
if [ "$UPDATE" = 1 ] && [ -e /etc/systemd/system/eventvox-pi-firstboot.service ]; then
  systemctl disable eventvox-pi-firstboot.service >/dev/null 2>&1 || true
  rm -rf /opt/eventvox-pi-kit
fi

step "EventVOX-Pi $(cat pi/VERSION) installeren in $OPT"
mkdir -p "$OPT" "$CONF_DIR" "$STATE"
install -m 0755 pi/agent.py pi/kiosk.sh pi/update.sh pi/cleanup.sh pi/wifi.py pi/ssh.py pi/splash.py "$OPT/"
install -m 0644 pi/printer.py pi/bridge.js pi/locate.js pi/maintenance.js pi/refresh.js pi/logo.tga pi/VERSION pi/VERSION_CODE "$OPT/"
install -m 0755 -o root -g root pi/eventvox-pi-root /usr/local/sbin/eventvox-pi-root
install -m 0755 -o root -g root pi/identity.sh /usr/local/sbin/eventvox-pi-identity
chown "$KIOSK_USER:$KIOSK_USER" "$STATE"
if [ ! -f "$CONF" ]; then
  cat > "$CONF" <<EOF
# EventVOX-Pi (zie /opt/eventvox-pi en https://github.com/Voxxie/eventvox-pi)
KIOSK_USER=$KIOSK_USER
# Het adres; {serial} wordt het serienummer van de Pi
URL=$URL
EOF
fi

# Herstarten, bijwerken, wifi en SSH-sleutels zetten mag de agent als root, alleen deze. Bij sudo wint de regel die het
# laatst gelezen wordt en /etc/sudoers.d gaat op alfabet: daarom zz-, zodat een later bestand (bijvoorbeeld van
# cloud-init/Imager) niet alsnog een wachtwoord vraagt ("sudo: a password is required"). Het oude bestand weg.
rm -f /etc/sudoers.d/eventvox-pi
cat > /etc/sudoers.d/zz-eventvox-pi <<EOF
$KIOSK_USER ALL=(root) NOPASSWD: /usr/local/sbin/eventvox-pi-root reboot, /usr/local/sbin/eventvox-pi-root update, /usr/local/sbin/eventvox-pi-root update-app, /usr/local/sbin/eventvox-pi-root wifi, /usr/local/sbin/eventvox-pi-root ssh
EOF
chmod 0440 /etc/sudoers.d/zz-eventvox-pi
visudo -cf /etc/sudoers.d/zz-eventvox-pi >/dev/null

# NFC-lezers zonder toetsenbord-modus (PC/SC, zoals de ACS ACR122U): de kiosk-gebruiker mag ze lezen, ook zonder
# ingelogde sessie (de agent leest het nummer en typt het in de scanterminal)
mkdir -p /etc/polkit-1/rules.d
cat > /etc/polkit-1/rules.d/50-eventvox-pi-pcsc.rules <<EOF
polkit.addRule(function (action, subject) {
    if ((action.id == "org.debian.pcsc-lite.access_pcsc" || action.id == "org.debian.pcsc-lite.access_card")
            && subject.user == "$KIOSK_USER") {
        return polkit.Result.YES;
    }
});
EOF
systemctl enable --now pcscd.socket >/dev/null 2>&1 || true

cat > /etc/systemd/system/eventvox-pi-update.service <<'EOF'
[Unit]
Description=EventVOX-Pi en Raspberry Pi OS bijwerken
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
ExecStart=/opt/eventvox-pi/update.sh
TimeoutStartSec=3600
EOF
cat > /etc/systemd/system/eventvox-pi-update-app.service <<'EOF'
[Unit]
Description=Alleen EventVOX-Pi bijwerken (geen Raspberry Pi OS, geen herstart van de Pi)
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
ExecStart=/opt/eventvox-pi/update.sh app
TimeoutStartSec=900
EOF

# Het EventVOX-logo tijdens opstarten en afsluiten (splash.py): rechtstreeks op de framebuffer zodra Linux draait. Raakt
# de opstart niet (geen initramfs, config.txt of cmdline.txt; dat ging in 0.0.6 mis): lukt het niet, dan geen logo.
# Gestart voor de gebruikerssessies (de kiosk neemt het scherm daarna over), gestopt na de sessies (het logo bij afsluiten).
cat > /etc/systemd/system/eventvox-pi-splash.service <<'EOF'
[Unit]
Description=EventVOX-Pi: het logo tijdens opstarten en afsluiten
DefaultDependencies=no
After=local-fs.target
Before=systemd-user-sessions.service shutdown.target
Conflicts=shutdown.target
ConditionPathExists=/opt/eventvox-pi/logo.tga

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=-/usr/bin/python3 /opt/eventvox-pi/splash.py
ExecStop=-/usr/bin/python3 /opt/eventvox-pi/splash.py
TimeoutStartSec=20
TimeoutStopSec=10

[Install]
WantedBy=sysinit.target
EOF

# De voortgangsbalk onder het logo (splash.py --progress): een eigen dienst die niets ophoudt, tot de kiosk er is
cat > /etc/systemd/system/eventvox-pi-splash-progress.service <<'EOF'
[Unit]
Description=EventVOX-Pi: voortgangsbalk onder het logo tijdens het opstarten
DefaultDependencies=no
After=eventvox-pi-splash.service
Before=shutdown.target
Conflicts=shutdown.target
ConditionPathExists=/opt/eventvox-pi/logo.tga

[Service]
Type=simple
ExecStart=-/usr/bin/python3 /opt/eventvox-pi/splash.py --progress
TimeoutStopSec=3

[Install]
WantedBy=sysinit.target
EOF

# Wekelijks onderhoud (cleanup.sh): apt-downloads, oude pakketten, logboeken, crashdumps. Willekeurig moment in de nacht
# van zondag op maandag, zodat niet alle Pi's tegelijk; een gemiste ronde (Pi stond uit) wordt bij de start ingehaald.
cat > /etc/systemd/system/eventvox-pi-cleanup.service <<'EOF'
[Unit]
Description=EventVOX-Pi: wekelijks opruimen

[Service]
Type=oneshot
Nice=10
IOSchedulingClass=idle
ExecStart=/opt/eventvox-pi/cleanup.sh
EOF
cat > /etc/systemd/system/eventvox-pi-cleanup.timer <<'EOF'
[Unit]
Description=EventVOX-Pi: wekelijks opruimen

[Timer]
OnCalendar=Mon *-*-* 03:00
RandomizedDelaySec=2h
Persistent=true

[Install]
WantedBy=timers.target
EOF

# Systeemlogboek in het geheugen in plaats van op de SD-kaart (minder schrijven: de kaart gaat langer mee), hoogstens 30 MB.
# Na een herstart is het weg; het logboek van EventVOX-Pi zelf (log.txt, voor de Diagnose) blijft wel bewaard.
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/eventvox-pi.conf <<'EOF'
# EventVOX-Pi (install.sh): het logboek in het geheugen, niet op de SD-kaart
[Journal]
Storage=volatile
RuntimeMaxUse=30M
SystemMaxUse=50M
MaxRetentionSec=2week
EOF
systemctl try-restart systemd-journald >/dev/null 2>&1 || true
# Het oude logboek op de kaart is daarna niet meer nodig
[ -d /var/log/journal ] && find /var/log/journal -mindepth 2 -name '*.journal*' -delete 2>/dev/null || true

# Diensten die een kiosk niet gebruikt: sneller opstarten, minder geheugen. Bluetooth blijft aan (scanners).
for svc in ModemManager.service cups.service cups-browsed.service; do
  systemctl disable --now "$svc" >/dev/null 2>&1 || true
done
# cloud-init (de instellingen uit Raspberry Pi Imager) is na de eerste start klaar; daarna kost hij alleen opstarttijd.
# Niet bij de eerste start van het image (cloud-init kan dan nog bezig zijn, bijvoorbeeld met Connect): dan bij de
# eerste keer bijwerken.
[ "$FIRSTBOOT" = 0 ] && [ -d /etc/cloud ] && touch /etc/cloud/cloud-init.disabled

# De agent als gebruikersdienst (draait ook zonder ingelogde sessie dankzij linger)
cat > /etc/systemd/user/eventvox-pi-agent.service <<'EOF'
[Unit]
Description=EventVOX-Pi agent (koppeling tussen de scanterminal en de Pi)

[Service]
ExecStart=/usr/bin/python3 /opt/eventvox-pi/agent.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF
systemctl daemon-reload
systemctl enable --now eventvox-pi-cleanup.timer >/dev/null 2>&1 || true
systemctl enable eventvox-pi-splash.service eventvox-pi-splash-progress.service >/dev/null 2>&1 || true
systemctl --global enable eventvox-pi-agent.service >/dev/null 2>&1 || true
loginctl enable-linger "$KIOSK_USER"

# --- ook bij bijwerken: toetsenbord en opstartscherm --------------------------------------------------------------------

step "labwc: NumLock aan (veel NFC-lezers en scanners typen hun cijfers op het numerieke toetsenblok)"
mkdir -p "$KIOSK_HOME/.config/labwc"
cat > "$KIOSK_HOME/.config/labwc/rc.xml" <<'EOF'
<?xml version="1.0"?>
<!-- EventVOX-Pi (install.sh): NumLock aan, anders worden de cijfers van het numerieke toetsenblok pijltjes en Home/End -->
<labwc_config>
  <keyboard>
    <numlock>on</numlock>
  </keyboard>
</labwc_config>
EOF
# Geen "Last login" of welkomsttekst op het scherm voordat de kiosk start
touch "$KIOSK_HOME/.hushlogin"
chown -R "$KIOSK_USER:$KIOSK_USER" "$KIOSK_HOME/.config/labwc" "$KIOSK_HOME/.hushlogin"

step "Bonprinter via USB (Star TSP100): de kiosk-gebruiker mag /dev/usb/lp* gebruiken"
# Groep lp (na een herstart) en meteen bij het aansluiten: udev maakt de kiosk-gebruiker eigenaar van de printer
getent group lp >/dev/null && usermod -aG lp "$KIOSK_USER"
cat > /etc/udev/rules.d/70-eventvox-pi-printer.rules <<EOF
# EventVOX-Pi (install.sh): een USB-printer (usblp) is van de kiosk-gebruiker, zodat de agent er bonnen op print
SUBSYSTEM=="usbmisc", KERNEL=="lp[0-9]*", OWNER="$KIOSK_USER", GROUP="lp", MODE="0660"
EOF
udevadm control --reload 2>/dev/null || true
udevadm trigger --subsystem-match=usbmisc 2>/dev/null || true

# Geen eigen opstartlogo meer: dat vroeg een nieuwe initramfs, en daarmee startten Pi's niet meer op (v0.0.6 tot v0.0.9).
# De opstart blijft die van Raspberry Pi OS; alleen de tekst gaat weg (quiet, logo.nologo), zie hieronder.

if [ "$UPDATE" = 1 ]; then
  step "Bijgewerkt; de Pi herstart (update.sh)"
  exit 0
fi

# --- alleen bij de eerste keer: de kiosk zelf ----------------------------------------------------------------------------

step "seatd: labwc mag het scherm en de invoer gebruiken zonder desktop"
systemctl enable --now seatd
# Elke groep apart: bestaat er één niet (zoals seat op Trixie), dan faalde usermod voor alle groepen
for g in seat video input render audio; do
  getent group "$g" >/dev/null && usermod -aG "$g" "$KIOSK_USER"
done

step "Wifi-land NL"
if [ "$PLATFORM" = pi ]; then
  raspi-config nonint do_wifi_country NL < /dev/null || true
else
  # Zonder raspi-config: meteen (iw) en na elke start (de wifi-module krijgt het land mee)
  echo "options cfg80211 ieee80211_regdom=NL" > /etc/modprobe.d/eventvox-pi-wifi.conf
  iw reg set NL >/dev/null 2>&1 || true
fi
# De wifi-interface: wlan0 op een Pi, op een pc vaak een andere naam (wlp2s0)
WLAN=wlan0
if [ ! -e /sys/class/net/wlan0 ]; then
  for w in /sys/class/net/*/wireless; do [ -e "$w" ] && { WLAN="$(basename "$(dirname "$w")")"; break; }; done
fi
if [ -n "${WIFI_SSID:-}" ] && command -v nmcli >/dev/null 2>&1; then
  step "Wifi-netwerk ${WIFI_SSID} toevoegen"
  nmcli connection delete "eventvox-wifi" >/dev/null 2>&1 || true
  nmcli connection add type wifi con-name "eventvox-wifi" ifname "$WLAN" ssid "$WIFI_SSID" \
    wifi-sec.key-mgmt wpa-psk wifi-sec.psk "${WIFI_PASSWORD:-}" connection.autoconnect yes >/dev/null
fi

step "Chromium-policy: geen vertaalbalk, geen inlog- of standaardbrowser-vragen"
for dir in /etc/chromium-browser/policies/managed /etc/chromium/policies/managed; do
  mkdir -p "$dir"
  cat > "$dir/eventvox-pi.json" <<'EOF'
{ "TranslateEnabled": false, "DefaultBrowserSettingEnabled": false, "BrowserSignin": 0, "SyncDisabled": true,
  "PasswordManagerEnabled": false, "AutofillAddressEnabled": false, "AutofillCreditCardEnabled": false }
EOF
done

step "Automatisch inloggen op tty1, labwc en de kiosk starten"
if [ "$PLATFORM" = pi ]; then
  raspi-config nonint do_boot_behaviour B2 < /dev/null
else
  # Zoals raspi-config B2: getty op tty1 logt de kiosk-gebruiker zelf in
  mkdir -p /etc/systemd/system/getty@tty1.service.d
  cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<EOF
# EventVOX-Pi (install.sh): de kiosk-gebruiker automatisch inloggen op het scherm
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin $KIOSK_USER --noclear %I \$TERM
EOF
  systemctl daemon-reload
  systemctl set-default multi-user.target >/dev/null 2>&1 || true
fi
cat > "$KIOSK_HOME/.bash_profile" <<'EOF'
# EventVOX-Pi: op het scherm (tty1) meteen labwc met de kiosk; via SSH een gewone shell
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ]; then
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  exec labwc
fi
EOF
mkdir -p "$KIOSK_HOME/.config/labwc"
cat > "$KIOSK_HOME/.config/labwc/autostart" <<'EOF'
/opt/eventvox-pi/kiosk.sh &
EOF
chown -R "$KIOSK_USER:$KIOSK_USER" "$KIOSK_HOME/.bash_profile" "$KIOSK_HOME/.config"

if [ "$PLATFORM" = pi ]; then
step "Opstartscherm rustig, scherm nooit uit, geluid via HDMI"
CONFIG_TXT=/boot/firmware/config.txt; [ -f "$CONFIG_TXT" ] || CONFIG_TXT=/boot/config.txt
CMDLINE_TXT=/boot/firmware/cmdline.txt; [ -f "$CMDLINE_TXT" ] || CMDLINE_TXT=/boot/cmdline.txt
for line in disable_splash=1 dtoverlay=vc4-kms-v3d avoid_warnings=1 dtparam=audio=on; do
  grep -q "^$line" "$CONFIG_TXT" || echo "$line" >> "$CONFIG_TXT"
done
for key in hdmi_drive=2 hdmi_group=1; do
  if grep -q "^${key%%=*}=" "$CONFIG_TXT"; then sed -i "s/^${key%%=*}=.*/$key/" "$CONFIG_TXT"; else echo "$key" >> "$CONFIG_TXT"; fi
done
grep -q " quiet" "$CMDLINE_TXT" || sed -i 's/$/ quiet loglevel=1/' "$CMDLINE_TXT"
grep -q "logo.nologo" "$CMDLINE_TXT" || sed -i 's/$/ logo.nologo/' "$CMDLINE_TXT"
grep -q "consoleblank=" "$CMDLINE_TXT" || sed -i 's/$/ consoleblank=0/' "$CMDLINE_TXT"
amixer cset numid=3 2 >/dev/null 2>&1 < /dev/null || true
alsactl store >/dev/null 2>&1 || true
else
  # Een pc: de opstart (GRUB) blijft zoals Debian hem zette; de kiosk (labwc) zet het scherm niet uit
  echo "==> Pc: opstart en geluid blijven zoals Debian ze zette"   # geen step: firstboot.sh (Pi) telt die
fi

step "Eigen hostname per toestel (eventvox-<serienummer>), ook na het klonen van een kaart of schijf"
# pi/identity.sh staat hierboven al als /usr/local/sbin/eventvox-pi-identity (op een pc zet hij ook het serienummer)
cat > /etc/systemd/system/eventvox-pi-identity.service <<'EOF'
[Unit]
Description=EventVOX-Pi: eigen hostname, serienummer en SSH-sleutels per toestel
Before=ssh.service
After=local-fs.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/eventvox-pi-identity
RemainAfterExit=yes
TimeoutStartSec=20

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable eventvox-pi-identity.service >/dev/null
/usr/local/sbin/eventvox-pi-identity || true

step "Automatische beveiligingsupdates (Debian en Raspberry Pi OS)"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

# --- Raspberry Pi Connect -----------------------------------------------------------------------------------------------

# Optioneel: lukt iets hier niet, dan gaat de inrichting gewoon door (koppelen kan later vanuit EventVOX). Zonder auth key
# brak dit eerder de hele eerste start af (v0.0.10).
setup_connect() {
  # De gebruikersdiensten draaien (linger), ook zonder dat er al iemand ingelogd is (eerste start van het image)
  systemctl start "user@$KIOSK_UID.service" >/dev/null 2>&1 || true
  if apt-cache show rpi-connect >/dev/null 2>&1; then
    dpkg -s rpi-connect >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -q rpi-connect
    as_user rpi-connect on >/dev/null 2>&1 || true
    as_user systemctl --user enable rpi-connect.service >/dev/null 2>&1 || true
    # Een auth key (Connect, "Add device" > auth key): de Pi koppelt zichzelf, zonder in te loggen in een browser.
    # Uit CONNECT_AUTH_KEY of het bestand connect-auth.key op de bootpartitie (dat daarna gewist wordt: de bootpartitie
    # kan iedereen met de SD-kaart lezen).
    KEY_FILE=""
    for f in /boot/firmware/connect-auth.key /boot/connect-auth.key; do [ -f "$f" ] && KEY_FILE="$f"; done
    KEY="${CONNECT_AUTH_KEY:-}"
    if [ -z "$KEY" ] && [ -n "$KEY_FILE" ]; then KEY="$(tr -d ' \r\n' < "$KEY_FILE")"; fi
    if [ -n "$KEY" ]; then
      mkdir -p "$KIOSK_HOME/.config/com.raspberrypi.connect"
      printf '%s' "$KEY" > "$KIOSK_HOME/.config/com.raspberrypi.connect/auth.key"
      chmod 0600 "$KIOSK_HOME/.config/com.raspberrypi.connect/auth.key"
      chown -R "$KIOSK_USER:$KIOSK_USER" "$KIOSK_HOME/.config/com.raspberrypi.connect"
      # Connect vindt auth.key ook zelf bij het starten; lukt het nu meteen, dan is het bestand niet meer nodig
      if as_user timeout 90 rpi-connect signin --auth-key="$KEY"; then
        echo "    Gekoppeld aan Raspberry Pi Connect."
        rm -f "$KIOSK_HOME/.config/com.raspberrypi.connect/auth.key"
      else
        echo "    Nu koppelen lukte niet; Connect probeert het na de herstart met auth.key. Anders: rpi-connect signin" >&2
      fi
      if [ -n "$KEY_FILE" ]; then rm -f "$KEY_FILE"; fi
    else
      echo "    Geen auth key: koppel later vanuit EventVOX (Koppelen met Connect op de pagina van de terminal)"
    fi
  else
    echo "    rpi-connect niet beschikbaar (Raspberry Pi OS Bookworm of nieuwer nodig); overgeslagen."
  fi
  return 0
}
if [ "$PLATFORM" = pc ]; then
  echo "==> Raspberry Pi Connect: alleen op een Raspberry Pi; op een pc overgeslagen"
else
  step "Raspberry Pi Connect (op afstand meekijken en een terminal)"
  setup_connect || echo "    Raspberry Pi Connect instellen lukte niet; koppel later vanuit EventVOX (Koppelen met Connect)." >&2
fi
echo ""
if [ "$FIRSTBOOT" = 1 ]; then
  echo "==> Klaar (eerste start van het image)"
  exit 0
fi
echo "==> Klaar ($([ "$PLATFORM" = pi ] && echo "Raspberry Pi" || echo "pc")). Herstart met:  sudo reboot"
echo "    Daarna toont het scherm een code: koppel de terminal in EventVOX (Toegang > Terminals > Terminal koppelen)."
