#!/usr/bin/env bash
# The candidate planner on the heaviest state: import <out_dir>/before.json (bigstate2 built
# under PLANNER=reference: 28.8k open) into a PLANNER=candidate service, time POST /plans
# (slots 12, 36, 1000) alone and with 50 reads in flight, SIGKILL + start, again; log counts.
# usage: heavy_candidate.sh <image> <out_dir>
set -u
export MSYS_NO_PATHCONV=1
IMAGE=$1; OUT=$2; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python"
healthy() { until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.2; done; }
docker network create $NET >/dev/null 2>&1
docker rm -f $SVC >/dev/null 2>&1
docker run -d --name $SVC --network $NET --cpus 2 --memory 3g -e PORT=8080 -e PLANNER=candidate "$IMAGE" >/dev/null
healthy
$RUNNER -c "import httpx,time;d=open('/out/before.json','rb').read();t=time.monotonic();r=httpx.post('$BASE/_test/import',content=d,timeout=30);print('import',r.status_code,round(time.monotonic()-t,3),'s');print(httpx.get('$BASE/summary',headers={'Authorization':'Bearer ops-token'}).json())"
$RUNNER /work/bigstate2.py plans $BASE 12
docker kill -s KILL $SVC >/dev/null; docker start $SVC >/dev/null; healthy
echo "after SIGKILL + start:"
$RUNNER /work/bigstate2.py plans $BASE 12
docker exec $SVC env | grep '^PLANNER'
echo "log 'planner failed': $(docker logs $SVC 2>&1 | grep -c 'planner failed'); 'dropped': $(docker logs $SVC 2>&1 | grep -c 'dropped'); 'Traceback|ERROR': $(docker logs $SVC 2>&1 | grep -cE 'Traceback|ERROR')"
docker logs $SVC 2>&1 | grep "slow plan" | sort -t: -k2 | tail -6
docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null
