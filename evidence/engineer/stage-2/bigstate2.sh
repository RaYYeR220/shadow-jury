#!/usr/bin/env bash
# Stage 2 full volume, in-network: for each PLANNER value, build the bigstate2 state, time
# export/reset/import, POST /plans alone and with 50 reads in flight, then SIGKILL + start and
# time plans again; count planner failures, drops and errors in the log.
# usage: bigstate2.sh <image> <out_dir> [PLANNER values...]   ("" = unset)
set -u
export MSYS_NO_PATHCONV=1
IMAGE=$1; OUT=$2; shift 2; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python"
healthy() { until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.2; done; }
docker network create $NET >/dev/null 2>&1
for PLANNER in "$@"; do
  docker rm -f $SVC >/dev/null 2>&1
  ENVS="-e PORT=8080"; [ -n "$PLANNER" ] && ENVS="$ENVS -e PLANNER=$PLANNER"
  docker run -d --name $SVC --network $NET --cpus 2 --memory 3g $ENVS "$IMAGE" >/dev/null
  healthy
  echo "=== PLANNER=${PLANNER:-<unset>}"
  $RUNNER /work/bigstate2.py build $BASE /out
  $RUNNER /work/bigstate2.py time $BASE /out
  $RUNNER /work/bigstate2.py plans $BASE 12
  docker kill -s KILL $SVC >/dev/null; docker start $SVC >/dev/null; healthy
  echo "after SIGKILL + start:"
  $RUNNER /work/bigstate2.py plans $BASE 12
  echo "log 'planner failed': $(docker logs $SVC 2>&1 | grep -c 'planner failed'); 'dropped': $(docker logs $SVC 2>&1 | grep -c 'dropped'); 'Traceback|ERROR': $(docker logs $SVC 2>&1 | grep -cE 'Traceback|ERROR')"
  docker logs $SVC 2>&1 | grep "slow plan" | tail -8
done
docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null
