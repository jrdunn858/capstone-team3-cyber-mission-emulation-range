# capstone-team3-cyber-mission-emulation-range

## Config Instructions

### How to build the docker image

Start Docker Desktop application

[Docker Link](https://docs.docker.com/desktop/)

$ ./build.ps1

### How to start any number of containers

$ ./scale.ps1

Then, enter the number of containers you want running. This will go through the compose file and create the specified number of containers. If you want to increase the number of containers running, enter the above command again into your terminal with the total number of containers you wish to run. This will not touch any currently running containers.

### Stopping running containers

To reduce the number of running containers, enter the command

$ ./scale.ps1

and reduce the number from the original. This will not touch any other running containers, but will stop the most recently created one. If you wish to stop a specific container, use the command:

$ docker rm -f [CONTAINER NAME HERE]

I recommend using this command over doing this operation through the scale.ps1 script, since scale.ps1 automatically removes the most recently created container(s) or the container(s) with the highest numbered label(s).

### How to stop all running containers and the network

$ ./exit.ps1

You cannot stop the network through any other commands listed in this document other than the exit.ps1 script.
