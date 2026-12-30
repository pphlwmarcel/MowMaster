# MowMaster 🌿🤖

[![Home Assistant Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=pphlwmarcel&repository=MowMaster&category=integration)
[![Version](https://img.shields.io/badge/version-0.2.16-blue.svg)](https://github.com/pphlwmarcel/MowMaster)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[English](README.md) | **Deutsch**

**Der intelligente Rasenmähroboter-Slot- und Wachstums-Controller für Home Assistant.**

MowMaster macht jeden handelsüblichen Mähroboter smarter. Anstelle von starren Wochenzeitplänen ermittelt MowMaster anhand von **biologischem Rasenwachstum (GDD & Standort-Photoperiode)** und **physikalischer Rasenfeuchte-Bilanzierung**, *wie viel* dein Rasen heute wirklich gemäht werden muss und *wann* das perfekte Zeitfenster (trockener Halm, kein Hitzestress, kein Frost, aktiver Tierschutz) vorliegt.

---

## 🌟 Highlights & Architektur

### 1. Universell & Herstellerunabhängig
Steuert jeden Mähroboter über die offizielle Home Assistant `lawn_mower`-Plattform (z.B. Worx Landroid, Dreame, Segway Navimow, Gardena, Husqvarna Automower, Ecovacs Goat, Roborock, Bosch Indego, Mammotion Luba u.v.m.).

### 2. Einsteigerfreundlich & Pro-Konfiguration nach Maß
* **Basis-Modus:** Wähle lediglich deinen Mähroboter (`lawn_mower.*`), deine Wetter-Entität (`weather.*`), die Rasenfläche ($m^2$) und das Navigationsprinzip (*Chaos* oder *Systematisch in Bahnen*). MowMaster arbeitet sofort vollautomatisch mit physikalisch sinnvollen Standardwerten.
* **Pro-Modus (direkt beim Setup oder jederzeit über „Konfigurieren“):** Binde eigene Sensoren deiner lokalen Wetterstation, Bodenfeuchtesensoren, Sonnensensoren (Differenztemperatur / Pyranometer), Regensensoren oder DWD-Regenradar ein und passe alle Grenzwerte feingranular an.

### 3. Zwei-Säulen-Berechnung

#### 🌱 Säule 1: Biologische Wachstums-Engine & Tagesmähbudget
* **Growing Degree Days (GDD):** Berechnet die täglichen Wachstumsgradtage ($T_{\text{base}} = 6\,^\circ\text{C}$, $T_{\text{cap}} = 28\,^\circ\text{C}$) aus Wettervorhersage (`weather.get_forecasts`) und real gemessenen Tages-Min/Max-Temperaturen inklusive biologischer C3-Rasen-Optimumkurve ($16\text{–}22\,^\circ\text{C}$).
* **Weltweite astronomische Standort-Photoperiode:** Berechnet anhand des in Home Assistant hinterlegten Breitengrads (`latitude`) und des Kalendertags exakt die astronomische Tageslänge und den phänologischen Jahreszeit-Trend (funktioniert weltweit auf Nord- und Südhalbkugel). Im Spätherbst und Winter geht das Mähbudget dadurch automatisch in die Winterruhe (`0 min`).
* **Düngung & Bewässerung:** Berücksichtigt den Wachstumsschub nach einer Rasendüngung (exponentielle Abklingkurve, Auslauf nach 45 Tagen) sowie Bodenfeuchte bzw. regelmäßige Sommerbewässerung.

#### ☀️ Säule 2: Physikalisches Feuchtemodell & Slot-Finder
Gibt das Mähen (`binary_sensor.<name>_mowing_permitted`) nur frei, wenn alle Schutzregeln grünes Licht geben:
* **Trockener Rasenhalm:** Kombinierte Prüfung aus **Taupunktspreizung** ($T - T_{\text{dew}} \ge 2{,}5\,^\circ\text{C}$) und dem **Rasenfeuchte-Konto** (`moisture_score < 3.0 pts`).
* **Eigenes physikalisches Nässe-Konto:** Falls kein externer Nässe-Helper hinterlegt ist, bilanziert MowMaster fortlaufend die **Befeuchtungsrate** (Regen, Nebel, nächtliche Taukondensation am Halm) gegen die **Abtrocknungsrate** (Dampfdruckdefizit, Windgeschwindigkeit, Sonnenstand und Solarstrahlung).
* **Vorausschauender Regenschutz:** Sofortiger Stopp bei aktivem Regen sowie vorausschauendes Heimsenden vor eintreffenden Regenfronten über ein Regenradar (Minuten-Countdown, Niederschlagsmenge in $\text{mm}$ oder Regenwahrscheinlichkeit in $\%$).
* **Kälte- & Hitzeschutz:** Kein Mähen bei Kälte ($< 9\,^\circ\text{C}$, Schutz vor gebrochenen/gefrorenen Halmen) oder extremer Hitze ($\ge 28\,^\circ\text{C}$, Schutz vor Rasenverbrennung).
* **Tageslicht-Schutz:** Kein Mähen, solange die Sonne unter dem Horizont steht (der optimale Morgenstart ergibt sich physikalisch aus Taupunktspreizung, Feuchtekonto, Mindesttemperatur und Igelschutz-Nachlauf).
* **Igelschutz & Ruhezeiten:** Kein Mähen zwischen Sonnenuntergang und Sonnenaufgang (inkl. einstellbarer Vor-/Nachlaufzeiten zum Schutz dämmerungsaktiver Kleintiere) sowie innerhalb definierter Ruhezeiten. Ein laufender Mäher wird bei Beginn von Regen, Hitze, Igelschutz oder Ruhezeit automatisch zurückgerufen.
* **Automatische Einheiten-Normalisierung:** Unterstützt `°C`/`°F`/`K` (inkl. Differenztemperaturen `°C`/`°F` für Sonnensensoren), Wind (`km/h`, `m/s`, `mph`, `kn`, `ft/s`, `Bft`), Niederschlag/Raten (`mm`, `mm/h`, `mm/hr`, `l/m²/h`, `in`, `in/h`, `in/hr`) sowie Solarstrahlung (`W/m²`, `kW/m²`) und Beleuchtungsstärke (`lx`/`klx`, automatisch nach `W/m²` umgerechnet).

### 4. Intelligentes Laufzeit-, Zyklus- & Kanten-Management
* **Anti-Overmowing (Early Recall):** Holt überdimensionierte Mäher auf kleinen Flächen nach Erreichen des täglichen Mähbudgets (oder der maximalen Einzellaufzeit) vorzeitig in die Ladestation zurück.
* **Multi-Cycle:** Schickt kleinere Mäher auf großen Rasenflächen nach dem Zwischenladen automatisch erneut los, bis das Tagesbudget abgearbeitet ist.
* **Automatisches Kantenmähen:** Unterstützt ein festes Intervall (z.B. jeder 3. Start) oder das manuelle Vorwählen für die nächste Ausfahrt – inklusive Unterstützung für herstellerspezifische Dienste (wie `landroid_cloud.ots`).

---

## 📦 Installation

### Voraussetzungen
* **Home Assistant:** Mindestens `2025.11.0` (inline `brand/`-Icons werden ab `2026.3` nativ angezeigt; der integrierte Marketplace ist ab `2026.11` verfügbar).

### Option A: Über den Home Assistant Marketplace (Empfohlen)
1. Öffne **Einstellungen $\rightarrow$ Marketplace**, suche nach **MowMaster**, klicke auf **Installieren** (bzw. **Herunterladen**) und starte Home Assistant neu.
<!-- ha-marketplace:exclude-start -->

   [![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=pphlwmarcel&repository=MowMaster&category=integration)
<!-- ha-marketplace:exclude-end -->

### Option B: Manuelle Installation
1. Kopiere den Ordner `custom_components/mowmaster` aus diesem Repository in dein Home Assistant Konfigurationsverzeichnis unter `/config/custom_components/mowmaster`.
2. Starte Home Assistant neu.

---

## ⚙️ Einrichtung & Konfiguration

1. Gehe in Home Assistant zu **Einstellungen $\rightarrow$ Geräte & Dienste $\rightarrow$ Integration hinzufügen**.
2. Suche nach **MowMaster**.
3. **Grundeinrichtung:**
   * **Mähroboter-Entität:** Dein `lawn_mower.*`
   * **Wetterdienst-Entität:** Dein `weather.*` (z.B. DWD, Met.no, OpenWeatherMap)
   * **Rasenfläche ($m^2$):** Netto-Rasenfläche in Quadratmetern
   * **Navigationsprinzip:** *Chaos-Prinzip / Begrenzungskabel* ($\approx 50\,\text{m}^2/\text{h}$) oder *Systematisch in Bahnen (RTK / LiDAR / Kamera)* ($\approx 120\,\text{m}^2/\text{h}$)
   * **Rasen wird im Sommer regelmäßig bewässert:** Verhindert die sommerliche Trockenheits-Drosselung des Wachstumsindex, wenn kein Bodenfeuchtesensor vorhanden ist.
   * **Erweiterte Pro-Einstellungen konfigurieren:** Wenn aktiviert, führt dich der Assistent sofort durch die 3 Experten-Schritte (Sensoren, Grenzwerte, Laufzeit/Kantenschnitt).
   * **Automatische Sensor-Erkennung (Auto-Discovery):** Begleit-Sensoren deiner Mäher- und Wetter-Integration (z.B. Regensensor des Mähers, Akku-Sensor, DWD-Taupunkt, DWD-Regenradar, Niederschlag und Wind) werden automatisch erkannt, in den Pro-Optionen sichtbar vorausgefüllt und können jederzeit durch eigene lokale Sensoren überschrieben oder geleert werden.
   * **Flexible Sonnensensor-Unterstützung (Exklusiv-Auswahl):** In den Pro-Optionen kann wahlweise ein **Differenztemperatur-Sensor (`°C` / `°F`)** (inkl. frei einstellbarem Schwellenwert ab wann direkte Sonne statt diffuser Bewölkung vorliegt, Standard $10\,^\circ\text{C}$), ein **Solarstrahlungssensor ($\text{W/m}^2$ / Lux)** oder ein **Binärer Sonnensensor (`on`/`off`)** hinterlegt werden.
4. **Spätere Anpassung:** Über den Button **Konfigurieren** in der Integration können jederzeit alle **Grundeinstellungen** sowie sämtliche **Pro-Optionen** angepasst oder optionale Sensoren wieder entfernt werden.

---

## 📊 Entitäten-Übersicht (25 Entitäten)

> **Hinweis zu Entity-IDs:** Die Tabellen unten zeigen den jeweiligen `translation_key` als Platzhalter (`<domain>.<name>_<translation_key>`). Beim Anlegen erzeugt Home Assistant die tatsächliche `entity_id` aus dem übersetzten Anzeigenamen in deiner HA-Sprache (sowie Gerätename bzw. deinen Namenseinstellungen, z. B. Area-Präfix).

### Binäre Sensoren (`binary_sensor`)
| Entität | Beschreibung |
| :--- | :--- |
| `binary_sensor.<name>_mowing_permitted` | **Master-Mähfreigabe** (`on` = alle Bedingungen optimal & Mähbedarf vorhanden). Enthält detaillierte Diagnose-Attribute (`blocking_reasons`, `moisture_score`, `target_daily_minutes` etc.). |
| `binary_sensor.<name>_rain_moisture_blocked` | `on`, wenn es regnet, Regen bevorsteht, der Rasen noch nass ist oder die Taupunktspreizung zu gering ist. |
| `binary_sensor.<name>_heat_blocked` | `on`, wenn die Temperatur die Hitzeschutz-Grenze (Standard $28\,^\circ\text{C}$) erreicht oder überschreitet. |
| `binary_sensor.<name>_cold_blocked` | `on`, wenn die Temperatur unter der Mindest-Mähtemperatur (Standard $9\,^\circ\text{C}$) liegt. |
| `binary_sensor.<name>_wildlife_blocked` | `on`, wenn der Igelschutz (Nacht & Dämmerungspuffer vor Sonnenuntergang / nach Sonnenaufgang) greift. |
| `binary_sensor.<name>_quiet_hours_blocked` | `on`, während die konfigurierte Ruhezeit (z.B. 20:00–08:00 Uhr) aktiv ist. |
| `binary_sensor.<name>_seasonal_time_blocked` | `on`, solange die Sonne unter dem Horizont steht (Tageslicht-Blockade vor Sonnenaufgang / nach Sonnenuntergang). |
| `binary_sensor.<name>_growth_dormant_blocked` | `on`, wenn aufgrund von Kälte oder kurzen Wintertagen aktuell kein biologisches Rasenwachstum stattfindet (Winterruhe). |
| `binary_sensor.<name>_battery_blocked` | `on`, wenn der Akkustand des Mähers unter der konfigurierten Start-Mindestgrenze liegt (bei `unknown`/`unavailable` bewusst fail-open). |

### Sensoren (`sensor`)
| Entität | Einheit | Beschreibung |
| :--- | :---: | :--- |
| `sensor.<name>_mow_urgency` | `%` | Aktuelle Mähdringlichkeit heute (0–100 %). |
| `sensor.<name>_growth_index` | `x` | Biologischer Wachstumsfaktor (inkl. Attributen `growing_degree_days`, `season_factor`, `daylight_hours`, `latitude`). |
| `sensor.<name>_dew_spread` | `°C` | Aktuelle Taupunktspreizung ($T - T_{\text{dew}}$). |
| `sensor.<name>_dew_point` | `°C` | Berechneter (Magnus-Tetens) oder lokal gemessener Taupunkt. |
| `sensor.<name>_moisture_score` | `pts` | Aktuelles Rasenfeuchte-Konto (`0` = trocken, `100` = gesättigt). |
| `sensor.<name>_drying_rate` | `pts/h` | Aktuelle physikalische Abtrocknungsrate des Rasens. |
| `sensor.<name>_wetting_rate` | `pts/h` | Aktuelle physikalische Befeuchtungsrate durch Regen, Nebel oder Tau. |
| `sensor.<name>_remaining_budget` | `min` | Heute noch verbleibende Soll-Mähzeit. |
| `sensor.<name>_mowed_today` | `min` | Heute bereits absolvierte Mähzeit (übersteht HA-Neustarts; `unavailable`/`unknown` starten oder beenden keine Session, nach Downtime geparkte Mäher schließen die wiederhergestellte Session automatisch). |
| `sensor.<name>_days_since_fertilized` | `d` | Vergangene Tage seit der letzten eingetragenen Rasendüngung. |

### Schalter (`switch`)
| Entität | Beschreibung |
| :--- | :--- |
| `switch.<name>_auto_mow` | **Autonome Mähsteuerung (Standard: `off`):** Im Zustand `off` liefert MowMaster nur Sensoren und Empfehlungen. Wenn `on`, startet MowMaster den Mäher bei Freigabe und `≥ 15 min` Restbudget automatisch und ruft ihn bei Gefahren (Regen, Hitze, Dämmerung, Ruhezeit), `max_run_time` oder erreichtem Tagesbudget sofort in die Station zurück. Manuell pausierte Mäher (`paused`) werden nicht automatisch zurückgerufen. |
| `switch.<name>_edge_cut_next` | Merkt für den nächsten Startbefehl einen Kantenschnitt vor (schaltet sich nach erfolgtem Start automatisch wieder zurück). |

### Tasten (`button`)
| Entität | Beschreibung |
| :--- | :--- |
| `button.<name>_mark_fertilized` | Speichert das heutige Datum als neues Düngedatum für den Wachstums-Boost. |
| `button.<name>_start_mow_now` | Startet den Mähroboter sofort (unter Berücksichtigung eines evtl. anstehenden Kantenschnitts). |
| `button.<name>_dock_mower` | Schickt den Mähroboter sofort zurück zur Ladestation. |
| `button.<name>_reset_daily_budget` | Setzt den Zähler der heute gemähten Minuten auf `0` zurück. |

---

## 🛠️ Dienste (Services)

MowMaster stellt fünf Dienste bereit, die in Skripten, Automationen oder Dashboard-Karten genutzt werden können. Bei mehreren eingerichteten Mähern kann jeder Dienst optional über `config_entry_id` auf eine einzelne MowMaster-Instanz beschränkt werden (ohne Angabe werden alle Instanzen angesprochen):

### 1. `mowmaster.set_fertilized`
Trägt ein Düngedatum ein (ohne Angabe von `date` wird automatisch das heutige Datum verwendet):
```yaml
action: mowmaster.set_fertilized
data:
  date: "2026-05-01"
```

### 2. `mowmaster.start_mowing`
Startet den Mähvorgang (inkl. automatischer Kantenschnitt-Logik, falls ein Intervall oder der Kantenschnitt-Schalter aktiv ist):
```yaml
action: mowmaster.start_mowing
```

### 3. `mowmaster.dock_mower`
Ruft den Mähroboter sofort zur Ladestation zurück:
```yaml
action: mowmaster.dock_mower
```

### 4. `mowmaster.reset_daily_budget`
Setzt die heute gemähte Zeit auf `0` Minuten zurück:
```yaml
action: mowmaster.reset_daily_budget
```

### 5. `mowmaster.set_moisture_score`
Kalibriert das interne Rasenfeuchte-Konto manuell (z.B. `0` = komplett trocken, `50` = taunass, `100` = gesättigt):
```yaml
action: mowmaster.set_moisture_score
data:
  moisture_score: 50
```

---

## 📚 Vollständige Dokumentation

Ausführliche Guides (auf Englisch) zu allen Einstellungen, kompletten Berechnungsformeln inkl. Rechenbeispielen, Einheiten-Konvertierung, Auto-Discovery-Regeln, Kantenmähen, Automations-Rezepten, Troubleshooting und Entwickler-Architektur findest du unter **[docs/](docs/README.md)**.

---

## 📄 Lizenz
Veröffentlicht unter der [MIT License](LICENSE).
