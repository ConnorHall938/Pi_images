# docker layer

Runs a Docker Compose stack at boot, as a dedicated user. Builds on rpi-image-gen's `docker-debian-trixie` layer (engine, CLI, compose plugin), which is pulled in automatically. Shared: any config can use it.

## Using it

```yaml
layer:
  containers: docker  # the key name is arbitrary; the value is the layer name

docker:
  user: appuser
  compose: ${@SRCROOT}/resources/homeassistant/compose.yaml
  files:   ${@SRCROOT}/resources/homeassistant/files
  envfile: homeassistant.env   # from the boot partition, not the build
  secrets: app-secret.yaml=app/secret.yaml
  appdir:  /data/app           # optional; ~/app/ if unset

bootenv:
  files: homeassistant.env app-secret.yaml
```

`compose` is required; everything else is optional. Keep the compose file and `files` in the repo's `resources/` folder. The env file and the secrets go in `environment/` (git-ignored), and `./build.py flash` copies them onto the card because they are listed under `bootenv: files:`.

## Variables

| Variable   | Default       | Meaning |
|------------|---------------|---------|
| `user`     | `docker-user` | Account the stack runs as. Created if it doesn't exist, and added to the `docker` group. Membership of that group is root-equivalent on the device. |
| `appdir`   | *(empty)*     | The directory on the device that holds the stack, as an absolute path, no spaces. Empty means `/home/<user>/app`. Put it on a disk that survives reflashing, such as the [datapart](../../system/datapart/README.md) layer's `/data`, and the containers keep their data across reflashes. |
| `compose`  | **required**  | The compose file on the build host, as an absolute path, no spaces. Installed as `compose.yaml` in the app directory and started at boot. The build fails if it is unset or the file doesn't exist. Services with `homepage.*` labels go on the [homepage](../homepage/README.md). |
| `files`    | *(empty)*     | A directory on the build host, as an absolute path, no spaces. Its contents are the app directory's starting state, next to `compose.yaml`, so relative bind mounts in the compose file (e.g. `./config:/config`) find them. Symlinks are followed and copied as what they point to, so it can link to content elsewhere in the repo (e.g. a git submodule); a broken link fails the build. If set but not a directory, the build fails. |
| `envfile`  | `docker.env`  | The name of an environment file (`KEY=value` lines) for passwords and anything else that shouldn't be in the image. It is not built in: it goes on the card's boot partition, in an `environment/` folder, and the [bootenv](../../system/bootenv/README.md) layer installs it at boot as `.env` in the app directory (mode 0600, owned by the user). `docker compose` reads it for `${KEY}` in the compose file. It replaces any `.env` from `files`. Empty for none. |
| `secrets`  | *(empty)*     | Other secret files, space separated, each `NAME=PATH`: the file `NAME` from the boot partition's `environment/` folder is installed at `PATH`, relative to the app directory (mode 0600, owned by the user). For services that read a secret from a file of their own, such as Zigbee2MQTT's network key. |
| `assetdir` | `${DOTD}`     | Where the layer's own files are read from (`docker.d/`). Leave alone. |

The engine layer shares the `docker:` section, so `trust_user1: y` (which adds the image's main user to the `docker` group) goes in the same place.

## How the app directory is kept

The image carries the compose file and `files` in `/usr/local/share/docker-app/`. Every time the stack starts, `docker-app-seed` copies them into the app directory:

- Anything in `files` that is missing is added, owned by the user. Anything already there is kept as it is, including files a container has changed. So `files` is a starting state, and an edited `configuration.yaml` or a container's database survives a new image.
- `compose.yaml` and `compose.d/` belong to the image and are replaced every time.

With `appdir` on the user's home directory, the root filesystem is rewritten by a reflash, so everything starts again from `files`, or from a backup (below). With `appdir` on a disk that survives reflashing, nothing the containers keep is lost; a new image only adds files and replaces the compose file.

## Backups

`./build.py backup <config>` copies a running device's app directory to `environment/backup/<config>/<date>.tar.gz` on the computer (git-ignored). It connects with SSH as the config's `user1` to `<hostname>.local` (`--host USER@HOST` for another), which needs passwordless sudo there. The stack is stopped while it copies, usually under a minute, so the databases in it are consistent, and started again however the copy ends. It finds the app directory at `appdir`, or at `/home/<user>/app` for a device on an older image.

A backup leaves out what the image and the boot partition provide (`compose.yaml`, `compose.d/`, `.env`), logs, caches, Frigate's recordings and Home Assistant's own backups. `--exclude PATH` leaves out more, eg `--exclude frigate`.

Flashing that config (`flash`, `build --flash`, `flash-image`) puts the newest backup in the image's root filesystem, as `/var/lib/docker-app/restore.tar.gz`; `--no-backup` leaves it out. On the first start `docker-app-seed` restores it, then deletes it:

- Only into a new app directory, one the stack has never started in (no `.docker-app-started`). On a disk whose data survived the reflash, the backup would only roll it back, so it is deleted unused.
- Before the starting files, so the backup wins over `files`. Files already there are kept, which keeps the secrets bootenv installed moments before.
- Owners are kept by name, so files of the stack's user stay the user's even if its uid differs on the new image.
- If the backup can't be read, nothing is restored and the stack doesn't start. `journalctl -u docker-app` says so; delete the file to start without it.

## Other layers' services

A layer can add a service to the stack by putting a compose file in `/usr/local/share/docker-app/compose.d/<name>.yaml` from a build hook. The stack runs as one compose project (`app`) made from `compose.yaml` plus every `compose.d/*.yaml`, with relative paths resolving against the app directory. The [frigate](../frigate/README.md) layer works this way.

## Homepage labels

Labels on a compose service add it to the [homepage](../homepage/README.md):

```yaml
services:
  homeassistant:
    labels:
      homepage.name: Home Assistant       # defaults to the service's name
      homepage.description: Home automation
      homepage.port: "8123"
      homepage.order: "10"
```

Any `homepage.*` label puts the service on the page, and any of the homepage's entry keys can be a `homepage.<key>` label. The build turns them into `/etc/homepage.d/docker-<service>.conf`, so they work whether or not the image has the homepage layer.

## What it installs

- The `user` account, in the `docker` group.
- `/usr/local/share/docker-app/`: `compose.yaml`, the contents of `files` and `compose.d/`. If `files` has its own `compose.yaml`, the `compose` variable wins.
- `/etc/bootenv.d/docker.conf`: the rules that send `envfile` and `secrets` from the boot partition into the app directory.
- `/etc/homepage.d/docker-*.conf`: one per service with homepage labels.
- `/usr/local/sbin/docker-app-seed`: restores a backup into a new app directory, then copies the starting files in, as above.
- `/usr/local/bin/docker-app`: runs `docker compose` on the stack, with the right files and project name. For example `sudo -u <user> docker-app ps`, `logs -f zigbee2mqtt` or `restart frigate`.
- `/etc/systemd/system/docker-app.service`: rendered from `docker.d/docker-app.service.tpl` and enabled. It runs the seed as root, then `docker-app up -d --remove-orphans` as the user, after `docker.service`, the network and time sync, and `docker-app down` on stop.

## Layout

```
docker.yaml                        layer: metadata, variables, build hooks
docker.d/
  docker-app.service.tpl           systemd unit template (filled in with envsubst)
  docker-app-seed.tpl              the seeding script, template
  docker-app.tpl                   the docker compose wrapper, template
  homepage-from-compose            turns homepage.* labels into homepage entries (runs at build time)
```

`docker.d` must stay next to `docker.yaml` and keep the same name as the yaml (minus the extension), or the templates are not found.

## Notes

- Images are pulled on first boot, so the device needs network then. Nothing is baked into the image, and that keeps it small.
- Anything the compose file refers to (bind-mounted config, `.env` files, `build:` contexts) has to be inside `files`, or it isn't in the image. Mount it with a relative path (`./config:/config`), which resolves against the app directory. Relative paths also keep the data in the app directory, so named volumes are best avoided: they live in `/var/lib/docker`, which a reflash wipes.
- Don't commit secrets. Put them in the `envfile` and refer to them as `${KEY}` in the compose file, which can pass them on to a container as environment variables, or use `secrets` for a service that wants a file.
- Use `restart: unless-stopped` (or similar) in the compose file so containers come back after a crash. The unit starts the stack once at boot.
- Removing a service from the compose file removes its container on the next start (`--remove-orphans`). Its files stay in the app directory.
- The engine layer here is the Trixie one (`docker-debian-trixie`), matching `trixie-minbase`. For Bookworm, change `X-Env-Layer-Requires` in `docker.yaml` to `docker-debian-bookworm`.
