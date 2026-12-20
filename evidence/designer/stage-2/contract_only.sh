#!/bin/sh
# Quick contract-only run against the working tree's stage-2 and stage-1 (debugging aid for WI-17).
set -u
export MSYS_NO_PATHCONV=1
ROOT=C:/ws/seats/designer
docker rm -f designer-svc designer-svc1 designer-probe-contract >/dev/null 2>&1
docker network create designer-net >/dev/null 2>&1
docker build -q -t designer-exposure:wt "$ROOT/stage-2" >/dev/null && docker build -q -t designer-exposure1:wt "$ROOT/stage-1" >/dev/null || exit 2
docker run -d --name designer-svc --network designer-net --cpus 2 --memory 3g -e PORT=8080 designer-exposure:wt >/dev/null
docker run -d --name designer-svc1 --network designer-net --cpus 1 --memory 1g -e PORT=8080 designer-exposure1:wt >/dev/null
sleep 4
docker run --rm --name designer-probe-contract --network designer-net -v C:/ws/instruments:/instruments:ro \
  -v "$ROOT/evidence/designer/stage-2:/probe:ro" -v "$ROOT/evidence/designer/stage-2/tmp:/work" df-harness-runner:latest \
  python /probe/contract.py --base http://designer-svc:8080 --stage1-base http://designer-svc1:8080 --out /work/contract.json "$@"
code=$?
docker rm -f designer-svc designer-svc1 >/dev/null 2>&1
docker network rm designer-net >/dev/null 2>&1
docker image rm -f designer-exposure:wt designer-exposure1:wt >/dev/null 2>&1
exit $code
