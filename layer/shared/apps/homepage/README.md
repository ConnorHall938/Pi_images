# homepage layer

A start page on port 80: open `http://<device>/` (eg `http://ha-runner.local/`) for a card per service on the device, each a link with a dot that shows whether it is up. Shared: any config can use it.

```yaml
layer:
  home: homepage
```

Services register themselves, so nothing else needs configuring:

- The [docker](../docker/README.md) layer adds each compose service with `homepage.*` labels.
- The [frigate](../frigate/README.md) and [git-runner](../git-runner/README.md) layers add their own.

Their entries are built into the image whether or not it has this layer, so adding the layer to a config is enough.

## Variables

| Variable   | Default   | Meaning |
|------------|-----------|---------|
| `port`     | `80`      | Port the page is served on, on every address. |
| `assetdir` | `${DOTD}` | Where the layer's own files are read from (`homepage.d/`). Leave alone. |

## Registering a service

An entry is a file `/etc/homepage.d/<id>.conf` of `key=value` lines. A layer writes one from a build hook:

```sh
install -d -m 0755 "$1/etc/homepage.d"
printf '%s\n' "name=My service" "description=What it does" "port=8000" "order=60" > "$1/etc/homepage.d/myservice.conf"
```

| Key           | Meaning |
|---------------|---------|
| `name`        | Required; an entry without one is skipped. |
| `description` | A line under the name. |
| `note`        | A second, quieter line. |
| `port`        | The link goes to this port on the address the page was opened with, so it works by IP address, `.local` name or anything else. |
| `scheme`, `path` | For that link (defaults `http` and `/`). |
| `url`         | An absolute link instead, eg to a website. |
| `check`       | How to tell it is up: `tcp:<port>` (something listening on that port on this device), `unit:<name>` (a systemd unit is active) or `none`. Defaults to `tcp:<port>` when there is a `port`. |
| `order`       | Cards are sorted by this, then by name. Default 50. |

Entries are read on every request, so a new or changed one shows up without a restart. The statuses are at `/status.json` too, and are rechecked at most every 5 seconds.

## What it installs

- `python3` (the server uses only its standard library).
- `/usr/local/bin/homepage`: the server, from `homepage.d/homepage`.
- `/etc/systemd/system/homepage.service`: rendered from `homepage.d/homepage.service.tpl` and enabled. It runs as a throwaway unprivileged user (`DynamicUser=yes`) with only the right to bind a low port, and a read-only view of the system.
- `/etc/homepage.d/`: the entries.

## Notes

- It is plain HTTP with no login. It shows only links and up/down, so this is fine on a home network, but don't forward the port to the internet.
- Something else that wants port 80 (a reverse proxy, say) needs this moved with `port`.
- `journalctl -u homepage` on the device shows its log. To try it on another computer, `HOMEPAGE_DIR=<dir of .conf files> HOMEPAGE_PORT=8099 python3 homepage.d/homepage`.
