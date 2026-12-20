# Exposure — stage 3

Build and start (state lives in the container at `/var/lib/exposure` and survives `docker restart`
and a kill):

```sh
docker build -t exposure:stage-3 stage-3
docker run -d --name exposure -e PORT=8080 -p 8080:8080 exposure:stage-3
curl -s http://127.0.0.1:8080/health
```

The image needs no network at run time. The dashboard is at `http://127.0.0.1:8080/dashboard`.

Planning policy, chosen at start-up (R-2):

- `-e PLANNER=reference` runs the stage-3 starting policy (the control arm);
- unset, or `-e PLANNER=candidate`, runs the candidate policy.

Any other value stops the service at start-up. Either way the core keeps every plan within
rules 3 and 4 as stage 3 states them.

Upgrades: `POST /_test/import` accepts exports of the stage-1, stage-2 and stage-3 services. A
stage-3 service started on a stage-1 or stage-2 data directory carries on from it, as an import
of that service's export would (reads of the past start at its highest day).

Unit tests (outside the image): `python -m pytest stage-3/tests -q` with `uvicorn`, `httpx` and
`orjson` installed.
