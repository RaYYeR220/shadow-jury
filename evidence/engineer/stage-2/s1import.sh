#!/usr/bin/env bash
# usage: s1import.sh <stage-1 image> <stage-2 image>
set -u
export MSYS_NO_PATHCONV=1
NET=engineer-net; HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
FIX=$(cd "$HERE/../../../stage-2/tests/fixtures" && pwd -W 2>/dev/null || pwd)
RUNNER="docker run --rm --network $NET -v $HERE:/work:ro -v $FIX:/fixtures:ro df-harness-runner:latest python"
docker network create $NET >/dev/null 2>&1
docker rm -f engineer-s1 engineer-s2 >/dev/null 2>&1
docker run -d --name engineer-s1 --network $NET -e PORT=8080 "$1" >/dev/null
docker run -d --name engineer-s2 --network $NET -e PORT=8080 "$2" >/dev/null
for s in engineer-s1 engineer-s2; do
  until $RUNNER -c "import httpx;httpx.get('http://$s:8080/health').raise_for_status()" >/dev/null 2>&1; do sleep 0.3; done
done
$RUNNER /work/s1import.py http://engineer-s1:8080 http://engineer-s2:8080 /fixtures/stage1-answers.json
status=$?
docker rm -f engineer-s1 engineer-s2 >/dev/null; docker network rm $NET >/dev/null
exit $status
