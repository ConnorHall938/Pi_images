# ha_config

The Home Assistant stack, which the Home Assistant configs (`config/home_assistant_host.yaml`, `config/ha_runner_host.yaml`) run through the [docker](../../layer/shared/apps/docker/README.md) layer. On the device it lives in the app directory: `~ha/app/`, or `/data/app/` in `ha_runner_host`, on the [data partition](../../layer/shared/system/datapart/README.md) that survives reflashing.

Frigate is not in this compose file: the [frigate](../../layer/shared/apps/frigate/README.md) layer adds it to the stack and writes its config, so both configs list that layer.

```
compose.yaml                   the stack: Home Assistant, Mosquitto, Zigbee2MQTT (+ Frigate from its layer)
files/                         the app directory's starting state (the `files:` variable)
  config/                      Home Assistant's /config
    configuration.yaml
    .storage/core.config_entries   integrations that exist from first start: MQTT and Frigate
    custom_components/frigate      link to the submodule below
  mosquitto/mosquitto.conf
  zigbee2mqtt/configuration.yaml
frigate-hass-integration/      git submodule, pinned to a release tag
```

## Integrations set up at build time

`files/config/.storage/core.config_entries` is Home Assistant's own store of configured integrations. It has two entries, so they are already there on first boot and nothing is added in the UI:

- **MQTT**: broker `localhost:1883`. Mosquitto only publishes that port on `127.0.0.1`, which Home Assistant reaches because it runs on the host network.
- **Frigate**: `http://localhost:5000`, Frigate's unauthenticated API, published on `127.0.0.1` too.

This is only the starting state. Once Home Assistant is running it owns that file and rewrites it (adding whatever you set up in the UI), and the copy on the device is not put back into this repo. The docker layer copies `files/` in only where nothing is there yet, so with the app directory on the data partition a new image changes none of it; in `~ha/app/` a reflash resets it. If you give Mosquitto a password, don't commit it in this file.

## Frigate integration

Frigate is not built into Home Assistant, so its integration is a custom component. It comes from the `frigate-hass-integration` submodule, pinned to a tag, and `files/config/custom_components/frigate` is a symlink to the `custom_components/frigate` folder inside it. The docker layer copies symlinks as what they point to, so the image gets a real folder.

After cloning: `git submodule update --init`. Without it the link is broken and the build fails.

To move to another release:

```bash
git -C resources/ha_config/frigate-hass-integration fetch --tags
git -C resources/ha_config/frigate-hass-integration checkout v5.x.y
git add resources/ha_config/frigate-hass-integration
```

Each release needs a minimum Home Assistant version (`hacs.json` in the submodule; v5.15.6 needs 2026.3.0). The compose file uses the `stable` Home Assistant image, so pin that to a version once things work. The integration also installs two Python packages the first time it loads, so the device needs internet on first boot.

## Zigbee: keeping the paired devices

Zigbee devices stay paired with a network, not with a dongle: its channel, PAN ID, extended PAN ID and network key. `files/zigbee2mqtt/configuration.yaml` used to have Zigbee2MQTT make new ones (`GENERATE`) whenever it started without a config, which a reflash caused, so every device had to be paired again. Now they are fixed:

- `pan_id`, `ext_pan_id` and `channel` are in the committed config. They are broadcast over the air, so they aren't secret.
- `network_key` is secret: the config reads it from `zigbee2mqtt/secret.yaml` (`'!secret.yaml network_key'`). That file comes from `environment/zigbee2mqtt-secret.yaml` on the boot partition, through the docker layer's `secrets`. Without it Zigbee2MQTT doesn't start.

These values have to match the network the dongle and the devices are already on. Changing any of them means pairing everything again.

The rest of Zigbee2MQTT's data lives in `zigbee2mqtt/` in the app directory: `database.db` (the devices and what they can do), `coordinator_backup.json`, `state.json`, and the device's own `configuration.yaml`, which Zigbee2MQTT rewrites with each device's name and settings under `devices:`. With that on the data partition it survives reflashing too.

## Moving to a new disk or device

`./build.py backup <config>` takes the whole stack: Home Assistant's config, history and logins; Zigbee2MQTT's devices, names and network; Mosquitto's retained messages. Flashing restores it on the new disk's first start (see the docker layer's [backups](../../layer/shared/apps/docker/README.md#backups)), so devices, automations and the Home Assistant app's login carry over. Take the backup just before flashing: whatever changes after it is not in it.
