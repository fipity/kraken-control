#!/bin/bash
# Removes the nct6687d driver. The BIOS takes the fans back.
set -uo pipefail
sudo systemctl stop kraken-control 2>/dev/null
sudo modprobe -r nct6687
sudo dkms remove nct6687d/1 --all
sudo rm -f /etc/modprobe.d/kraken-control-nct6687.conf /etc/modules-load.d/kraken-control-nct6687.conf
sudo systemctl start kraken-control 2>/dev/null
echo "Driver removed."
