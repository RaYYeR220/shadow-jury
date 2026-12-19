#!/usr/bin/env bash
# WI-10 in-network: POST /plans time at the F1-1 volume for each image given.
# usage: wi10.sh <out_dir> <image>...
set -u
export MSYS_NO_PATHCONV=1
OUT=$1; shift; NET=engineer-net; SVC=engineer-exposure; BASE=http://$SVC:8080
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v $HERE:/work:ro -v $OUT:/out df-harness-runner:latest python"
docker network create $NET >/dev/null 2>&1
for IMAGE in "$@"; do
  docker rm -f $SVC >/dev/null 2>&1
  docker run -d --name $SVC --network $NET --cpus 2 --memory 3g -e PORT=8080 "$IMAGE" >/dev/null
  until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.5; done
  echo "--- $IMAGE"
  $RUNNER /work/bigstate.py build $BASE /out
  $RUNNER /work/bigstate.py plans $BASE 12
  docker kill -s KILL $SVC >/dev/null; docker start $SVC >/dev/null
  until $RUNNER -c "import httpx;httpx.get('$BASE/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.2; done
  echo "after SIGKILL + start:"
  $RUNNER /work/bigstate.py plans $BASE 12
  docker logs $SVC 2>&1 | grep "slow plan" | tail -30
done
docker rm -f $SVC >/dev/null; docker network rm $NET >/dev/null
