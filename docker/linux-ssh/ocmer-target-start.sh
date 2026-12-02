#!/bin/sh
# Starts a linux-ssh target (1.8.5): the SSH server, with the profile's settings that the range
# lifecycle copied into /etc/ocmer/config before this first start, then waits like every OCMER
# target. sshd puts itself in the background, so after the exec PID 1 is sleep infinity, as the
# Scenario Janitor expects, and sshd is a service its baseline declares and can start again.
/usr/sbin/sshd || echo "ocmer: the SSH server didn't start; /usr/sbin/sshd -t says why" >&2
exec sleep infinity
