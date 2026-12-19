# Stage-3 container burst check (Engineer). Run from the repo root under git bash:
#   python factory/tools/bg.py run --timeout 900 --lock heavy -- <path-to-git-bash.exe> evidence/engineer/stage-4/container_burst.sh
set -u
B=evidence/engineer/stage-4/burst_check.py
docker build -q -t engineer-toy4 stage-4 >/dev/null || exit 1
docker network create engineer-net >/dev/null
docker run -d --rm --name engineer-toy4 --network engineer-net --cpus 2 --memory 3g -p 127.0.0.1:18104:8080 engineer-toy4 >/dev/null
for i in $(seq 1 50); do curl -sf http://127.0.0.1:18104/health >/dev/null && break; sleep 0.2; done
echo "== host: first burst right after start (no reset)"; python $B 18104 --bursts 1 --seeds current; echo "exit=$?"
echo "== host: 50 bursts x 20 from 0, 7, 1000000"; python $B 18104 --bursts 50 --seeds 0,7,1000000 | tail -4; echo "exit=${PIPESTATUS[0]}"
echo "== host: back-to-back without reset"; python $B 18104 --bursts 10 --seeds current | tail -2; echo "exit=${PIPESTATUS[0]}"
echo "== host: 50-client bursts"; python $B 18104 --bursts 10 --clients 50 --seeds 0,7 | tail -2; echo "exit=${PIPESTATUS[0]}"
echo "== host: amount bursts by 1..20 from 0, 7, 1000000"; python $B 18104 --bursts 20 --amounts --seeds 0,7,1000000 | tail -4; echo "exit=${PIPESTATUS[0]}"
echo "== host: R-9 rejections leave the value alone"; curl -s -o /dev/null -X POST -d '{"value":7}' http://127.0.0.1:18104/_test/reset
for b in '{"by":0}' '{"by":-1}' '{"by":"5"}' '{"by":1.5}' 'junk'; do printf '%s ' "$(curl -s -o /dev/null -w '%{http_code}' -X POST -d "$b" http://127.0.0.1:18104/counter/increment)"; done
echo; curl -s -X POST -d '{"by":5}' http://127.0.0.1:18104/counter/increment; echo
echo "== container on engineer-net: 50 bursts x 20 + 50-client"
docker run --rm --network engineer-net -v "$(cygpath -w $PWD/evidence/engineer/stage-4)":/chk:ro python:3.12-slim sh -c "python /chk/burst_check.py 8080 --host engineer-toy4 --bursts 50 --seeds 0,7,1000000 | tail -2; echo exit=\$?; python /chk/burst_check.py 8080 --host engineer-toy4 --bursts 10 --clients 50 --seeds current | tail -2; python /chk/burst_check.py 8080 --host engineer-toy4 --bursts 20 --amounts --seeds 0,7,1000000 | tail -2"
docker stats --no-stream --format 'mem={{.MemUsage}}' engineer-toy4
docker stop engineer-toy4 >/dev/null; docker network rm engineer-net >/dev/null; docker rmi -f engineer-toy4 >/dev/null
docker ps -a --filter name=engineer- -q | wc -l
