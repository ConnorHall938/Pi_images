# mdns layer

Makes the device reachable as `<hostname>.local` (eg `ha-runner.local`) from other machines on the LAN. Needed because the Virgin Media Hub's DNS doesn't know the names of the devices it hands addresses to. Shared: any config can use it.

```yaml
layer:
  mdns: mdns
```

There are no variables. The name is the config's `device: hostname:`.

## What it installs

All from `mdns.d/customize.overlay/`:

- `/etc/systemd/resolved.conf.d/mdns.conf`: `MulticastDNS=yes`, which turns on systemd-resolved's mDNS responder.
- `/etc/systemd/network/01-eth0.network.d/mdns.conf` and `02-wlan0.network.d/mdns.conf`: `MulticastDNS=yes` for those links. systemd-networkd leaves mDNS off on the links it manages unless their `.network` file says otherwise, whatever `resolved.conf` says. These are drop-ins for the `.network` files that rpi-image-gen's device layer (`rpi-device-base`) writes, so they need renaming if those files are ever renamed.

## Notes

- Clients need mDNS too. iPhones, Macs and most Linux desktops (with avahi and nss-mdns, as on Fedora) have it. Recent Android phones resolve `.local` names in most apps. Windows 10 and later do too.
- Only names ending in `.local` are answered. A plain `ha-runner` needs a DNS server that knows the name, which the Hub doesn't provide.
- Links that systemd-networkd doesn't manage, such as Docker's bridges, follow the `resolved.conf` setting. So the name is answered on those too, with the bridge's address. That stays inside the bridge and doesn't reach the LAN.
- Home Assistant, on the host network, runs its own mDNS responder for device discovery on the same port (5353). Both can bind it. When resolved starts while Home Assistant is running, it may log "There appears to be another mDNS responder running" before binding.
- Check it on the device with `resolvectl status wlan0`: the `Protocols:` line should include `+mDNS`.
