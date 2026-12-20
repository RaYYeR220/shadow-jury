#!/usr/bin/env bash
# WI-10 log check: under each PLANNER value, play the largest quarter, then plan at full volume
# before and after SIGKILL, and count planner failures/guard fallbacks in the service log.
# usage: wi10log.sh <image> <out_dir>
set -u
export MSYS_NO_PATHCONV=1
IMAGE=$1; OUT=$2; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v C:/ws/instruments:/instruments:ro -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python"
healthy() { until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.3; done; }
docker network create $NET >/dev/null 2>&1
for PLANNER in "" reference; do
  docker rm -f $SVC >/dev/null 2>&1
  ENVS="-e PORT=8080"; [ -n "$PLANNER" ] && ENVS="$ENVS -e PLANNER=$PLANNER"
  docker run -d --name $SVC --network $NET --cpus 2 --memory 3g $ENVS "$IMAGE" >/dev/null
  healthy
  echo "=== PLANNER=${PLANNER:-<unset>}"
  $RUNNER /work/innet.py play $BASE 7 /out | tail -3
  $RUNNER /work/bigstate.py build $BASE /out | tail -2
  $RUNNER /work/bigstate.py plans $BASE 6 | tail -3
  docker kill -s KILL $SVC >/dev/null; docker start $SVC >/dev/null; healthy
  $RUNNER /work/bigstate.py plans $BASE 6 | tail -3
  docker exec $SVC env | grep '^PLANNER' || echo "PLANNER unset in container"
  echo "log lines 'planner failed': $(docker logs $SVC 2>&1 | grep -c 'planner failed')"
  echo "log lines 'dropped': $(docker logs $SVC 2>&1 | grep -c 'dropped')"
  echo "log lines 'Traceback|ERROR': $(docker logs $SVC 2>&1 | grep -cE 'Traceback|ERROR')"
done
docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null
