#!/bin/sh
# Installed by the docker layer: docker compose for the stack in $DOCKER_APPDIR, with
# compose.yaml and the services other layers add in compose.d/. docker-app.service uses
# it; by hand, eg: sudo -u $DOCKER_USER docker-app ps (or logs -f, restart <service>).
set -eu
cd "$DOCKER_APPDIR"
files=compose.yaml
for f in compose.d/*.yaml; do
    [ -e "$f" ] && files="$files:$f"
done
# A fixed project name keeps container names (app-<service>-1) whatever the directory
COMPOSE_PROJECT_NAME=app COMPOSE_FILE=$files exec docker compose "$@"
