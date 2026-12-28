#!/bin/sh
# Builds dist/kraken-control_VERSION_all.deb. Needs no root and no extra tools.
set -eu
umask 022
cd "$(dirname "$0")/.."
V=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' krakenctl/__init__.py)
R=$(mktemp -d); trap 'rm -rf "$R"' EXIT
install -d "$R/DEBIAN" "$R/usr/lib/kraken-control/krakenctl" "$R/usr/bin" "$R/usr/sbin"
install -m644 krakenctl/*.py krakenctl/style.css "$R/usr/lib/kraken-control/krakenctl/"
for x in "usr/bin/kraken-control app" "usr/sbin/kraken-controld daemon"; do
  set -- $x
  printf '#!/usr/bin/python3 -I\nimport sys\nsys.path.insert(0, "/usr/lib/kraken-control")\nfrom krakenctl.%s import main\nraise SystemExit(main())\n' "$2" > "$R/$1"
  chmod 755 "$R/$1"
done
install -Dm644 packaging/kraken-control.service "$R/usr/lib/systemd/system/kraken-control.service"
install -Dm644 packaging/io.github.kraken_control.desktop "$R/usr/share/applications/io.github.kraken_control.desktop"
install -Dm644 packaging/icon.svg "$R/usr/share/icons/hicolor/scalable/apps/io.github.kraken_control.svg"
cat > "$R/DEBIAN/control" <<C
Package: kraken-control
Version: $V
Architecture: all
Maintainer: Kraken Control <root@localhost>
Section: utils
Priority: optional
Depends: python3 (>= 3.11), python3-usb, python3-pil, python3-cairo, python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, fonts-ubuntu
Description: Fan curves, temperatures and LCD for the NZXT Kraken 2023
 A background service that runs fan curves and the Kraken screen, and a window to set them up.
C
cat > "$R/DEBIAN/postinst" <<'C'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
  systemctl daemon-reload
  systemctl enable kraken-control.service
  systemctl restart kraken-control.service || echo "The service did not start: journalctl -u kraken-control"
fi
C
cat > "$R/DEBIAN/prerm" <<'C'
#!/bin/sh
set -e
if [ "$1" = remove ]; then systemctl disable --now kraken-control.service || true; fi
C
cat > "$R/DEBIAN/postrm" <<'C'
#!/bin/sh
set -e
systemctl daemon-reload || true
if [ "$1" = purge ]; then rm -rf /var/lib/kraken-control; fi
C
chmod 755 "$R"/DEBIAN/post* "$R"/DEBIAN/prerm; chmod 755 "$R"
mkdir -p dist
dpkg-deb --root-owner-group --build "$R" "dist/kraken-control_${V}_all.deb"
