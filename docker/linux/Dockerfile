# pointing directly at the latest version of linux for reproducibility during the course of the project
# look into alpine
FROM ubuntu:24.04

# check hash on download (use @ symbol)

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y iputils-ping \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /target-data

WORKDIR /target-data

CMD ["sleep", "infinity"]