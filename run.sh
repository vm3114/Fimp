#!/bin/bash

docker build -t fimp .
docker stop cfimp && docker rm cfimp
docker run -d -p 8000:8000 --name cfimp fimp