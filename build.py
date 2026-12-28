#!/usr/bin/env python3
"""Build Raspberry Pi images with rpi-image-gen, and optionally flash them.

    ./build.py list                              show the available configs
    ./build.py build build_host                  build -> output/build_host.img
    ./build.py build build_host --flash          ...then pick a disk from a list
    ./build.py build build_host --flash /dev/sdb ...then flash that disk
    ./build.py flash build_host [/dev/sdb]       flash an image that is already built
                                                 (add --no-env to leave the secrets off)
    ./build.py flash-image ~/Downloads/build_host.zip [/dev/sdb]
                                                 flash an image from elsewhere, eg from CI:
                                                 .img, .img.xz, or the run's artifact .zip
    ./build.py clean build_host                  remove the build tree for that config
    ./build.py backup ha_runner_host             copy the running device's app directory
                                                 (the docker layer's stack) to
                                                 environment/backup/; flashing that config
                                                 then restores the newest one on first boot
    ./build.py migrate ha_runner_host ~/Downloads/ha_runner_host.zip
                                                 move a running device onto the NVMe drive
                                                 fitted to it: back it up, then flash the
                                                 drive over SSH with the secrets and backup

This repository is one rpi-image-gen source tree, laid out like rpi-image-gen itself:

    config/NAME.yaml       a config, built with `./build.py build NAME`
    layer/                 layers: shared ones in layer/shared/, others per image
    resources/             files a config puts in the image, as ${@SRCROOT}/resources/...
    environment/           local keys and secrets (ssh.pub, *.psk, tokens), git-ignored.
                           Secrets are not built into images: flashing copies the files
                           a config lists under bootenv: files: onto the card's boot
                           partition, and the bootenv layer moves them into place at boot.
                           backup/ holds backups of devices' app directories.

The repository root is handed to rpi-image-gen as the source directory (-S), so its
layers and config are found automatically, alongside rpi-image-gen's own.

rpi-image-gen is a git submodule (rpi-image-gen/). After a fresh clone, fetch it with
`git submodule update --init`; set RPI_IMAGE_GEN to use a different checkout instead.
Add --dry-run (before the command) to print what would run without doing it.
"""
import argparse
import contextlib
import io
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE_DIR = ROOT  # passed to rpi-image-gen as -S
CONFIG_DIR = ROOT / "config"
BUILD_DIR = ROOT / "build"
OUTPUT_DIR = ROOT / "output"
ENV_DIR = ROOT / "environment"
BOOT_ENV_DIR = "environment"  # on the card's boot partition, where the bootenv layer looks
BACKUP_DIR = ENV_DIR / "backup"  # ./build.py backup writes here, a folder per config
# Where flashing puts a backup in the image's root filesystem, for the docker layer to
# restore on first start
DEVICE_RESTORE = "var/lib/docker-app/restore.tar.gz"
# Left out of backups, as paths in the app directory: what the image or the boot
# partition provides, logs, caches, recordings, and Home Assistant's own backups
BACKUP_EXCLUDES = (
    "./compose.yaml", "./compose.d", "./.env", "./.docker-app-started",
    "./config/home-assistant.log*", "./config/backups", "./config/tts",
    "./zigbee2mqtt/log",
    "./frigate/model_cache", "./frigate_media",
)
USING_SUBMODULE = "RPI_IMAGE_GEN" not in os.environ
RPI_IMAGE_GEN = Path(
    os.environ.get("RPI_IMAGE_GEN", ROOT / "rpi-image-gen" / "rpi-image-gen")
)

# A disk with any of these mounted is the machine we are running on: never a target.
SYSTEM_MOUNTS = {"/", "/boot", "/boot/firmware"}

dry_run = False


class ScriptError(Exception):
    """A problem worth telling the user about, without a traceback."""


# --- running commands ---------------------------------------------------------


@contextlib.contextmanager
def timed(label):
    """Print how long the enclosed steps took."""
    started = time.monotonic()
    try:
        yield
    finally:
        seconds = int(time.monotonic() - started)
        print(f"[time] {label}: {seconds // 60}m {seconds % 60:02d}s", flush=True)


def run(cmd):
    """Run a command that changes something. Only prints it under --dry-run."""
    print("$ " + shlex.join(str(part) for part in cmd), flush=True)
    if not dry_run:
        subprocess.run([str(part) for part in cmd], check=True)


def capture(cmd, cwd=None):
    """Run a read-only command and return its output. Always runs, even in a dry run."""
    result = subprocess.run(
        [str(part) for part in cmd],
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if result.returncode != 0:
        raise ScriptError(f"{shlex.join(str(p) for p in cmd)} failed:\n{result.stdout}")
    return result.stdout


# --- configs ------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    name: str  # what you type, e.g. build_host
    file: Path  # config/<name>.yaml

    @property
    def output_image(self):
        return OUTPUT_DIR / f"{self.name}.img"


def discover_configs():
    return [Config(path.stem, path) for path in sorted(CONFIG_DIR.glob("*.yaml"))]


def find_config(name):
    name = name.removesuffix(".yaml")
    configs = discover_configs()
    for config in configs:
        if config.name == name:
            return config
    available = ", ".join(c.name for c in configs) or "none"
    raise ScriptError(f"no config called '{name}' (available: {available})")


# --- rpi-image-gen ------------------------------------------------------------


def check_rpi_image_gen():
    """Make sure rpi-image-gen is there; if the submodule is not fetched, offer to fetch it."""
    if RPI_IMAGE_GEN.is_file():
        return
    if not USING_SUBMODULE:
        raise ScriptError(f"RPI_IMAGE_GEN points at {RPI_IMAGE_GEN}, which does not exist")

    fetch = ["git", "-C", ROOT, "submodule", "update", "--init", "--", "rpi-image-gen"]
    print("rpi-image-gen (a git submodule of this repository) has not been fetched yet.")
    if not sys.stdin.isatty():
        raise ScriptError(f"fetch it with: {shlex.join(str(part) for part in fetch)}")
    answer = input("Fetch it now? [Y/n] ").strip().lower()
    if answer not in ("", "y", "yes"):
        raise ScriptError("cancelled; rpi-image-gen is needed to build")
    run(fetch)
    if not dry_run and not RPI_IMAGE_GEN.is_file():
        raise ScriptError(f"still no {RPI_IMAGE_GEN} after fetching the submodule")


def rig_args(config):
    """The options every rpi-image-gen command needs to find this config."""
    return ["-S", SOURCE_DIR, "-c", config.file.name, "-B", BUILD_DIR]


def config_value(config, key):
    """A setting as the config resolves it (includes and overrides applied); "" if unset."""
    rig_dir = RPI_IMAGE_GEN.parent
    output = capture(
        [rig_dir / "bin" / "ig", "config", "-S", SOURCE_DIR, config.file],
        cwd=rig_dir,  # ig looks for its built-in configs relative to here
    )
    for line in output.splitlines():
        if line.startswith(f"CFG IGconf_{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def image_name(config):
    name = config_value(config, "image_name")
    if not name:
        raise ScriptError(f"could not work out the image name for '{config.name}'")
    return name


def config_settings(config):
    """The config file's own settings (not its includes), read with PyYAML rather than
    through ig, whose Python modules are Debian only, so this works on any Linux host."""
    try:
        import yaml
    except ImportError:
        raise ScriptError("reading the config needs PyYAML (python3-pyyaml on Fedora, "
                          "python3-yaml on Debian), or pass --no-env --no-backup") from None
    return yaml.safe_load(config.file.read_text()) or {}


def bootenv_files(config):
    """The config's bootenv: files:."""
    return str((config_settings(config).get("bootenv") or {}).get("files") or "").split()


def env_files(config):
    """The environment/ files the config wants on the card (bootenv: files:)."""
    names = bootenv_files(config)
    missing = [name for name in names if not (ENV_DIR / name).is_file()]
    if missing:
        raise ScriptError(
            f"'{config.name}' needs {', '.join(missing)} in {ENV_DIR.relative_to(ROOT)}/ "
            "(see the .example files there), or pass --no-env to flash without them"
        )
    return [ENV_DIR / name for name in names]


def latest_backup(config):
    """The newest backup of the config's device (./build.py backup), announced, or None."""
    found = sorted((BACKUP_DIR / config.name).glob("*.tar.gz"))
    if not found:
        return None
    backup = found[-1]
    hours = (time.time() - backup.stat().st_mtime) / 3600
    age = f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.0f} days"
    print(f"with backup {backup.relative_to(ROOT)} ({backup.stat().st_size / 1024**2:.0f} MiB, "
          f"taken {age} ago): restored on the device's first start if its app directory "
          "is new (--no-backup to leave it out)", flush=True)
    return backup


def find_built_image(config, started_at):
    """The newest <image name>.img under the build dir, and it must be from this build."""
    name = image_name(config)
    found = sorted(BUILD_DIR.rglob(f"{name}.img"), key=lambda p: p.stat().st_mtime)
    if not found:
        raise ScriptError(f"{name}.img not found under {BUILD_DIR}")
    newest = found[-1]
    if newest.stat().st_mtime < started_at:
        raise ScriptError(f"{newest} is older than this build; the build produced no image")
    return newest


def build(config):
    """Build the image, move it to output/<name>.img and return that path."""
    started_at = time.time()
    if not dry_run:
        BUILD_DIR.mkdir(parents=True, exist_ok=True)
    with timed("rpi-image-gen build"):
        run([RPI_IMAGE_GEN, "build", *rig_args(config)])
    if dry_run:
        return config.output_image
    built = find_built_image(config, started_at)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    # A move is instant on the same disk; a copy of a multi-GB image takes minutes.
    # Every build regenerates the image, so nothing needs it left in build/.
    print(f"moving {built} -> {config.output_image}", flush=True)
    shutil.move(built, config.output_image)
    return config.output_image


def clean(config):
    run([RPI_IMAGE_GEN, "clean", *rig_args(config)])


# --- disks --------------------------------------------------------------------


@dataclass(frozen=True)
class Disk:
    path: str
    size: int
    model: str
    transport: str
    removable: bool
    holds_system: bool

    def describe(self):
        gib = self.size / 1024**3
        return f"{self.path:<12} {gib:7.1f} GiB  {self.model or 'unknown model'}  ({self.transport or 'no transport info'})"


def holds_system(path):
    """True if the disk, or any partition on it, is mounted somewhere the system needs."""
    mounts = capture(["lsblk", "-nro", "MOUNTPOINT", path]).splitlines()
    return any(mount.strip() in SYSTEM_MOUNTS for mount in mounts)


def read_disks():
    output = capture(
        ["lsblk", "--json", "--bytes", "--output",
         "PATH,SIZE,TYPE,RM,HOTPLUG,TRAN,MODEL"]
    )
    disks = []
    for device in json.loads(output)["blockdevices"]:
        if device.get("type") != "disk":
            continue
        disks.append(
            Disk(
                path=device["path"],
                size=int(device["size"]),
                model=(device.get("model") or "").strip(),
                transport=device.get("tran") or "",
                removable=bool(device.get("rm") or device.get("hotplug")
                               or device.get("tran") == "usb"),
                holds_system=holds_system(device["path"]),
            )
        )
    return disks


def choose_disk():
    """Show a numbered list of safe target disks and return the one picked."""
    disks = read_disks()
    for disk in disks:
        if disk.holds_system:
            print(f"(not offered: {disk.path} holds the running system)")
    candidates = [d for d in disks if d.removable and not d.holds_system]
    if not candidates:
        raise ScriptError("no removable disks found - plug in the card or drive and try again")
    if not sys.stdin.isatty():
        raise ScriptError("no device given and not running interactively; pass a device path")

    print("Flash to which disk? Everything on it will be erased.")
    for number, disk in enumerate(candidates, start=1):
        print(f"  {number}) {disk.describe()}")
    while True:
        answer = input(f"Enter a number 1-{len(candidates)}, or q to quit: ").strip().lower()
        if answer in ("q", "quit"):
            raise ScriptError("cancelled")
        if answer.isdigit() and 1 <= int(answer) <= len(candidates):
            return candidates[int(answer) - 1].path
        print("Not a valid choice.")


def check_target(path, image_size, allow_fixed):
    """Refuse anything that is not a safe flash target. Returns the Disk if it is."""
    path = os.path.realpath(path)  # /dev/disk/by-id/... -> /dev/sdX
    if not os.path.exists(path):
        raise ScriptError(f"{path} does not exist")
    if not stat.S_ISBLK(os.stat(path).st_mode):
        raise ScriptError(f"{path} is not a block device")
    disks = {d.path: d for d in read_disks()}
    if path not in disks:
        raise ScriptError(f"{path} is not a whole disk (use /dev/sdX, not /dev/sdX1)")
    disk = disks[path]
    if disk.holds_system:
        raise ScriptError(f"{path} holds the running system (/ or /boot). Refusing.")
    if not disk.removable and not allow_fixed:
        raise ScriptError(f"{path} does not look removable; pass --allow-fixed if you are sure")
    if image_size and disk.size < image_size:
        raise ScriptError(f"{path} is smaller than the image ({disk.size} < {image_size} bytes)")
    return disk


def select_target(requested, allow_fixed):
    """Turn the --flash argument ('' = pick from a list) into a checked disk path."""
    path = requested or choose_disk()
    return check_target(path, image_size=0, allow_fixed=allow_fixed).path


def unmount_partitions(disk_path):
    for line in capture(["lsblk", "-nro", "PATH,MOUNTPOINT", disk_path]).splitlines():
        part, _, mountpoint = line.partition(" ")
        if mountpoint in SYSTEM_MOUNTS:
            raise ScriptError(f"refusing to unmount {mountpoint}: it is part of the running system")
        if mountpoint.startswith("/"):  # skips "[SWAP]" and empty entries
            run(["sudo", "umount", part])


def partition(disk_path, fstype, what):
    """The partition with that filesystem on a freshly flashed disk."""
    output = capture(["lsblk", "--json", "--output", "PATH,TYPE,FSTYPE", disk_path])
    for part in json.loads(output)["blockdevices"]:  # a flat list: the disk, then its partitions
        if part.get("type") == "part" and part.get("fstype") == fstype:
            return part["path"]
    raise ScriptError(f"no {what} ({fstype}) partition found on {disk_path} after flashing")


def copy_env(disk_path, files):
    """Put the secrets on the card's boot partition, for the bootenv layer to install."""
    part = "<boot partition>" if dry_run else partition(disk_path, "vfat", "boot")
    unmount_partitions(disk_path)  # in case the desktop has just mounted it
    with tempfile.TemporaryDirectory(prefix="pi-boot-") as mountpoint:
        run(["sudo", "mount", part, mountpoint])
        try:
            target = f"{mountpoint}/{BOOT_ENV_DIR}"
            run(["sudo", "install", "-d", target])
            run(["sudo", "install", "-m", "0600", *files, target])
        finally:
            run(["sudo", "umount", mountpoint])
    print(f"copied {', '.join(f.name for f in files)} to {BOOT_ENV_DIR}/ on the boot partition")


def copy_backup(disk_path, backup):
    """Put the backup in the image's root filesystem, where the docker layer finds it. Not
    on the boot partition with the secrets: that has room for little more than the kernel."""
    part = "<root partition>" if dry_run else partition(disk_path, "ext4", "root")
    unmount_partitions(disk_path)
    with tempfile.TemporaryDirectory(prefix="pi-root-") as mountpoint:
        run(["sudo", "mount", part, mountpoint])
        try:
            if not dry_run and shutil.disk_usage(mountpoint).free < backup.stat().st_size + 2**26:
                raise ScriptError(f"no room for {backup.name} on the root partition; "
                                  "the device starts without it")
            run(["sudo", "install", "-D", "-m", "0600", "-o", "root", "-g", "root",
                 backup, f"{mountpoint}/{DEVICE_RESTORE}"])
        finally:
            run(["sudo", "umount", mountpoint])
    print(f"copied {backup.name} to /{DEVICE_RESTORE} on the root partition")


def image_size(image):
    """The size of the disk image, uncompressed."""
    if image.suffix != ".xz":
        return image.stat().st_size
    for line in capture(["xz", "--robot", "--list", image]).splitlines():
        fields = line.split("\t")
        if fields[0] == "file":
            return int(fields[4])
    raise ScriptError(f"could not read the uncompressed size of {image}")


def write_image(image, disk_path):
    dd = ["sudo", "dd", f"of={disk_path}", "bs=4M", "conv=fsync", "status=progress"]
    if image.suffix != ".xz":
        run([*dd[:2], f"if={image}", *dd[2:]])
        return
    dd.append("iflag=fullblock")  # reads from a pipe can come back short
    print(f"$ xz -dc {shlex.quote(str(image))} | {shlex.join(dd)}", flush=True)
    if dry_run:
        return
    subprocess.run(["sudo", "-v"], check=True)  # ask for the password before the pipe starts
    xz = subprocess.Popen(["xz", "-dc", str(image)], stdout=subprocess.PIPE)
    try:
        subprocess.run(dd, stdin=xz.stdout, check=True)
    finally:
        xz.stdout.close()
        if xz.wait() != 0:
            raise ScriptError(f"xz could not decompress {image}; the card is not usable")


def flash(image, disk_path, allow_fixed, env=(), backup=None):
    """Write the image (.img or .img.xz) to the disk, then the env files onto its boot
    partition and the backup into its root. Checks the disk again, as a long build can
    change things."""
    if not dry_run and not image.is_file():
        raise ScriptError(f"{image} not found - build it first")
    size = image_size(image) if image.is_file() else 0
    disk = check_target(disk_path, size, allow_fixed)
    print(f"Flashing {image.name} to {disk.describe()}", flush=True)
    unmount_partitions(disk.path)
    with timed("flash"):
        write_image(image, disk.path)
        run(["sync"])
    if env or backup:
        # The kernel still has the partitions from before the image was written
        run(["sudo", "blockdev", "--rereadpt", disk.path])
        run(["sudo", "udevadm", "settle"])
    if env:
        copy_env(disk.path, env)
    if backup:
        copy_backup(disk.path, backup)
    print(f"done - safe to remove {disk.path}")


# --- commands -----------------------------------------------------------------


def cmd_list(args):
    configs = discover_configs()
    if not configs:
        print(f"no configs found in {CONFIG_DIR}")
    for config in configs:
        print(f"{config.name:<20} {config.file.relative_to(ROOT)}")


def cmd_build(args):
    config = find_config(args.config)
    check_rpi_image_gen()  # before asking about a disk or starting a long build
    target = None
    env = ()
    backup = None
    if args.flash is not None:
        env = () if args.no_env else env_files(config)  # missing files fail now, not after the build
        backup = None if args.no_backup else latest_backup(config)
        target = select_target(args.flash, args.allow_fixed)  # choose now, not after the build
    image = build(config)
    if target:
        flash(image, target, args.allow_fixed, env, backup)


def cmd_flash(args):
    config = find_config(args.config)
    env = () if args.no_env else env_files(config)
    backup = None if args.no_backup else latest_backup(config)
    target = select_target(args.device or "", args.allow_fixed)
    flash(config.output_image, target, args.allow_fixed, env, backup)


def unpack_artifact(zip_path, into):
    """A CI run's artifact download: a .zip holding <config>.img.xz and its .sha256."""
    with zipfile.ZipFile(zip_path) as archive:
        images = [n for n in archive.namelist() if n.endswith((".img", ".img.xz"))]
        if len(images) != 1:
            raise ScriptError(f"{zip_path.name} should hold one .img or .img.xz, not {len(images)}")
        print(f"unpacking {zip_path.name}", flush=True)
        archive.extractall(into)
    return Path(into) / images[0]


def verify_checksum(image):
    sums = image.with_name(image.name + ".sha256")
    if not sums.is_file():
        print(f"(no {sums.name} next to it, so its checksum is not checked)")
        return
    print(f"checking {image.name} against {sums.name}", flush=True)
    capture(["sha256sum", "--check", "--strict", sums.name], cwd=image.parent)


def config_for_image(image, name):
    """The config whose environment/ files go on the card: --config, or the file name."""
    guess = image.name.removesuffix(".xz").removesuffix(".img")
    try:
        return find_config(name or guess)
    except ScriptError as err:
        if name:
            raise
        raise ScriptError(f"{err}; name the config with --config, "
                          "or pass --no-env --no-backup") from None


@contextlib.contextmanager
def opened_image(path):
    """The .img or .img.xz to flash, from that or a CI artifact .zip, checksum checked."""
    image = Path(path).expanduser().resolve()
    if not image.is_file():
        raise ScriptError(f"{image} not found")
    # Unpacked next to the download, not in /tmp, which may be RAM
    with tempfile.TemporaryDirectory(prefix=".flash-image-", dir=image.parent) as unpacked:
        if image.suffix == ".zip":
            image = unpack_artifact(image, unpacked)
        elif not image.name.endswith((".img", ".img.xz")):
            raise ScriptError(f"{image.name} is not a .img, .img.xz or .zip")
        verify_checksum(image)
        yield image


def cmd_flash_image(args):
    with opened_image(args.image) as image:
        config = None
        if not (args.no_env and args.no_backup):
            config = config_for_image(image, args.config)
        env = () if args.no_env else env_files(config)
        backup = None if args.no_backup else latest_backup(config)
        target = select_target(args.device or "", args.allow_fixed)
        flash(image, target, args.allow_fixed, env, backup)


REMOTE_BACKUP = """set -eu
appdir=
for d in {appdirs}; do
    if [ -f "$d/compose.yaml" ]; then appdir=$d; break; fi
done
[ -n "$appdir" ] || {{ echo "no compose.yaml in {appdirs}" >&2; exit 1; }}
echo "backing up $appdir on $(hostname); its stack is stopped until that is done" >&2
systemctl stop docker-app.service
# Started again however this ends: an error, Ctrl-C, or the connection dropping. Nothing
# is printed first, as that can fail with the connection gone.
trap 'systemctl start docker-app.service' EXIT
trap 'exit 1' HUP INT TERM
tar -C "$appdir" --anchored {excludes} -czf - .
{after}"""


def device_host(config, settings, host):
    """Where to SSH to: --host, or the config's user1@<hostname>.local."""
    if host:
        return host
    device = settings.get("device") or {}
    if not device.get("hostname"):
        raise ScriptError(f"'{config.name}' sets no device: hostname:; pass --host USER@HOST")
    return (f"{device['user1']}@" if device.get("user1") else "") + f"{device['hostname']}.local"


def ssh(host, remote_command, **kwargs):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", host, remote_command], **kwargs)


def take_backup(config, settings, host, extra_excludes=(), keep_stopped=False):
    """Copy the device's app directory, with its stack stopped so that the databases in it
    are consistent, to environment/backup/<config>/<date>.tar.gz. The stack starts again
    afterwards, unless keep_stopped (and the backup worked on the device's side)."""
    docker = settings.get("docker") or {}
    if not docker.get("compose"):
        raise ScriptError(f"'{config.name}' has no docker stack (docker: compose:) to back up")
    user = docker.get("user") or "docker-user"
    # Where the config keeps it, or where an older image did
    appdirs = [d for d in (docker.get("appdir"), f"/home/{user}/app") if d]
    excludes = [*BACKUP_EXCLUDES, *("./" + e.removeprefix("./").strip("/") for e in extra_excludes)]
    script = REMOTE_BACKUP.format(
        appdirs=" ".join(shlex.quote(d) for d in appdirs),
        excludes=" ".join(shlex.quote(f"--exclude={e}") for e in excludes),
        after="trap - EXIT  # the stack stays stopped\n" if keep_stopped else "",
    )
    folder = BACKUP_DIR / config.name
    backup = folder / time.strftime("%Y%m%d-%H%M%S.tar.gz")
    print(f"$ ssh -o BatchMode=yes {host} 'sudo sh -c ...' > {backup.relative_to(ROOT)}", flush=True)
    if dry_run:
        print(script)
        return None
    folder.mkdir(parents=True, exist_ok=True)
    partial = backup.with_name(backup.name + ".part")
    try:
        with open(partial, "wb", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
            if ssh(host, "sudo sh -c " + shlex.quote(script), stdout=out).returncode != 0:
                raise ScriptError(f"the backup failed (see above). It needs SSH to {host} as a "
                                  "user with passwordless sudo; pass --host USER@HOST for another")
        with tarfile.open(partial, "r:gz") as archive:  # reads it all, so a cut-off one fails here
            names = archive.getnames()
        tops = sorted({n.removeprefix("./").split("/")[0] for n in names} - {"", "."})
        if not tops:
            raise ScriptError("the backup is empty")
        partial.rename(backup)
    finally:
        partial.unlink(missing_ok=True)
    print(f"{backup.relative_to(ROOT)}: {backup.stat().st_size / 1024**2:.1f} MiB, "
          f"{len(names)} entries: {', '.join(tops)}", flush=True)
    return backup


def cmd_backup(args):
    config = find_config(args.config)
    settings = config_settings(config)
    host = device_host(config, settings, args.host)
    if take_backup(config, settings, host, args.exclude):
        print(f"./build.py flash {config.name} (and build --flash, flash-image, migrate) restores it")


# --- migrating a device onto a disk fitted to it ----------------------------------

# Run on the device as root, with a tar of environment/<files> and restore.tar.gz on stdin,
# after the image has been written to the disk
REMOTE_PLACE = """set -eu
dev={device}
blockdev --rereadpt "$dev"
udevadm settle
part() {{ lsblk -nrpo PATH,TYPE,FSTYPE "$dev" | awk -v t="$1" '$2 == "part" && $3 == t {{ print $1; exit }}'; }}
boot=$(part vfat)
root=$(part ext4)
if [ -z "$boot" ] || [ -z "$root" ]; then
    echo "no boot (vfat) and root (ext4) partitions on $dev after writing the image" >&2
    exit 1
fi
work=$(mktemp -d)
trap 'umount -q "$work/mnt" 2>/dev/null || true; rm -rf "$work"' EXIT
mkdir "$work/in" "$work/mnt"
tar -xf - -C "$work/in"
if [ -d "$work/in/environment" ]; then
    mount "$boot" "$work/mnt"
    install -d "$work/mnt/{boot_env}"
    install -m 0600 "$work/in/environment/"* "$work/mnt/{boot_env}/"
    umount "$work/mnt"
    echo "copied $(ls "$work/in/environment" | tr '\\n' ' ')to {boot_env}/ on the boot partition" >&2
fi
if [ -f "$work/in/restore.tar.gz" ]; then
    mount "$root" "$work/mnt"
    install -D -m 0600 -o root -g root "$work/in/restore.tar.gz" "$work/mnt/{restore}"
    umount "$work/mnt"
    echo "copied the backup to /{restore} on the root partition" >&2
fi
"""


def remote_disk(host, device):
    """The disk on the device to write to, checked: (size in bytes, description)."""
    result = ssh(host, "lsblk --json --bytes --list --output PATH,TYPE,SIZE,MODEL,MOUNTPOINT "
                 + shlex.quote(device), text=True, capture_output=True)
    if result.returncode != 0:
        if "not a block device" in result.stderr or "No such file" in result.stderr \
                or "does not exist" in result.stderr or "not found" in result.stderr:
            raise ScriptError(
                f"{host} has no {device}. Fit the NVMe drive and start the Pi from its SD card "
                "as usual. If the drive is on the official M.2 HAT+ it shows up by itself; on "
                "another board, add dtparam=pciex1 to /boot/firmware/config.txt there and reboot")
        raise ScriptError(f"could not look at {device} on {host}:\n{result.stderr.strip()}")
    entries = json.loads(result.stdout)["blockdevices"]
    disk = entries[0]
    if disk.get("type") not in ("disk", "loop"):
        raise ScriptError(f"{device} on {host} is not a whole disk")
    mounted = [e["mountpoint"] for e in entries if e.get("mountpoint")]
    if mounted:
        raise ScriptError(f"{device} on {host} is in use (mounted on {', '.join(mounted)}); "
                          "it is not the drive to write to, or unmount it first")
    size = int(disk["size"])
    model = (disk.get("model") or "").strip() or "unknown model"
    return size, f"{device} on {host} ({size / 1000**3:.0f} GB, {model})"


def remote_write(host, device, image):
    """Stream the image to the device's disk; an .xz one is sent compressed."""
    dd = f"sudo dd of={shlex.quote(device)} bs=4M iflag=fullblock conv=fsync status=progress"
    remote = f"xz -dc | {dd}" if image.suffix == ".xz" else dd
    print(f"$ ssh {host} {shlex.quote(remote)} < {image.name}", flush=True)
    if dry_run:
        return
    with open(image, "rb") as source:
        if ssh(host, remote, stdin=source).returncode != 0:
            raise ScriptError(f"writing the image to {device} on {host} failed (see above)")


def remote_place(host, device, env, backup):
    """Put the secrets on the device's new boot partition and the backup in its root."""
    print(f"$ ssh {host} 'sudo sh -c ...' (secrets and backup onto {device})", flush=True)
    if dry_run:
        return
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as archive:
        for path in env:
            archive.add(path, arcname=f"environment/{path.name}")
        if backup:
            archive.add(backup, arcname="restore.tar.gz")
    script = REMOTE_PLACE.format(device=shlex.quote(device), boot_env=BOOT_ENV_DIR,
                                 restore=DEVICE_RESTORE)
    if ssh(host, "sudo sh -c " + shlex.quote(script), input=payload.getvalue()).returncode != 0:
        raise ScriptError(f"putting the secrets and backup on {device} on {host} failed")


def confirm(question):
    if not sys.stdin.isatty():
        raise ScriptError("not running interactively; pass --yes to go ahead without asking")
    return input(question).strip().lower() in ("y", "yes")


def cmd_migrate(args):
    config = find_config(args.config)
    settings = config_settings(config)
    host = device_host(config, settings, args.host)
    has_stack = bool((settings.get("docker") or {}).get("compose"))
    env = () if args.no_env else env_files(config)
    with opened_image(args.image) as image:
        size, target = remote_disk(host, args.device)
        needed = image_size(image)
        if size < needed:
            raise ScriptError(f"{target} is smaller than the image ({size} < {needed} bytes)")
        backing_up = has_stack and not args.no_backup
        print(f"\nThis will, on {host}:")
        if backing_up:
            print("  - stop the Docker stack and back it up to environment/backup/; the stack then "
                  "stays stopped, so nothing changes after the backup")
        print(f"  - ERASE {target} and write {image.name} to it")
        print(f"  - put {'the secrets' if env else 'no secrets'} on it"
              + (", and the backup, to restore on its first start" if backing_up else ""))
        print("The SD card is left as it is: put it back in to go back to the old system.")
        if not args.yes and not dry_run and not confirm("Go ahead? [y/N] "):
            raise ScriptError("cancelled; nothing changed")
        backup = take_backup(config, settings, host, args.exclude, keep_stopped=True) \
            if backing_up else None
        try:
            with timed("write"):
                remote_write(host, args.device, image)
            if env or backup:
                remote_place(host, args.device, env, backup)
        except (ScriptError, KeyboardInterrupt):
            if backing_up:
                print(f"\nThe stack on {host} is still stopped. It starts again when the Pi "
                      f"restarts, or now with: ssh {host} sudo systemctl start docker-app",
                      file=sys.stderr)
            raise
    name = host.rpartition("@")[2]
    print(f"\nDone: {target} holds the new system.")
    print(f"Next: power the Pi off, take the SD card out (keep it), and power it on. It starts "
          f"from the NVMe drive and comes back as {name} in a few minutes.")
    print(f"It has a new SSH host key, so first: ssh-keygen -R {name}")
    if not dry_run and sys.stdin.isatty() and confirm(f"Power {name} off now? [y/N] "):
        ssh(host, "sudo systemctl poweroff")
        print("Powering off. Wait for the green light to stop flashing before taking the SD out.")


def cmd_clean(args):
    config = find_config(args.config)
    check_rpi_image_gen()
    clean(config)


# --- command line -------------------------------------------------------------


def device_path(value):
    if value and not value.startswith("/dev/"):
        raise argparse.ArgumentTypeError(
            f"'{value}' is not a device path (put --flash last, or give it /dev/sdX)"
        )
    return value


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Build Raspberry Pi images with rpi-image-gen, and optionally flash them."
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="print the commands that would change something, and don't run them")
    commands = parser.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list", help="show the available configs")
    listing.set_defaults(func=cmd_list)

    building = commands.add_parser("build", help="build a config")
    building.add_argument("config", help="config name, e.g. build_host")
    building.add_argument("--flash", nargs="?", const="", type=device_path, metavar="DEVICE",
                          help="flash afterwards; without DEVICE, pick from a list")
    building.add_argument("--allow-fixed", action="store_true",
                          help="allow flashing a disk that does not look removable")
    building.add_argument("--no-env", action="store_true",
                          help="don't copy the config's environment/ files onto the card")
    building.add_argument("--no-backup", action="store_true",
                          help="don't put the newest backup from environment/backup/ "
                               "in the image")
    building.set_defaults(func=cmd_build)

    flashing = commands.add_parser("flash", help="flash an image that is already built")
    flashing.add_argument("config", help="config name, e.g. build_host")
    flashing.add_argument("device", nargs="?", type=device_path,
                          help="target disk; omit to pick from a list")
    flashing.add_argument("--allow-fixed", action="store_true",
                          help="allow flashing a disk that does not look removable")
    flashing.add_argument("--no-env", action="store_true",
                          help="don't copy the config's environment/ files onto the card")
    flashing.add_argument("--no-backup", action="store_true",
                          help="don't put the newest backup from environment/backup/ "
                               "in the image")
    flashing.set_defaults(func=cmd_flash)

    flashing_image = commands.add_parser(
        "flash-image", help="flash a pre-built image (.img, .img.xz, or a CI artifact .zip)")
    flashing_image.add_argument("image", help="the image file, eg ~/Downloads/build_host.zip")
    flashing_image.add_argument("device", nargs="?", type=device_path,
                                help="target disk; omit to pick from a list")
    flashing_image.add_argument("--config", metavar="NAME",
                                help="config whose environment/ files go on the card "
                                     "(default: from the image's file name)")
    flashing_image.add_argument("--allow-fixed", action="store_true",
                                help="allow flashing a disk that does not look removable")
    flashing_image.add_argument("--no-env", action="store_true",
                                help="don't copy the config's environment/ files onto the card")
    flashing_image.add_argument("--no-backup", action="store_true",
                                help="don't put the newest backup from environment/backup/ "
                                     "in the image")
    flashing_image.set_defaults(func=cmd_flash_image)

    backing_up = commands.add_parser(
        "backup", help="copy a running device's app directory (the docker layer's stack)")
    backing_up.add_argument("config", help="the device's config, e.g. ha_runner_host")
    backing_up.add_argument("--host", metavar="USER@HOST",
                            help="where to SSH to (default: the config's user1@<hostname>.local)")
    backing_up.add_argument("--exclude", metavar="PATH", action="append", default=[],
                            help="leave out this path in the app directory, eg frigate "
                                 "(repeatable; tar patterns)")
    backing_up.set_defaults(func=cmd_backup)

    migrating = commands.add_parser(
        "migrate", help="move a running device onto an NVMe drive fitted to it, with its data")
    migrating.add_argument("config", help="the config to put on the drive, e.g. ha_runner_host")
    migrating.add_argument("image", help="its image: .img, .img.xz or a CI artifact .zip")
    migrating.add_argument("--host", metavar="USER@HOST",
                           help="where to SSH to (default: the config's user1@<hostname>.local)")
    migrating.add_argument("--device", default="/dev/nvme0n1",
                           help="the disk on the device to write to (default: %(default)s)")
    migrating.add_argument("--exclude", metavar="PATH", action="append", default=[],
                           help="leave this path in the app directory out of the backup "
                                "(repeatable)")
    migrating.add_argument("--no-env", action="store_true",
                           help="don't put the config's environment/ files on the drive")
    migrating.add_argument("--no-backup", action="store_true",
                           help="don't back up the stack or restore it on the drive")
    migrating.add_argument("--yes", action="store_true", help="don't ask before erasing the drive")
    migrating.set_defaults(func=cmd_migrate)

    cleaning = commands.add_parser("clean", help="remove the build tree for a config")
    cleaning.add_argument("config", help="config name, e.g. build_host")
    cleaning.set_defaults(func=cmd_clean)

    return parser.parse_args(argv)


def main(argv=None):
    global dry_run
    args = parse_args(argv)
    dry_run = args.dry_run
    try:
        with timed("total"):
            args.func(args)
    except ScriptError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as err:
        print(f"error: command failed with exit code {err.returncode}", file=sys.stderr)
        return err.returncode or 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
