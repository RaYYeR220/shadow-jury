# Stage 2 jury map (toy: one page, one button)

Spec: `C:/ws/kickoff/challenges/toy/spec/stage-2.md`. Suite sealed in `evidence/stage-2/seal.json`
(private dir `{private}/stage-2`, published to `evidence/stage-2/jury/` after PASS). The browser is headless
Chromium (Playwright). Every element is located only by `[data-testid="counter-value"]` and
`[data-testid="increment-button"]`. Every request to an origin other than the container is blocked and recorded.

| Jury id | Quote | Sealed tests |
|---|---|---|
| J2.00 | "the command in `RUN.md` builds and starts the service" + stage 1 "up to 60 seconds to become healthy" | J2_00_starts_healthy_within_60s |
| J2.01 | "Add a page at `/`" | J2_01_page_served_at_root_as_html |
| J2.02 | "`counter-value` — Visible text containing only the current integer, e.g. `7`" | J2_02_page_load_shows_current_value, J2_04_value_text_contains_only_the_integer (0, 1000000, 42; no separators), J2_05_testids_unique_visible_and_exact |
| J2.03 | "On page load, read the value from `GET /counter`." | J2_03_page_load_reads_value_from_GET_counter (the page issues GET /counter and shows its value), J2_20_page_shows_0_on_fresh_start |
| J2.04 | "`increment-button` — A button that adds 1" | J2_06_increment_element_is_a_button (button element, role=button, or input button/submit), J2_05 |
| J2.05 | "Clicking the button calls `POST /counter/increment` once and displays the returned value." | J2_07_click_posts_increment_once_and_shows_returned_value, J2_08_click_displays_the_returned_value_not_a_local_count, J2_09_each_click_is_one_increment, J2_10_quick_successive_clicks_all_count |
| J2.06 | "Reloading the page shows the server's current value, including increments made by another client." | J2_11_reload_shows_increments_from_another_client (API client and a second browser) |
| J2.07 | "Serve all assets from the container; no CDN is available at run time." | J2_12_page_uses_no_external_assets (no foreign request; no same-origin asset fails; page works with them blocked) |
| J2.08 | "Elements are located by the exact `data-testid` values above and by nothing else." | all UI tests (testid-only locators), J2_05 (exactly one of each) |
| J2.09 | "Keep the stage 1 API working." / "Stage 1 must still pass." | J2_13_api_contract_unchanged_alongside_page; gate regression step: the full stage-1 sealed suite (28 tests) against the stage-2 image |
| J2.10 | stage 1 "The counter starts at 0 when the service starts." (through the page) | J2_20_page_shows_0_on_fresh_start, J2_22_page_shows_0_after_restart |
| J2.11 | stage 1 "read the listening port from `PORT`" (page included) | J2_23_page_works_when_PORT_is_set |
| J2.12 | stage 1 "Limits: 2 CPUs, 3 GiB memory, 5 seconds per request" | J2_21_stays_up_within_2cpu_3gib, J2_14_page_and_api_respond_within_limit; every UI wait is bounded at 5 s |

Not a test: "Any layout is fine." (a permission). The deliverable sentence is covered by gate hygiene (a Dockerfile and RUN.md
in `stage-2/`) and the build step.

Jury check before sealing: the private reference page passes 19 of 19. A page that keeps a local count and formats it with
thousands separators fails J2_03, J2_04 and J2_08. A page that loads a CDN script and POSTs twice per click fails J2_07–J2_12.
