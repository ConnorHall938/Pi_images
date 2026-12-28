[Unit]
Description=Start page with links to the device's services
After=network.target

[Service]
Environment=HOMEPAGE_PORT=$HOMEPAGE_PORT
ExecStart=/usr/local/bin/homepage
DynamicUser=yes
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
