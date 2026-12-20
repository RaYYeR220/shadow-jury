#!/bin/sh
# Quick contract-only run against the working tree's stage-4, stage-3, stage-2 and stage-1 (debugging aid for WI-25).
set -u
export MSYS_NO_PATHCONV=1
ROOT=C:/ws/seats/designer
docker rm -f designer-svc designer-svc1 designer-svc2 designer-svc3 designer-probe-contract >/dev/null 2>&1
docker network create designer-net >/dev/null 2>&1
for n in 4 3 2 1; do
  tag=designer-exposure$n:wt
  docker build -q -t $tag "$ROOT/stage-$n" >/dev/null || exit 2
done
docker run -d --name designer-svc --network designer-net --cpus 2 --memory 3g -e PORT=8080 designer-exposure4:wt >/dev/null
docker run -d --name designer-svc3 --network designer-net --cpus 1 --memory 1g -e PORT=8080 designer-exposure3:wt >/dev/null
docker run -d --name designer-svc2 --network designer-net --cpus 1 --memory 1g -e PORT=8080 designer-exposure2:wt >/dev/null
docker run -d --name designer-svc1 --network designer-net --cpus 1 --memory 1g -e PORT=8080 designer-exposure1:wt >/dev/null
sleep 5
mkdir -p "$ROOT/evidence/designer/stage-4/tmp"
docker run --rm --name designer-probe-contract --network designer-net -v C:/ws/instruments:/instruments:ro \
  -v "$ROOT/evidence/designer:/probe:ro" -v "$ROOT/evidence/designer/stage-4/tmp:/work" df-harness-runner:latest \
  python /probe/stage-4/contract4.py --base http://designer-svc:8080 --stage1-base http://designer-svc1:8080 \
  --stage2-base http://designer-svc2:8080 --stage3-base http://designer-svc3:8080 --out /work/contract.json "$@"
code=$?
docker rm -f designer-svc designer-svc1 designer-svc2 designer-svc3 >/dev/null 2>&1
docker network rm designer-net >/dev/null 2>&1
docker image rm -f designer-exposure4:wt designer-exposure3:wt designer-exposure2:wt designer-exposure1:wt >/dev/null 2>&1
exit $code
