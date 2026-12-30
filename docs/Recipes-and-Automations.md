# Recipes & Automations

[← Back to Documentation Index](README.md)

Copy-paste examples using placeholders (`<name>`, `<entry_id>`). Replace entity IDs with the localized IDs created in your Home Assistant instance.

## 1. Sensor-Only Mode (`auto_mow: off`) With Custom Automation

Keep `switch.<name>_auto_mow` turned `off` and drive your mower (or notifications) yourself:

```yaml
alias: "Mower: Start when MowMaster permits"
trigger:
  - platform: state
    entity_id: binary_sensor.<name>_mowing_permitted
    to: "on"
    for:
      minutes: 5
condition:
  - condition: state
    entity_id: lawn_mower.my_mower
    state: docked
  - condition: numeric_state
    entity_id: sensor.<name>_remaining_budget
    above: 15
action:
  - action: mowmaster.start_mowing
```

And recall when an unsafe condition starts:

```yaml
alias: "Mower: Recall on rain, heat, wildlife, or quiet hours"
trigger:
  - platform: state
    entity_id:
      - binary_sensor.<name>_rain_moisture_blocked
      - binary_sensor.<name>_heat_blocked
      - binary_sensor.<name>_wildlife_blocked
      - binary_sensor.<name>_quiet_hours_blocked
    to: "on"
condition:
  - condition: state
    entity_id: lawn_mower.my_mower
    state: mowing
action:
  - action: mowmaster.dock_mower
```

*(Note: `rain_moisture_blocked` also turns `on` for morning dew; check `state_attr('binary_sensor.<name>_rain_moisture_blocked', 'rain_active')` if you only want to recall on active/approaching rain.)*

## 2. Targeting One Instance With Multiple Mowers

All five services (`set_fertilized`, `start_mowing`, `dock_mower`, `reset_daily_budget`, `set_moisture_score`) accept an optional `config_entry_id`. Omit it to target all MowMaster instances.

```yaml
action: mowmaster.start_mowing
data:
  config_entry_id: "<entry_id>"
```

*(Use the UI **Actions** / **Services** selector to pick your instance by name instead of looking up the raw ID.)*

## 3. Sync Moisture After Manual Lawn Irrigation

If you run a sprinkler controller without a soil moisture sensor, bump the internal moisture account when watering ends:

```yaml
alias: "MowMaster: Mark lawn wet after irrigation"
trigger:
  - platform: state
    entity_id: switch.lawn_sprinklers
    to: "off"
action:
  - action: mowmaster.set_moisture_score
    data:
      moisture_score: 65
```

## 4. Record Fertilization Automatically

Trigger `mowmaster.set_fertilized` from a helper button, dashboard tap action, or NFC tag:

```yaml
action: mowmaster.set_fertilized
data:
  date: "2026-05-01"
```

## 5. Compact Dashboard Card (Built-in Cards Only)

```yaml
type: entities
title: MowMaster
entities:
  - entity: binary_sensor.<name>_mowing_permitted
  - entity: switch.<name>_auto_mow
  - entity: switch.<name>_edge_cut_next
  - entity: sensor.<name>_remaining_budget
  - entity: sensor.<name>_mowed_today
  - entity: sensor.<name>_moisture_score
  - entity: sensor.<name>_dew_spread
  - entity: sensor.<name>_growth_index
  - entity: button.<name>_start_mow_now
  - entity: button.<name>_dock_mower
  - entity: button.<name>_mark_fertilized
```

To show active blocking reasons cleanly in a Markdown card:

```yaml
type: markdown
title: Mowing Status
content: |
  {% set reasons = state_attr('binary_sensor.<name>_mowing_permitted', 'blocking_reasons') or [] %}
  {% if is_state('binary_sensor.<name>_mowing_permitted', 'on') %}
    Ready to mow ({{ states('sensor.<name>_remaining_budget') }} min left today).
  {% else %}
    Blocked by: {{ reasons | join(', ') }}
  {% endif %}
```
