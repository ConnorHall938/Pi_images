# Added to the docker layer's stack by the frigate layer (compose.d/frigate.yaml in the
# app directory). Relative paths are relative to the app directory, as in compose.yaml.
services:
  frigate:
    image: $FRIGATE_IMAGE
    restart: unless-stopped
    shm_size: 512mb
    ports:
      - "8971:8971"               # web UI, HTTPS with a self-signed certificate; log in
      - "127.0.0.1:5000:5000"     # unauthenticated API, for Home Assistant's Frigate integration
      - "8554:8554"               # RTSP restream of the cameras
      - "8555:8555/tcp"           # WebRTC live view
      - "8555:8555/udp"
    volumes:
      - ./frigate:/config                 # config.yml and Frigate's database
      - ./frigate_media:/media/frigate    # recordings, clips and snapshots
      - /etc/localtime:/etc/localtime:ro
      - type: tmpfs
        target: /tmp/cache
        tmpfs:
          size: 1000000000
    env_file:
      - path: ./$FRIGATE_ENVFILE          # camera login, from the boot partition
        required: false
    environment:
      TZ: ${TZ:-Europe/London}
