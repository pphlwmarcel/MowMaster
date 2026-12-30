# MowMaster Documentation

Welcome to the complete documentation for **MowMaster**, the intelligent robotic lawn mower slot and growth controller for Home Assistant.

> Keeping documentation in `docs/` versions every guide alongside the code in commits and pull requests. All pages use standard relative links and Mermaid diagrams so they render cleanly on GitHub and can also be mirrored into a GitHub Wiki if desired.

## Navigation

| Page | Summary | Audience |
| :--- | :--- | :--- |
| [Getting Started](Getting-Started.md) | Basic vs. Pro mode, `auto_mow` behavior, first 24 hours, and multi-mower setup. | New users |
| [Configuration Reference](Configuration-Reference.md) | Every Basic and Pro option, exact keys, ranges, defaults, units, and clearing rules. | All users |
| [Calculation & Physical Model](Calculation-and-Physical-Model.md) | Complete GDD, photoperiod, moisture balance, slot evaluation math, and worked examples. | Power users |
| [Sensors, Units & Discovery](Sensors-Units-and-Discovery.md) | All 13 optional sensors, unit conversion table, radar formats, and auto-discovery rules. | Pro users / weather stations |
| [Edge Cutting & Brands](Edge-Cutting-and-Brands.md) | Direct entities vs. custom services, JSON payloads, retry guard, and brand-neutral patterns. | Pro users |
| [Recipes & Automations](Recipes-and-Automations.md) | Ready-to-use YAML for sensor-only mode, multi-mower services, calibration, and dashboard cards. | Users |
| [Troubleshooting & FAQ](Troubleshooting-and-FAQ.md) | Diagnosing `blocking_reasons`, `dew_wet` vs. `surface_wet`, entity naming, DST, and bug reporting. | Support / self-help |
| [Reporting Issues & Feature Requests](Reporting-Issues-and-Feature-Requests.md) | Exactly which data to include, where to find it in Home Assistant, debug logging, and privacy checklist. | Users / contributors |
| [Developer Guide](Developer-Guide.md) | Architecture boundaries, data flow diagram, state machine, storage schema, tests, and release checklist. | Contributors |

## Quick Links

- [Repository & README](../README.md) ([Deutsch](../README.de.md))
- [Issue Tracker](https://github.com/pphlwmarcel/MowMaster/issues)
- [Releases & Changelogs](https://github.com/pphlwmarcel/MowMaster/releases)
- [MIT License](../LICENSE)
