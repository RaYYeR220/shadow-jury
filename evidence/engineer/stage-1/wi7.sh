#!/usr/bin/env bash
# WI-7 in-network: build the F1-1 state, time export/import, then SIGKILL + restart.
# usage: wi7.sh <image> <out_dir> [keep]
set -u
export MSYS_NO_PATHCONV=1
IMAGE=$1; OUT=$2; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python"
docker rm -f $SVC >/dev/null 2>&1; docker network rm $NET >/dev/null 2>&1
docker network create $NET >/dev/null
docker run -d --name $SVC --network $NET --cpus 2 --memory 3g -e PORT=8080 "$IMAGE" >/dev/null
until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.5; done
$RUNNER /work/bigstate.py build $BASE /out
$RUNNER /work/bigstate.py time $BASE /out
docker exec $SVC ls -l /var/lib/exposure
for n in 1 2; do
  $RUNNER /work/innet.py save $BASE /out
  docker kill -s KILL $SVC >/dev/null; docker start $SVC >/dev/null
  until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.2; done
  started=$(docker inspect -f '{{.State.StartedAt}}' $SVC)
  ready=$(docker logs --timestamps $SVC 2>&1 | grep "Application startup complete" | tail -1 | cut -d' ' -f1)
  python -c "import sys,datetime as d;p=lambda s:d.datetime.fromisoformat(s[:26].rstrip('Z'));print(f'SIGKILL $n: process start to ready {(p(sys.argv[2])-p(sys.argv[1])).total_seconds():.2f}s')" "$started" "$ready"
  $RUNNER /work/innet.py same $BASE /out
done
docker stats --no-stream --format "memory {{.MemUsage}}" $SVC
[ "${3:-}" = keep ] || { docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null; }
