# The linux-ssh target type (1.8.5): the Linux target (docker/linux) with an OpenSSH server.
#
# The range lifecycle builds it when this computer doesn't have it, after the Linux target's image,
# which it passes as BASE_IMAGE (backend/src/ocmer/services/target_types.py); ./build.ps1 builds both.
# Building on the Linux target needs no other base image, and gives these targets the same commands.
ARG BASE_IMAGE=ocmer-linux-target:latest
FROM ${BASE_IMAGE}

ENV DEBIAN_FRONTEND=noninteractive

# openssh-server brings the ssh client with it. The host keys are made here, once, so every target
# of this type has the same ones; each run's targets are thrown away when it ends.
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-server \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && ssh-keygen -A \
    && mkdir -p /run/sshd

# The profile's settings. The range lifecycle copies the profile's folder, with its sshd.conf, into
# /etc/ocmer/config before a target first starts, and this file has sshd read it from there, so
# nothing is written when a target starts. sshd keeps the first value it reads for a setting, and
# sshd_config reads sshd_config.d/*.conf first, in name order, so 00-ocmer.conf comes before the rest.
COPY 00-ocmer.conf /etc/ssh/sshd_config.d/00-ocmer.conf
COPY ocmer-target-start.sh /usr/local/sbin/ocmer-target-start.sh
RUN chmod 0644 /etc/ssh/sshd_config.d/00-ocmer.conf \
    && chmod 0755 /usr/local/sbin/ocmer-target-start.sh

WORKDIR /target-data

# Starts the SSH server, then waits like every OCMER target, so PID 1 is sleep infinity.
CMD ["/usr/local/sbin/ocmer-target-start.sh"]
