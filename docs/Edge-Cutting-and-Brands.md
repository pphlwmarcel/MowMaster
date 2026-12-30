# Edge Cutting & Brands

[← Back to Documentation Index](README.md)

MowMaster works with any mower exposed via `lawn_mower.*` and supports brand-specific edge cutting without hardcoding vendor integrations.

## How Edge Cutting Is Triggered

MowMaster triggers an edge cut when **either** condition holds:
1. **`switch.<name>_edge_cut_next` is `on`** (queued manually for the next start), **or**
2. **`edge_cut_interval > 0`** and `(total_runs_count + 1) % edge_cut_interval == 0`.

When the mower actually transitions into a mowing state, `edge_cut_next` clears and any pending interval guard resets.

## Supported `edge_cut_service` Formats

| Format | Example | How MowMaster Calls It |
| :--- | :--- | :--- |
| **Direct button entity** | `button.my_mower_edge_cut` or `input_button.edge_cut` | `button.press` / `input_button.press` with `{"entity_id": "<entity>"}` (case-insensitive; `unknown` unpressed buttons are allowed). |
| **Direct script / switch / helper** | `script.mower_edge_cut`, `switch.my_mower_edge`, `input_boolean.edge_flag` | `<domain>.turn_on` with `{"entity_id": "<entity>"}` (`unknown` state allowed). |
| **Generic service + JSON target** | `edge_cut_service: switch.turn_on` + `edge_cut_data: '{"entity_id": "switch.my_edge"}'` (also `button.press`, `script.turn_on`, `homeassistant.turn_on`, `turn_off`, `toggle`) | Validates target exists, is not `unavailable`, and is not `mower_entity` (supports single string or list). |
| **Vendor service call** | `edge_cut_service: landroid_cloud.ots` + `edge_cut_data: '{"bc": true}'` | Calls `<domain>.<service>` with `{"entity_id": mower_entity, ...parsed_json}`. |

> **Tip:** If you enter `button.press` without `edge_cut_data`, MowMaster attempts to resolve a companion edge-cut button via auto-discovery.

## Safety Guards & Failure Handling

- **Missing / `unavailable` / self target:** Logs a warning and falls back to `lawn_mower.start_mowing` instead of raising `ServiceNotFound` or targeting `mower_entity` with `button.press` / `switch.turn_on` / `homeassistant.turn_on`.
- **Malformed `edge_cut_data` JSON (or non-object JSON):** Logs a warning and aborts the edge-cut call **without** clearing `edge_cut_next`. During automatic interval runs, a 15-minute backoff (`_pending_edge_cut_run`) prevents repeated log spam every 5 minutes.
- **Transient cloud/service errors (`HomeAssistantError`, `vol.Invalid`):** Caught and logged as warnings so all 25 MowMaster entities stay available; neither `edge_cut_next` nor `_pending_edge_cut_run` is mutated.
- **Duplicate interval guard & manual override:** Automatic interval edge cuts are deduplicated for `15 min` (`900 s`) while waiting for cloud latency to report a mowing state. Pressing `button.<name>_start_mow_now` or calling `mowmaster.start_mowing` passes `manual=True`, bypassing that 15-minute guard so you can always retry immediately.

## Brand-Neutral Integration Patterns

MowMaster works out of the box with Worx Landroid, Husqvarna Automower, Gardena, Mammotion Luba, Dreame, Segway Navimow, Roborock, Ecovacs Goat, Bosch Indego, and any other `lawn_mower.*` integration.

| Pattern | Typical Setup |
| :--- | :--- |
| **Custom HA button exposed by the mower integration** | Auto-discovered as `button.<mower>_edge_cut` (or similar); no JSON needed. |
| **Vendor edge-cut / border-cut service** | Set `edge_cut_service` to `<integration>.<service>` and pass required parameters in `edge_cut_data` as JSON (e.g. `{"bc": true}` for Worx `landroid_cloud.ots`). |
| **Multi-step vendor routine (zone select + start)** | Wrap the steps in a HA `script.*` and set `edge_cut_service` to `script.my_edge_cut_routine`. |
| **No edge-cut feature on the mower** | Leave `edge_cut_service` empty and `edge_cut_interval` at `0`. |

## Recognized Mower States

- **`MOWING_STATES`:** `mowing`, `cutting`, `mow`, `edgecut`, `edge_cut`, `edgecutting`, `border_cut`, `zoning`
- **`DOCKED_STATES`:** `docked`, `charging`, `idle`, `standby`
- **`UNAVAILABLE_STATES`:** `unavailable`, `unknown`, `""`
- **`paused`:** Intentionally outside both `MOWING_STATES` and `DOCKED_STATES` so a manually paused mower is not automatically recalled or restarted.
- **`parked`:** Intentionally outside `DOCKED_STATES` because several integrations use `parked` for manual *"park until further notice"*.
