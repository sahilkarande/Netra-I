#!/bin/sh
# Install Netra-I as a user service that restarts itself if it stops.
#   sh scripts/install_service.sh          install and start
#   systemctl --user status netra          is it running?
#   journalctl --user -u netra -f          its log
#   systemctl --user stop netra            stop it (e.g. to run by hand)
# The project must be at ~/Project2/Netra-I (else edit deploy/netra.service).
set -e
cd "$(dirname "$0")/.."
mkdir -p "$HOME/.config/systemd/user"
cp deploy/netra.service "$HOME/.config/systemd/user/netra.service"
systemctl --user daemon-reload
systemctl --user enable --now netra
# keep it running when nobody is logged in
loginctl enable-linger "$USER" 2>/dev/null || true
systemctl --user --no-pager status netra | head -5
