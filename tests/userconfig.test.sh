#!/usr/bin/env bash
# image/userconfig.sh zonder Pi: met een gebruiker uit Imager (user-data of userconf.txt) doet Raspberry Pi OS zijn eigen
# werk; zonder wordt de standaardgebruiker zonder vraag "eventvox" (of komt er een bij als er geen uid 1000 is), met een
# geblokkeerd wachtwoord.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/fw" "$T/lib" "$T/bin"
stub() { printf '#!/bin/sh\necho "%s $*" >> "%s/calls"\n%s\n' "$1" "$T" "${3:-}" > "$2"; chmod +x "$2"; }
stub userconf-service "$T/lib/userconf-service"
stub userconf "$T/lib/userconf"
for c in useradd cancel-rename passwd; do stub "$c" "$T/bin/$c"; done
run() { : > "$T/calls"; PATH="$T/bin:$PATH" EVX_FW="$T/fw" EVX_USERCONF_LIB="$T/lib" sh "$ROOT/image/userconfig.sh" > /dev/null; }
fail() { echo "FOUT: $*"; cat "$T/calls"; exit 1; }
# getent: uid 1000 bestaat (de standaardgebruiker van het image), groepen bestaan
stub getent "$T/bin/getent" 'exit 0'

printf '#cloud-config\nuser:\n  name: "beheer"\n' > "$T/fw/user-data"
run
[ "$(cat "$T/calls")" = "userconf-service " ] || fail "met een gebruiker uit Imager niet de eigen dienst van Raspberry Pi OS"
echo "ok   gebruiker uit Imager (user-data): Raspberry Pi OS doet het zelf"

rm "$T/fw/user-data"; echo "beheer:hash" > "$T/fw/userconf.txt"
run
[ "$(cat "$T/calls")" = "userconf-service " ] || fail "met userconf.txt niet de eigen dienst"
echo "ok   gebruiker uit userconf.txt: Raspberry Pi OS doet het zelf"

rm "$T/fw/userconf.txt"; printf '#cloud-config\nhostname: kassa\n' > "$T/fw/user-data"
run
grep -q "^userconf eventvox $" "$T/calls" || fail "standaardgebruiker niet hernoemd naar eventvox"
grep -q "^passwd -l eventvox" "$T/calls" || fail "wachtwoord niet geblokkeerd"
grep -q "userconf-service" "$T/calls" && fail "toch de vraag van Raspberry Pi OS"
echo "ok   zonder gebruiker (alleen andere instellingen): de standaardgebruiker wordt eventvox, zonder vraag of wachtwoord"

# Geen uid 1000 in het image: een nieuwe gebruiker
stub getent "$T/bin/getent" '[ "$1" = group ] && exit 0; exit 2'
rm "$T/fw/user-data"
run
grep -q "^useradd -m -u 1000 -s /bin/bash -G users,adm" "$T/calls" || fail "geen nieuwe gebruiker"
grep -q "^cancel-rename eventvox" "$T/calls" && grep -q "^passwd -l eventvox" "$T/calls" || fail "vraag niet uitgezet of wachtwoord niet geblokkeerd"
echo "ok   zonder gebruiker en zonder uid 1000: een nieuwe gebruiker eventvox"
