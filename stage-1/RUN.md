# Exposure — stage 1

Build and start (state lives in the container at `/var/lib/exposure` and survives `docker restart`):

```sh
docker build -t exposure:stage-1 stage-1
docker run -d --name exposure -e PORT=8080 -p 8080:8080 exposure:stage-1
curl -s http://127.0.0.1:8080/health
```

Planning policy, chosen at start-up (R-2):

- `-e PLANNER=reference` runs the §14 starting policy (the control arm);
- unset, or `-e PLANNER=candidate`, runs the candidate policy.

Any other value stops the service at start-up. Either way the core keeps every plan within
rules 3 and 4 of §1.

Unit tests (outside the image): `python -m pytest stage-1/tests -q` with `uvicorn` and `httpx` installed.
