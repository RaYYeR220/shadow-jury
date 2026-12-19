# Stage 1 jury map (toy: shared counter)

Every specification sentence the sealed suite checks, with its quote and the sealed test names.
Spec: `C:/ws/kickoff/challenges/toy/spec/stage-1.md`. Suite: sealed in `evidence/stage-1/seal.json`
(private dir `{private}/stage-1`, published to `evidence/stage-1/jury/` after PASS).

| Jury id | Quote | Sealed tests |
|---|---|---|
| J1.01 | "The counter starts at **0** when the service starts." / "Your `Dockerfile` is built and the container started, with up to 60 seconds to become healthy." | J1_01_starts_healthy_within_60s_counter_starts_at_0 |
| J1.02 | "The counter starts at **0** when the service starts." (every start, including a restart) | J1_02_counter_starts_at_0_after_graceful_restart, J1_02b_counter_starts_at_0_after_hard_restart |
| J1.03 | "Bind `0.0.0.0` and read the listening port from `PORT`" | J1_03_listens_on_PORT_env_on_all_interfaces |
| J1.04 | "defaulting to `8080`" | J1_04_port_defaults_to_8080_when_PORT_unset |
| J1.05 | "Install dependencies during the Docker build; no internet is available at run time." | J1_05_runs_with_no_network_at_run_time (also the external isolated run) |
| J1.06 | "Limits: 2 CPUs, 3 GiB memory" | J1_06_stays_up_within_2cpu_3gib_through_suite (all lifecycle boxes run at --cpus 2 --memory 3g) |
| J1.10 | "`GET /health` → `200 {"status":"ok"}`" / "JSON responses use `Content-Type: application/json`; adding `charset=utf-8` is fine." | J1_10_health_returns_200_status_ok_json |
| J1.11 | `GET /health` Effect: "None" | J1_11_health_has_no_effect_on_counter |
| J1.12 | "`GET /counter` → `200 {"value":0}` Returns the current value" | J1_12_get_counter_returns_value_json |
| J1.13 | "does not change it" | J1_13_get_counter_does_not_change_value |
| J1.14 | "`POST /counter/increment` → `200 {"value":1}` Adds exactly 1 and returns the new value" | J1_14_increment_adds_exactly_one_and_returns_new_value |
| J1.15 | "Two successive increments from 7 return 8, then 9; the next read returns 9." | J1_15_spec_example_7_then_8_then_9_then_read_9 |
| J1.16 | "Increment accepts an empty request body" | J1_16_increment_accepts_empty_body_without_content_type, J1_18_increment_accepts_empty_body_with_json_content_type |
| J1.17 | "Increment accepts ... `{}`." | J1_17_increment_accepts_empty_object_body |
| J1.19 | "Every request is a new increment." | J1_19_every_request_is_a_new_increment |
| J1.20 | "`POST /_test/reset` with `{"value":7}` → `204`, empty body; Replaces the value with 7" | J1_20_reset_returns_204_empty_body |
| J1.21 | "Reset is synchronous: once it returns, the next read must see the seeded value." | J1_21_reset_is_synchronous_next_read_sees_seed |
| J1.22 | "Reset fixtures are always valid: an object with an integer `value` between 0 and 1,000,000." | J1_22_reset_accepts_bounds_0_and_1000000 (bounds, and increment past 1,000,000) |
| J1.23 | "Reset is called repeatedly, and no earlier state may remain." | J1_23_repeated_reset_leaves_no_earlier_state, J1_24_reset_to_same_value_twice |
| J1.25 | "All clients share the same counter." + "Adds exactly 1" under concurrency | J1_25_concurrent_increments_all_counted_distinct_results, J1_26_concurrent_reads_during_increments_are_monotonic, J1_27_all_clients_share_one_counter |
| J1.28 | "5 seconds per request (10 for reset)" | every request in the suite is bounded (5 s; 10 s for reset); J1_28_request_time_limits_under_load (50 clients) |
| J1.29 | "JSON responses use `Content-Type: application/json`" | J1_29_json_responses_carry_json_content_type (and every value read) |
| J1.30 | "All endpoints are public." / "There are no accounts, passwords, tokens, idempotency keys" | J1_30_endpoints_are_public_no_credentials (no request carries credentials) |

Covered by the gate rather than by a sealed test:
- "Create the service source, a `Dockerfile`, and a short `RUN.md` in one directory." — accept_check hygiene (Dockerfile + RUN.md in `stage-1/`) and the build step.
- "The command in `RUN.md` must build and start the service with no manual steps." — build step + J1_01; the external isolated run builds and starts the folder itself.
- "Any language or framework is fine; memory-only storage is fine." / "Stage 1 needs only an API." — permissions, not constraints.
- "This practice exercise is unscored" — no objective; no objective step in the gate.
