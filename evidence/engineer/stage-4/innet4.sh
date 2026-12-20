#!/usr/bin/env bash
# Stage-4 in-network check: for each profile, play a largest world_4 quarter (audited, reads of
# the past included), time as_of reads and plans with reads in flight (a burst of 50, and 50
# looping readers), SIGKILL + start,
# compare the export, time export and import, and count planner failures, dropped upgrades,
# given-up searches and errors in the service log.
# usage: innet4.sh <image> <out_dir> <seed> <PLANNER> [profiles...]
set -u
export MSYS_NO_PATHCONV=1
IMAGE=$1; OUT=$2; SEED=$3; PLANNER=$4; shift 4; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v C:/ws/instruments:/instruments:ro -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python"
healthy() { until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.3; done; }
docker network create $NET >/dev/null 2>&1
for PROFILE in "${@:-standard}"; do
  docker rm -f $SVC >/dev/null 2>&1
  docker run -d --name $SVC --network $NET --cpus 2 --memory 3g -e PORT=8080 -e PLANNER=$PLANNER "$IMAGE" >/dev/null
  healthy
  echo "=== PLANNER=$PLANNER profile=$PROFILE"
  $RUNNER /work/innet4.py play $BASE $SEED $PROFILE /out 2>&1 | tail -8
  $RUNNER /work/innet4.py reads $BASE
  $RUNNER /work/innet4.py plans $BASE 40 /out
  $RUNNER /work/innet4.py burst $BASE 40 /out
  $RUNNER /work/innet4.py burst $BASE 400 /out
  $RUNNER /work/innet4.py burst $BASE 1000 /out
  docker kill -s KILL $SVC >/dev/null; docker start $SVC >/dev/null; healthy
  $RUNNER /work/innet4.py same $BASE /out
  $RUNNER /work/innet4.py burst $BASE 40 /out
  $RUNNER /work/innet4.py plans $BASE 40 /out
  $RUNNER /work/innet4.py transfer $BASE /out
  L=$(docker logs $SVC 2>&1)
  echo "log 'planner failed': $(grep -c 'planner failed' <<<"$L"); 'dropped': $(grep -c 'dropped' <<<"$L"); 'gave up': $(grep -c 'gave up' <<<"$L"); 'slow plan': $(grep -c 'slow plan' <<<"$L"); 'Traceback|ERROR': $(grep -cE 'Traceback|ERROR' <<<"$L")"
  grep -E "gave up|Traceback" <<<"$L" | head -8
  grep -E "slow plan" <<<"$L" | tail -6
done
docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null
