#!/bin/bash
# Run on the Pi in a real terminal:  ssh -t pi 'bash install-pihole.sh'
# Installs Pi-hole from its official repository, then points it at Quad9.
# Changes nothing on the router or on other devices.
set -euo pipefail

src="$HOME/pi-hole-src"
sudo -v

if [ ! -d "$src/.git" ]; then
    git clone --depth 1 https://github.com/pi-hole/pi-hole.git "$src"
fi

# Interactive installer. Choose: interface eth0, upstream Quad9 (filtered, DNSSEC),
# and keep the other defaults.
sudo bash "$src/automated install/basic-install.sh"

# Enforce the upstream whatever was picked. Never the router: that would loop.
sudo pihole-FTL --config dns.upstreams '["9.9.9.9","149.112.112.112"]'
# Needed so queries arriving over Tailscale are answered. The router's firewall
# is what keeps port 53 closed to the internet.
sudo pihole-FTL --config dns.listeningMode ALL

echo
echo "Choose a password for the Pi-hole web page (save it in your password manager):"
sudo pihole setpassword

echo
echo "--- test: a normal name (expect addresses)"
dig +short @127.0.0.1 example.com
echo "--- test: an ad domain (expect 0.0.0.0)"
dig +short @127.0.0.1 doubleclick.net
echo "--- web page: http://$(hostname -I | awk '{print $1}')/admin"
