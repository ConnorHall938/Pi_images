#!/bin/sh
# Installed by the docker layer. Run as root by docker-app.service before the stack starts.
# Restores a backup into a new app directory, if flashing put one in the image. Then
# copies the image's starting files into the app directory without replacing anything
# already there, so on a disk that survives reflashing the containers keep their data.
# compose.yaml and compose.d/ belong to the image and are always replaced.
set -eu

SEED=${DOCKER_APP_SEED:-/usr/local/share/docker-app}  # overridable so it can be tested
APPDIR=$DOCKER_APPDIR
OWNER=$DOCKER_USER
# A backup of a device's app directory, put in the image by ./build.py flash
RESTORE=${DOCKER_APP_RESTORE:-/var/lib/docker-app/restore.tar.gz}
# Made after the first start: from then on the app directory is in use
STARTED=$APPDIR/.docker-app-started

install -d -o "$OWNER" -g "$OWNER" -m 0755 "$APPDIR"
chown "$OWNER:$OWNER" "$APPDIR"  # bootenv may have made it, as root, to put a secret in

# The backup goes only into a new app directory, before the starting files so that it
# wins over them. Files already there are kept: the secrets bootenv has just installed.
if [ -f "$RESTORE" ]; then
    if [ -e "$STARTED" ]; then
        echo "docker-app-seed: $APPDIR is already in use, so the backup is not restored; deleting it"
    elif ! tar -tzf "$RESTORE" >/dev/null; then
        echo "docker-app-seed: $RESTORE is unreadable; delete it to start without it" >&2
        exit 1
    else
        echo "docker-app-seed: restoring the backup into $APPDIR"
        tar -xzf "$RESTORE" -C "$APPDIR" --skip-old-files
    fi
    rm -f "$RESTORE"
fi

# merge NAME: adds what is missing below the existing $APPDIR/NAME and keeps the rest
merge() {
    (cd "$SEED" && find "$1" -mindepth 1) | while IFS= read -r rel; do
        src=$SEED/$rel dest=$APPDIR/$rel
        if [ -d "$src" ]; then
            if [ ! -e "$dest" ]; then
                install -d -o "$OWNER" -g "$OWNER" -m "$(stat -c %a "$src")" "$dest"
            elif [ -d "$dest" ] && [ "$(stat -c %u "$dest")" = 0 ]; then
                chown "$OWNER:$OWNER" "$dest"  # made by bootenv for a secret; not -R
            fi
        elif [ ! -e "$dest" ] && [ ! -L "$dest" ]; then
            cp -a "$src" "$dest"
            chown "$OWNER:$OWNER" "$dest"
            echo "docker-app-seed: added $rel"
        fi
    done
}

for src in "$SEED"/* "$SEED"/.[!.]*; do
    [ -e "$src" ] || continue
    name=${src##*/}
    case "$name" in compose.yaml|compose.d) continue ;; esac
    if [ -e "$APPDIR/$name" ]; then
        [ -d "$src" ] && [ -d "$APPDIR/$name" ] && merge "$name"
        [ -d "$APPDIR/$name" ] && [ "$(stat -c %u "$APPDIR/$name")" = 0 ] && chown "$OWNER:$OWNER" "$APPDIR/$name"
    else
        cp -a "$src" "$APPDIR/"
        chown -R "$OWNER:$OWNER" "$APPDIR/$name"
        echo "docker-app-seed: added $name"
    fi
done

install -m 0644 -o "$OWNER" -g "$OWNER" "$SEED/compose.yaml" "$APPDIR/compose.yaml"
rm -rf "$APPDIR/compose.d"
cp -a "$SEED/compose.d" "$APPDIR/compose.d"
chown -R "$OWNER:$OWNER" "$APPDIR/compose.d"

[ -e "$STARTED" ] || install -m 0644 -o "$OWNER" -g "$OWNER" /dev/null "$STARTED"
