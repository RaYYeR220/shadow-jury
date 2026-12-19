#!/usr/bin/env bash
# In-network WI-2 checks: full largest quarter with no compaction since day 0, a 50-request
# burst, then SIGKILL + start twice, timing start-to-healthy.  usage: innet.sh <image> <out_dir>
set -u
export MSYS_NO_PATHCONV=1
IMAGE=$1; OUT=$2; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUN="docker run --rm --network $NET -v C:/ws/instruments:/instruments:ro -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python /work/innet.py"
docker rm -f $SVC >/dev/null 2>&1; docker network rm $NET >/dev/null 2>&1
docker network create $NET >/dev/null
docker run -d --name $SVC --network $NET --cpus 2 --memory 3g -e PORT=8080 "$IMAGE" >/dev/null
until docker run --rm --network $NET df-harness-runner:latest python -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.5; done
$RUN play $BASE 7 /out
$RUN burst $BASE 50
$RUN burst $BASE 50
docker exec $SVC ls -l /var/lib/exposure
restart() {
  $RUN save $BASE /out
  rm -f "$OUT/watching"
  docker run -d --name engineer-watch --network $NET -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python /work/innet.py watch $BASE /out >/dev/null
  until [ -f "$OUT/watching" ]; do sleep 0.2; done
  docker kill -s KILL $SVC >/dev/null
  docker start $SVC >/dev/null
  docker wait engineer-watch >/dev/null; docker logs engineer-watch; docker rm engineer-watch >/dev/null
  started=$(docker inspect -f '{{.State.StartedAt}}' $SVC)
  ready=$(docker logs --timestamps $SVC 2>&1 | grep "Application startup complete" | tail -1 | cut -d' ' -f1)
  python -c "import sys,datetime as d;p=lambda s:d.datetime.fromisoformat(s[:26].rstrip('Z'));print(f'process start to ready (daemon clock): {(p(sys.argv[2])-p(sys.argv[1])).total_seconds():.2f}s')" "$started" "$ready"
  $RUN same $BASE /out
}
echo "--- SIGKILL 1: replay the full journal (no compaction since the reset on day 0)"; restart
echo "--- SIGKILL 2: after the start-up compaction"; restart
docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null
