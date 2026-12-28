# datapart layer

A data partition on the boot disk that survives the disk being reflashed, mounted at `/data`. Put the things a device keeps (the [docker](../../apps/docker/README.md) layer's app directory, with Home Assistant's, Zigbee2MQTT's and Frigate's data) there, and writing a new image no longer resets them. Shared: any config can use it.

```yaml
layer:
  datapart: datapart

docker:
  appdir: /data/app
```

## How it works

An image is a few GiB, and writing it to a disk replaces the partition table and everything up to the image's end. Everything past that is left as it was. This layer keeps the data partition far past it, at a fixed place (64 GiB in by default):

```
| boot | root  (grows up to the data partition)          | data (/data, the rest of the disk) |
0                                                         64 GiB                               end
```

Early at every boot, before the local filesystems are ready, `datapart`:

1. finds the boot disk (the disk root is on, SD card or NVMe);
2. adds a partition at 64 GiB to the partition table if there isn't one, as after a reflash (the new image's table has only boot and root);
3. makes an ext4 filesystem labelled `pidata` on it if it has none, which happens only the first time;
4. mounts it at `/data`.

Then growfs grows root only up to it. After a reflash the same partition comes back with its data. A partition at 64 GiB with anything other than an ext4 filesystem labelled `pidata` on it is left alone.

## Variables

| Variable | Default  | Meaning |
|----------|----------|---------|
| `start`  | `64`     | Where the data partition starts, in GiB from the start of the disk. It caps root at a little under this. It has to be the same in every image written to the disk, or the old data isn't found. A disk with less than 1 GiB past it gets no data partition, and `/data` is an ordinary directory on root. |
| `label`  | `pidata` | The data filesystem's label. |
| `mount`  | `/data`  | Where it is mounted. |

## Flashing

Only `./build.py flash` (or anything else that writes the image with `dd`) is known to keep the data. Tools that clean the disk first don't. Raspberry Pi Imager and some others erase or discard the whole disk before writing, and that loses the data partition. Either way the device boots, with an empty `/data` (unless flashing restored a backup into it; see the docker layer).

To move a Pi that runs from an SD card onto an NVMe drive fitted to it, with its data, use `./build.py migrate <config> <image>` from the computer (see the top-level README). To reflash an NVMe drive, either take it out and flash it from a computer in a USB M.2 enclosure (`./build.py flash <config>`, adding `--allow-fixed` if the enclosure doesn't look removable), or boot the device from an SD card and flash the drive in place with `./build.py flash-image <image or CI .zip> /dev/nvme0n1 --allow-fixed --config <config>`.

## What it installs

- `e2fsprogs` and `fdisk` (for `mkfs.ext4` and `sfdisk`).
- `/usr/local/sbin/datapart`: the script, from `datapart.d/customize.overlay/`.
- `/etc/systemd/system/datapart.service`: runs it at every boot, before `local-fs.target`, so before [bootenv](../bootenv/README.md) (which puts secrets in the app directory), growfs and every service.
- Drop-ins that make `growfs-first-boot.service` and `docker-app.service` wait for it and not run if it fails. If it fails, the data may be on the disk without its partition table entry, and growing root would write over it. Starting the stack would start it afresh on root.
- `/etc/default/datapart`: the variables.
- `/data`: the mount point.

## Notes

- `journalctl -u datapart` shows what it did. If it failed, the stack and growfs didn't start; fix the cause and reboot.
- Back up what matters anyway, eg the stack with `./build.py backup <config>`, which flashing restores onto a new disk. This layer protects the data from reflashing, not from the disk dying.
- To start afresh, stop what uses it (`sudo systemctl stop docker-app`), `sudo umount /data`, wipe its filesystem signature (`sudo wipefs -a /dev/nvme0n1p3`, or `/dev/mmcblk0p3` on an SD card) and reboot. A new, empty filesystem is made.
- An existing device without a data partition, whose root already fills the disk, can't have one added (`datapart` refuses, since root reaches past 64 GiB). Reflash it.
