#!/bin/sh
# EventVOX-Pi: vervangt de vraag "Please enter new username" van Raspberry Pi OS (userconfig.service, userconf-pi) bij
# de eerste start. Gaf Raspberry Pi Imager een gebruiker mee (cloud-init user-data, of userconf.txt), dan doet
# Raspberry Pi OS wat het altijd deed. Zonder gebruiker (de instellingen in Imager overgeslagen) wordt de standaard-
# gebruiker zonder vraag de kiosk-gebruiker "eventvox", zonder wachtwoord om mee in te loggen: beheer gaat via de
# SSH-sleutels uit EventVOX of Raspberry Pi Connect. Zo kan een kaart in Imager zonder instellingen geschreven worden.
FW="${EVX_FW:-/boot/firmware}"
[ -d "$FW" ] || FW=/boot
LIB="${EVX_USERCONF_LIB:-/usr/lib/userconf-pi}"
NAME=eventvox

if [ -f "$FW/userconf" ] || [ -f "$FW/userconf.txt" ] || grep -qsE '^[[:space:]]*users?:' "$FW/user-data"; then
  exec "$LIB/userconf-service"
fi

echo "EventVOX-Pi: geen gebruiker uit Raspberry Pi Imager, de kiosk-gebruiker wordt $NAME"
if getent passwd 1000 >/dev/null; then
  # Hernoemt de standaardgebruiker (uid 1000) zonder wachtwoord en zet de vraag uit (cancel-rename)
  "$LIB/userconf" "$NAME" ""
else
  GRPS=""
  for g in users adm dialout audio netdev video plugdev input render gpio i2c spi sudo; do
    getent group "$g" >/dev/null && GRPS="${GRPS:+$GRPS,}$g"
  done
  useradd -m -u 1000 -s /bin/bash ${GRPS:+-G "$GRPS"} "$NAME"
  cancel-rename "$NAME"
fi
# Nooit een (bekend) wachtwoord: inloggen alleen met een sleutel
passwd -l "$NAME" >/dev/null
