#!/usr/bin/env bash
# Import <out_dir>/before.json into a fresh container and run closed-loop load probes.
# usage: loadprobe.sh <image> <out_dir> [PLANNER]
set -u
export MSYS_NO_PATHCONV=1
IMAGE=$1; OUT=$2; PLANNER=${3:-candidate}; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v C:/ws/instruments:/instruments:ro -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python"
healthy() { until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.3; done; }
docker network create $NET >/dev/null 2>&1
docker rm -f $SVC >/dev/null 2>&1
docker run -d --name $SVC --network $NET --cpus 2 --memory 3g -e PORT=8080 -e PLANNER=$PLANNER "$IMAGE" >/dev/null
healthy
$RUNNER -c "import httpx;print('import', httpx.post('$BASE/_test/import', content=open('/out/before.json','rb').read(), timeout=30).status_code)"
for args in "past 0" "past 0" "now 0" "past 1"; do
  $RUNNER /work/loadprobe.py $BASE 8 $args
done
docker logs $SVC 2>&1 | grep -E "slow plan|Traceback" | tail -4
docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null
