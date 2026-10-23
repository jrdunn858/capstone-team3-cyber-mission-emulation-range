#!/bin/sh
# Starts the backend as the non-root user "ocmer" (task 5.4.4).
#
# When the host's Docker socket is mounted (Docker outside of Docker; see the README), ocmer is
# first given the socket's group, so the range lifecycle (1.2) can use Docker without the
# backend running as root and without any per-computer setting. This script runs as root only
# until the final exec replaces it with the server, running as ocmer.
#
# It also runs any other command the same way, which is how to act as the backend inside a
# running container (plain `docker exec` runs as root and would hide permission problems):
#   docker exec ocmer-backend docker-entrypoint.sh docker ps
#
# The command to run arrives as the script's arguments ("$@"): the Dockerfile's CMD (uvicorn)
# by default, or whatever follows the image name in `docker run`.

# -e: stop at the first command that fails, instead of carrying on in an unknown state.
# -u: treat a misspelled or unset variable as an error rather than as an empty string.
set -eu

# Where to look for the Docker socket. DOCKER_SOCKET overrides it (used to test this script
# with fake sockets); otherwise it's the standard path that `-v /var/run/docker.sock:...` mounts.
SOCKET="${DOCKER_SOCKET:-/var/run/docker.sock}"

# The docker CLI keeps its settings in ~/.docker, and setpriv (below) doesn't change HOME, so
# point it at ocmer's home directory rather than root's.
export HOME=/home/ocmer

# Print a message to stderr, so it shows in `docker logs` without mixing into the output of
# the command being run.
log() {
  echo "docker-entrypoint: $*" >&2
}

# Started with --user already (not root): this script can't change users or groups, so it just
# runs the command as it is. `id -u` prints the current user's number; root is 0.
if [ "$(id -u)" != 0 ]; then
  exec "$@"
fi

# Work out which extra group, if any, ocmer needs to use the socket. Empty means none.
socket_group=""

# -S: true only if the path exists and is a socket (a mounted Docker socket is one).
if [ -S "$SOCKET" ]; then
  # The socket's group number (e.g. 0 on Docker Desktop, often 999 on Linux).
  gid=$(stat -c '%g' "$SOCKET")
  # Its permissions as octal digits, e.g. 660: owner, group, everyone else.
  mode=$(stat -c '%a' "$SOCKET")

  # Pull out the group's digit and everyone else's digit. The leading 0 makes the shell read
  # "$mode" as an octal number; each octal digit is 3 bits, so ">> 3" drops the last digit
  # and "& 7" keeps only one digit's 3 bits. In each digit, 4 is read, 2 is write, 1 is
  # execute; Docker needs write.
  group_bits=$(( (0$mode >> 3) & 7 ))
  other_bits=$(( 0$mode & 7 ))

  if [ $(( other_bits & 2 )) -ne 0 ]; then
    # Everyone may write to the socket, so ocmer needs no extra group.
    log "Docker socket $SOCKET is usable by everyone (permissions $mode)."
  elif [ $(( group_bits & 2 )) -ne 0 ]; then
    # The socket's group may write to it: give ocmer that group.
    socket_group="$gid"
    log "Docker socket $SOCKET belongs to group $gid (permissions $mode); giving that group to ocmer."
  else
    # Only root may write to it. Rather than quietly running the backend as root, stop and
    # say what to do instead. The non-zero exit stops the container.
    log "Docker socket $SOCKET can't be used by a non-root user (group $gid, permissions $mode)."
    log "Use the Docker socket proxy instead (see the README) rather than running the backend as root."
    exit 1
  fi
else
  # No socket mounted: the backend runs as an API-only server, as before this change.
  log "No Docker socket mounted at $SOCKET; starting without Docker access."
fi

# Become ocmer and run the command. setpriv's options:
#   --reuid / --regid    switch the user and its main group to ocmer
#   --groups=N           set the extra groups to just the socket's group
#   --clear-groups       or to none at all, when no socket group is needed
#   --no-new-privs       the command, and anything it starts, can never gain root again
#   --                   end of setpriv's options; everything after is the command
# exec replaces this script with the command, so the server becomes the container's main
# process (PID 1) and receives `docker stop`'s shutdown signal directly.
if [ -n "$socket_group" ]; then
  exec setpriv --reuid=ocmer --regid=ocmer --groups="$socket_group" --no-new-privs -- "$@"
else
  exec setpriv --reuid=ocmer --regid=ocmer --clear-groups --no-new-privs -- "$@"
fi
