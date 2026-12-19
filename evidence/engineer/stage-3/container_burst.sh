# Stage-3 container burst check (Engineer). Run from the repo root under git bash:
#   python factory/tools/bg.py run --timeout 900 --lock heavy -- <path-to-git-bash.exe> evidence/engineer/stage-3/container_burst.sh
set -u
B=evidence/engineer/stage-3/burst_check.py
docker build -q -t engineer-toy3 stage-3 >/dev/null || exit 1
docker network create engineer-net >/dev/null
docker run -d --rm --name engineer-toy3 --network engineer-net --cpus 2 --memory 3g -p 127.0.0.1:18103:8080 engineer-toy3 >/dev/null
for i in $(seq 1 50); do curl -sf http://127.0.0.1:18103/health >/dev/null && break; sleep 0.2; done
echo "== host: first burst right after start (no reset)"; python $B 18103 --bursts 1 --seeds current; echo "exit=$?"
echo "== host: 50 bursts x 20 from 0, 7, 1000000"; python $B 18103 --bursts 50 --seeds 0,7,1000000 | tail -4; echo "exit=${PIPESTATUS[0]}"
echo "== host: back-to-back without reset"; python $B 18103 --bursts 10 --seeds current | tail -2; echo "exit=${PIPESTATUS[0]}"
echo "== host: 50-client bursts"; python $B 18103 --bursts 10 --clients 50 --seeds 0,7 | tail -2; echo "exit=${PIPESTATUS[0]}"
echo "== container on engineer-net: 50 bursts x 20 + 50-client"
docker run --rm --network engineer-net -v "$(cygpath -w $PWD/evidence/engineer/stage-3)":/chk:ro python:3.12-slim sh -c "python /chk/burst_check.py 8080 --host engineer-toy3 --bursts 50 --seeds 0,7,1000000 | tail -2; echo exit=\$?; python /chk/burst_check.py 8080 --host engineer-toy3 --bursts 10 --clients 50 --seeds current | tail -2"
docker stats --no-stream --format 'mem={{.MemUsage}}' engineer-toy3
docker stop engineer-toy3 >/dev/null; docker network rm engineer-net >/dev/null; docker rmi -f engineer-toy3 >/dev/null
docker ps -a --filter name=engineer- -q | wc -l
