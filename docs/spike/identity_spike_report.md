# Element Identity Design Spike — Results

Generated: 2026-12-04T06:58:07.042742+00:00
Fixture: http://127.0.0.1:64069/index.html

## Stability by scenario (share of matched ground-truth elements keeping the same hash)

| Scheme | Re-render (framework-style innerHTML replace, new random classes) | Navigate away and back (SPA route change) | Modal close and reopen (form rebuilt on each open) | Record data change (row text edited; pre-registered tie-break) |
|---|---|---|---|---|
| attr-sig | 1.0 (13/13) | 1.0 (13/13) | 1.0 (17/17) | 1.0 (13/13) |
| struct-ctx | 1.0 (13/13) | 1.0 (13/13) | 1.0 (17/17) | 1.0 (13/13) |
| text-ctx | 1.0 (13/13) | 1.0 (13/13) | 1.0 (17/17) | 0.8462 (11/13) |

## Collisions (merged ground-truth identities per snapshot)

| Scheme | t0_list | t1_rerender | t2_detail | t3_list_back | t4_modal_open1 | t5_modal_open2 | t6_data_change | total merged ids |
|---|---|---|---|---|---|---|---|---|
| attr-sig | 3 | 3 | 0 | 3 | 3 | 3 | 3 | 48 |
| struct-ctx | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| text-ctx | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

**Selected scheme:** `struct-ctx`

**Selection rule (pre-registered):** stability ≥ 0.95 on the three mandated scenarios; among eligible, fewest collisions; ties broken on the data-change scenario.

**Rationale:** Collision tie broken on the data-change scenario: context that mutates with record data cannot be a stable identity.
