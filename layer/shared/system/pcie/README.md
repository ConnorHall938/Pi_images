# pcie layer

Turns on the Raspberry Pi 5's PCIe connector, for an NVMe board that isn't a HAT+, such as the 52Pi P33 M.2 NVMe and PoE+ HAT. A HAT+ board (like the official M.2 HAT+) carries an ID chip and the Pi turns PCIe on by itself; any other board needs this to use, or boot from, its drive. Shared: any Pi 5 config can use it.

```yaml
layer:
  nvme: pcie
```

There are no variables. It adds `dtparam=pciex1` to `/boot/firmware/config.txt`. The connector runs at PCIe Gen 2, the speed the Pi 5 is certified for, which is plenty for a drive holding the system and a Docker stack. Gen 3 (`dtparam=pciex1_gen=3`) is faster but not certified.

## The bootloader

To boot from such a drive, the bootloader also has to look for it. That is a setting in the Pi's own EEPROM, not in the image, so it is set once per Pi, on the Pi:

```bash
sudo rpi-eeprom-config --edit    # add the lines below under [all], save, reboot
```

```
PCIE_PROBE=1           # look for the NVMe drive on a board that isn't HAT+
PSU_MAX_CURRENT=5000   # only when powered over PoE+: the Pi can't ask a PoE HAT what it can supply
```

Keep `BOOT_ORDER=0xf461` (SD card, then NVMe, then USB): with an SD card in, the Pi starts from it, which is how `./build.py migrate` writes the drive, and taking the card out starts it from the drive.

The change is applied on the next boot from the SD card. Check it afterwards with `vcgencmd bootloader_config`.

## Notes

- 52Pi: don't plug a USB-C power supply into the Pi while the PoE+ HAT is powering it.
- The P33 takes M-key NVMe drives, 2230 to 2280 long. M.2 SATA drives don't work.
