#!/usr/bin/env bash
# Stage-2 in-network check: under each PLANNER value, play a largest world_2 quarter (audited),
# time /exposures per ecosystem with 50 in flight, SIGKILL + start, compare the export, and
# count planner failures, dropped upgrades and errors in the service log.
# usage: innet2.sh <image> <out_dir> <seed> [PLANNER values...]
set -u
export MSYS_NO_PATHCONV=1
IMAGE=$1; OUT=$2; SEED=$3; shift 3; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v C:/ws/instruments:/instruments:ro -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python"
healthy() { until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.3; done; }
docker network create $NET >/dev/null 2>&1
for PLANNER in "${@:-}"; do
  docker rm -f $SVC >/dev/null 2>&1
  ENVS="-e PORT=8080"; [ -n "$PLANNER" ] && ENVS="$ENVS -e PLANNER=$PLANNER"
  docker run -d --name $SVC --network $NET --cpus 2 --memory 3g $ENVS "$IMAGE" >/dev/null
  healthy
  echo "=== PLANNER=${PLANNER:-<unset>}"
  $RUNNER /work/innet2.py play $BASE $SEED /out 2>&1 | tail -4
  $RUNNER /work/innet2.py exposures $BASE
  docker kill -s KILL $SVC >/dev/null; docker start $SVC >/dev/null; healthy
  $RUNNER /work/innet2.py same $BASE /out
  $RUNNER /work/innet2.py transfer $BASE /out
  echo "log 'planner failed': $(docker logs $SVC 2>&1 | grep -c 'planner failed'); 'dropped': $(docker logs $SVC 2>&1 | grep -c 'dropped'); 'slow plan': $(docker logs $SVC 2>&1 | grep -c 'slow plan'); 'Traceback|ERROR': $(docker logs $SVC 2>&1 | grep -cE 'Traceback|ERROR')"
  docker logs $SVC 2>&1 | grep -E "slow plan|Traceback" | head -5
done
docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null
