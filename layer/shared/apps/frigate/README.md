# frigate layer

[Frigate](https://frigate.video/) NVR for Reolink cameras, as a service in the [docker](../docker/README.md) layer's stack. It records each camera's main stream, detects people and other objects on the sub stream (on the CPU), and shows up on the [homepage](../homepage/README.md). Shared: any config with the docker layer can use it.

```yaml
layer:
  containers: docker
  nvr: frigate

frigate:
  cameras: front=192.168.0.50 drive=192.168.0.51:rtsp

bootenv:
  files: frigate.env      # the cameras' login, from environment/
```

The login goes in `environment/frigate.env` (git-ignored; see `frigate.env.example`):

```
FRIGATE_REOLINK_USER=admin
FRIGATE_REOLINK_PASSWORD=...
```

The UI is `https://<device>:8971/`. Its certificate is self-signed, so the browser warns the first time. On first start Frigate makes an `admin` user and prints its password in the log: `sudo -u <user> docker-app logs frigate | grep -i password`.

## Variables

| Variable   | Default | Meaning |
|------------|---------|---------|
| `cameras`  | *(empty)* | The cameras, space separated, each `NAME=ADDRESS` or `NAME=ADDRESS:rtsp`. `NAME` is Frigate's name for it (lower case letters, digits and `_`); `ADDRESS` is its IP address or host name. Give the cameras fixed addresses (a DHCP reservation on the router). Empty gives a disabled placeholder, since Frigate needs at least one camera to start. |
| `envfile`  | `frigate.env` | The env file on the boot partition with the login. The [bootenv](../../system/bootenv/README.md) layer installs it in the app directory (mode 0600), and the container reads it. |
| `image`    | `ghcr.io/blakeblackshear/frigate:stable` | The container image. Pin a version (eg `:0.16.2`) once things work, so a reflash doesn't bring an upgrade with it. |
| `assetdir` | `${DOTD}` | Where the layer's own files are read from (`frigate.d/`). Leave alone. |

## Which stream

Following Frigate's Reolink notes, each camera's streams are relayed through Frigate's go2rtc, which keeps one connection per stream to the camera however many things are watching:

- Plain `NAME=ADDRESS` uses http-flv, which suits 5MP and lower cameras and the latest higher-resolution ones. Turn on HTTP in the camera's network settings (Advanced > Server settings).
- `NAME=ADDRESS:rtsp` uses RTSP, for older 6MP+ models where http-flv doesn't work. Turn on RTSP in the camera's settings.

## The config is a starting state

The build writes `frigate/config.yml` into the app directory's starting files, and it is copied to the device only if there isn't one there yet. After that, Frigate's UI and the copy on the device are the config: zones, masks, extra cameras and so on are kept when the image is replaced (on a data disk that survives reflashing; see the [datapart](../../system/datapart/README.md) layer). To start again from the build's version, delete `frigate/config.yml` on the device and restart the stack.

## What it installs

- `/usr/local/share/docker-app/compose.d/frigate.yaml`: the service, from `frigate.d/compose.yaml.tpl`. Ports: 8971 (UI, HTTPS, login), 5000 on localhost only (the API, for Home Assistant's Frigate integration at `http://127.0.0.1:5000`), 8554 (RTSP restream), 8555 (WebRTC).
- `/usr/local/share/docker-app/frigate/config.yml`: the starting config, from `frigate.d/frigate-config`. Detection on the CPU at 5 fps; recordings kept for 7 days where there was motion; snapshots on; events to the stack's Mosquitto.
- `/usr/local/share/docker-app/frigate_media/`: recordings, clips and snapshots, in the app directory.
- `/etc/bootenv.d/frigate.conf`: the rule for `envfile`.
- `/etc/homepage.d/frigate.conf`: the homepage card.

## Notes

- CPU detection works for a camera or two at 5 fps. For more, add a Coral or Hailo accelerator and change `detectors:` in the config.
- Recordings fill the disk. Keep the app directory on the NVMe drive, not an SD card, and change `record: retain:` in the UI to suit.
- If a password has `&`, `#`, `%`, `+` or spaces in it, percent-encode them in `frigate.env` (eg `&` as `%26`): with http-flv it is part of a URL.
- If Frigate doesn't start, `sudo -u <user> docker-app logs frigate` says why. A `{FRIGATE_...}` in the config with no value in `frigate.env` stops it.
- This layer took Frigate out of `resources/ha_config/compose.yaml`, so the Home Assistant configs list it as a layer.
