# Exposure — stage 4

Build and start (state lives in the container at `/var/lib/exposure` and survives `docker restart`
and a kill):

```sh
docker build -t exposure:stage-4 stage-4
docker run -d --name exposure -e PORT=8080 -p 8080:8080 exposure:stage-4
curl -s http://127.0.0.1:8080/health
```

The image needs no network at run time. The dashboard is at `http://127.0.0.1:8080/dashboard`.

Planning policy, chosen at start-up (R-2):

- `-e PLANNER=reference` runs the stage-4 starting policy (the control arm): stage 3's, with
  every open exposure accepted on the plan's day left off the list;
- unset, or `-e PLANNER=candidate`, runs the candidate policy.

Any other value stops the service at start-up. Either way the core keeps every plan within
rules 3 and 4 as stage 4 states them.

Upgrades: `POST /_test/import` accepts exports of the stage-1, stage-2, stage-3 and stage-4
services. A stage-4 service started on a data directory of an earlier stage carries on from it,
as an import of that service's export would: late scans and reads of what was known (`known`)
start at its highest day, and reads of the past (`as_of`) where that service's did.

Unit tests (outside the image): `python -m pytest stage-4/tests -q` with `uvicorn`, `httpx` and
`orjson` installed.
