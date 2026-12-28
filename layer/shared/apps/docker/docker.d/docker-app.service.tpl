[Unit]
Description=Docker Compose stack
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target
After=systemd-time-wait-sync.service
Requires=systemd-time-wait-sync.service

[Service]
Type=oneshot
RemainAfterExit=yes
User=$DOCKER_USER
# + runs it as root: the app directory may be new, on a disk that has just been mounted
ExecStartPre=+/usr/local/sbin/docker-app-seed
ExecStart=/usr/local/bin/docker-app up -d --remove-orphans
ExecStop=/usr/local/bin/docker-app down
TimeoutStartSec=0

[Install]
WantedBy=multi-user.target
