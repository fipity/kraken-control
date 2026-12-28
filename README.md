# Kraken Control

Fan curves, presets, temperatures and the LCD for an NZXT Kraken 2023 (240) on Ubuntu 26.04.

![Cooling page with a fan curve](docs/cooling.png)
![LCD page](docs/lcd.png)

(Screenshots use simulated readings.)

- **Service** (`kraken-control.service`): starts at boot, runs the fan curves and the Kraken screen. The window does not need to be open.
- **App** (`Kraken Control` in the app menu): temperatures, curves, presets, LCD, and finding out which fan is which.
- **Tray icon**: closing the window keeps the app in the system tray, with temperatures in its menu. The ⋮ menu has "Open in the tray at login" and "Quit". Quitting the app does not stop the fan service.

## Hardware

Tested on one PC only:

- NZXT Kraken 240 (2023, non-Elite, USB `1e71:300e`) with LCD firmware 2.0.0. Other LCD firmware major versions are refused.
- MSI MAG B650 TOMAHAWK WIFI (NCT6687D), Ryzen 7 7700X, Radeon RX 7700 XT / 7800 XT.
- Ubuntu 26.04, kernel 7.0, Secure Boot off.

## Install

    packaging/build-deb.sh
    sudo apt install ./dist/kraken-control_*_all.deb
    ./driver/install-fan-driver.sh        # only for motherboard fans (community nct6687d driver)

The driver script is for motherboards with an NCT6687D chip. Read it first: it installs a kernel module.
Then open Kraken Control, go to Fan Setup, and give each fan a name and a job.

## Remove

    sudo apt purge kraken-control
    ./driver/remove-fan-driver.sh

## Safety

- CPU at 95 °C or coolant at 55 °C for 5 seconds: everything the app controls goes to 100%.
- The pump never runs below 30%, radiator fans never below 20%.
- A curve cannot make a fan slow down as it gets hotter. A lost sensor means full speed.
- If the service stops, crashes or hangs, motherboard fans return to the BIOS and the Kraken uses a safe curve stored on the cooler.
- Fans you have not assigned in Fan Setup are never touched.

## Problems

- **A fan stays at one speed:** 3-pin fans need their connector set to DC in the BIOS. 4-pin fans need PWM.
- **A 3-pin fan stops on a quiet preset:** raise the lowest points of its curve. The ones tested here needed about 30% to start.
- **Graphics temperature missing just after boot:** it appears once the graphics driver has loaded.

    systemctl status kraken-control
    journalctl -u kraken-control -b
    sudo dmesg | grep nct6687

Do not run another fan or Kraken program (CoolerControl, liquidctl) at the same time.

## Development

    python3 -m unittest tests.test_all    # simulated hardware, touches nothing real
    dbus-run-session python3 -m tests.ui_check DIR fans    # drives the window (also: screens, tray)
    packaging/build-deb.sh

LCD protocol knowledge comes from [liquidctl](https://github.com/liquidctl/liquidctl).

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE). Not made or endorsed by NZXT. Use at your own risk: this controls your cooling.
