#!/bin/bash
# Installs the community nct6687d driver so motherboard fans can be controlled.
# Source: https://github.com/Fred78290/nct6687d, fixed to the reviewed version below.
# Undo everything with driver/remove-fan-driver.sh
set -euo pipefail
COMMIT=de1cd51a66d31cf1030208aa62de6837121fe498
SHA256=717e99f0faa137ba0f483ebf4e54a4a0d35c0d0469820bbd8fd16f512e036b05  # nct6687.c

echo "1/4 Build tools"
sudo apt-get install -y build-essential dkms git "linux-headers-$(uname -r)"

echo "2/4 Driver source"
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
git clone --quiet https://github.com/Fred78290/nct6687d "$work/src"
git -C "$work/src" checkout --quiet --detach "$COMMIT"
echo "$SHA256  $work/src/nct6687.c" | sha256sum --check --quiet
mkdir "$work/dkms"
cp "$work/src/"{dkms.conf,Kbuild,Makefile,nct6687.c} "$work/dkms/"

echo "3/4 Build and install (rebuilds itself after kernel updates)"
if sudo dkms status nct6687d/1 | grep -q nct6687d; then sudo dkms remove nct6687d/1 --all; fi
sudo dkms install "$work/dkms"

echo "4/4 Load it now and at every start"
echo "blacklist nct6683" | sudo tee /etc/modprobe.d/kraken-control-nct6687.conf >/dev/null
echo "nct6687" | sudo tee /etc/modules-load.d/kraken-control-nct6687.conf >/dev/null
sudo modprobe -r nct6683 2>/dev/null || true
sudo modprobe nct6687

for d in /sys/class/hwmon/hwmon*; do
  if [ "$(cat "$d/name")" = nct6687 ]; then
    echo; echo "Working. Fan connectors found:"
    for f in "$d"/fan*_input; do echo "  $(cat "${f%_input}_label"): $(cat "$f") RPM"; done
    exit 0
  fi
done
echo "The driver loaded but found no fan controller. Details: sudo dmesg | grep nct6687"; exit 1
