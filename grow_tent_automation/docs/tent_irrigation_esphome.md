# Tent Irrigation — Home Assistant / ESPHome

*HA-relevant content migrated from the Grow Tent project. Physical hardware docs are in [`Tent_Irrigation_Project.md`](./Tent_Irrigation_Project.md) (same folder).*

---

## Operation Modes (Home Assistant Controlled)

### Feed Cycle
| Component | State | Control |
|-----------|-------|---------|
| Feed Pump (Flora Flex) | ON | Home Assistant |
| Flush Pump (DEKOPRO) | OFF | Home Assistant |
| Flush Valve | CLOSED | Home Assistant (12V DC) |
| Feed Valve | OPEN | Home Assistant (12V DC) |
| Drain Valve | CLOSED | Home Assistant (12V DC) |
| **Result** | Nutrients flow to emitters | |

### Flush Cycle (Push nutrients, fill with clean water)
| Component | State | Control |
|-----------|-------|---------|
| Feed Pump (Flora Flex) | OFF | Home Assistant |
| Flush Pump (DEKOPRO) | ON | Home Assistant |
| Flush Valve | OPEN | Home Assistant (12V DC) |
| Feed Valve | CLOSED | Home Assistant (12V DC) |
| Drain Valve | OPEN or CLOSED | Home Assistant (12V DC) |
| **Result** | Clean water pushes remaining nutrients to plants, then fills lines | |

**Note:** All U.S. Solid 3/4" 12V DC solenoid valves are controlled by Home Assistant via the ESP32 relay outputs.

### Night Pulses (Reservoir Mixing & Aeration During Dark Period)

Replaces the older indefinite "night cycle" loop. Discrete pulse sequences run at user-set times after lights-off, gated by growth stage.

**Pulse shape** (per session, durations are UI-editable `input_number`s):
1. Stir pumps ON for `night_pulse_stir_pre_minutes` (default 7 min) — homogenize
2. 500 ms gap
3. Air pump ON for `night_pulse_air_minutes` (default 45 min) — aerate
4. 500 ms gap
5. Stir pumps ON for `night_pulse_stir_post_minutes` (default 5 min) — re-mix
6. `input_boolean.alternating_active` flips on for the full sequence, off at end

Total ≈ 57 min per pulse. Air max capped at 55 min so total stays under the 60-min air-pump watchdog threshold.

**Schedule helpers** (UI-editable absolute clock times — drag in HA Helpers UI):

| Stage group (covers) | Helper(s) | Defaults |
|---|---|---|
| Veg-side: Seedling, Early Veg, Veg, Transition | `input_datetime.night_pulse_veg_1`, `_2` | 14:00, 16:00 (lights_off 12:00 + 2h, +4h) |
| Flower-side: Early Flower, Flower, Late Flower | `input_datetime.night_pulse_flower_1` … `_5` | 08:00, 10:00, 12:00, 14:00, 16:00 (lights_off 06:00 + 2/4/6/8/10h) |

If you shift your lights schedule, drag the pulse times to match — they don't auto-adjust.

**Automations:** `automation.irrigation_night_pulses_veg`, `automation.irrigation_night_pulses_flower` (one per stage group). Both gated on `input_boolean.irrigation_enabled` and the appropriate stage list.

**Script:** `script.run_night_pulse` is the single entry point — both automations call it. Reuses the same pump entities as `script.run_alternating`.

---

## ESP32 Entities Visible in Home Assistant

Device: `tent-irrigation-controller`

### Binary Sensors (float switches)
| Entity | GPIO | Description |
|--------|------|-------------|
| Feed Empty Irrigation Tent | GPIO21 | Feed reservoir — empty level |
| Feed Half Irrigation Tent | GPIO19 | Feed reservoir — half level |
| Feed Three Quarter Irrigation Tent | GPIO18 | Feed reservoir — three quarter level |
| Feed Full Irrigation Tent | GPIO16 | Feed reservoir — full level |
| Flush Empty Irrigation Tent | GPIO17 | Flush reservoir — empty level |
| Flush Half Irrigation Tent | GPIO13 | Flush reservoir — half level |
| Flush Full Irrigation Tent | GPIO14 | Flush reservoir — full level |

### Sensors
| Entity | GPIO | Description |
|--------|------|-------------|
| Feed Temperature | GPIO4 (1-wire) | Feed reservoir temp (Dallas, addr `0x5000000047758c28`) — `sensor.feed_temperature_irrigation_tent` |
| Flush Temperature | GPIO4 (1-wire) | Flush reservoir temp (Dallas, addr `0x6f000000455cab28`) — `sensor.flush_temperature_irrigation_tent` |
| Pressure Pre-Regulator Tent | GPIO34 (ADC) | System pressure before regulator (PSI) |
| Pressure Post-Regulator Tent | GPIO35 (ADC) | System pressure after regulator (PSI) |
| Flow Rate Irrigation Tent | GPIO32 (pulse) | Flow rate (L/min) — sensor range: **1–100 L/min** — entity: `sensor.flow_rate_irrigation_tent`. Steady emitter flow (0.85 L/min) sits just below cut-in; see `Tent_Irrigation_Project.md` |
| Flow Total Irrigation Tent | GPIO32 (pulse) | Cumulative volume (L) — entity: `sensor.flow_total_irrigation_tent` |

**Dead-transducer floor (firmware, 2026-07-17):** each pressure sensor averages the raw ADC voltage (5-sample window at 2 s, published every 2 s) and publishes **NAN → `unknown` in HA** when the settled voltage is below 0.20 V — i.e. the transducer is disconnected, unpowered, or failed (a healthy one outputs 0.333 V at 0 psi). Before this, a dead transducer read a believable flat `0.0 psi` (the pre-reg transducer did exactly that for weeks). This replaces the earlier `binary_sensor.pressure_sensor_fault_irrigation_tent` badge, which had been removed from firmware. Informational only; no automation acts on pressure.

### Valves (solenoid control)
| Entity | GPIO | Description |
|--------|------|-------------|
| Flush Drain Valve | GPIO22 | End-of-line drain valve — `valve.flush_drain_valve_irrigation_tent` |
| Flush Valve | GPIO23 | Flush distribution valve — `valve.flush_valve_irrigation_tent` |
| Flush Fill Valve | GPIO25 | Flush reservoir fill valve — `valve.flush_fill_valve_irrigation_tent` |
| Feed Fill Valve | GPIO26 | Feed reservoir fill valve — `valve.feed_fill_valve_irrigation_tent` |
| Feed Valve | GPIO27 | Feed distribution valve — `valve.feed_valve_irrigation_tent` |
| Feed Return Valve | GPIO5 | **Added 2026-10-20, NOT flashed yet.** Pump bypass back to the feed tank, own relay — `valve.feed_return_valve_irrigation_tent`. Firmware refuses to open it unless the Feed Valve is open; closing the Feed Valve closes it |

> **GPIO25 = Flush Fill, GPIO26 = Feed Fill** — confirmed against the wiring 2026-06-19 (an earlier revision of this doc had these two reversed).

> **Board = 38-pin DevKitC, ESP32-WROOM-32E** (user, 2026-10-20). The new relay (same
> active-HIGH 12 V type as the other five) had to go on a **strapping pin** — no plain GPIO was left:
> - **GPIO5 (FEED-RETURN):** weak pull-up at boot, so the relay may click for a few ms before
>   `on_boot` closes it. Harmless (pump is off at boot). Verify with a 3× dry power-cycle test.
> - **MAIN (GPIO2) was DROPPED 2026-10-23** (user), along with the check valve right after the
>   pump. The end-of-line check valve keeps the line full, both tanks sit below the emitters, and a
>   shut FEED-IN/FLUSH-IN already stops the pump drawing — so MAIN had no job. **GPIO2 is free**
>   (strapping pin: internal pull-down; held HIGH it can block USB download mode).
> - Left: GPIO2 (above), GPIO0/12/15 (avoid — boot mode / flash-voltage strap) and GPIO36/39
>   (input-only; 36 reserved for the deferred suction transducer).
> - HA never opens these valves directly: every feed/flush calls the 4 line scripts in
>   `homeassistant-config/packages/tent/irrigation/lines.yaml`, which own the valve order
>   (MAIN removed in `ff37b53`). Firmware: FEED-RETURN `aa6bc01`, MAIN removed `6f2bf93`
>   (esphome-config). 12 V rail = Mean Well LRS-150-12.

### Air Diverter Servo (added 2026-08-16)
| Entity | GPIO | Description |
|--------|------|-------------|
| Air Route | GPIO33 (ledc 50 Hz) | Cam pinch valve — `select.air_route_irrigation_tent`; options `Both Open` / `Feed Air Blocked` / `Flush Air Blocked` |
| Air Servo Level | — | Bench calibration, −100…100% — `number.air_servo_level_irrigation_tent` |
| Air Servo Detach | — | Go limp for horn indexing — `button.air_servo_detach_irrigation_tent` |
| Air Servo Calibrate | — | Suspends the re-assert interval — `switch.air_servo_calibrate_irrigation_tent` |

> **GPIO33 carries the servo SIGNAL ONLY.** Power comes from a dedicated XL4016 buck at 6.0 V,
> and the buck's ground **must be bonded to the ESP32 ground** or the PWM has no reference.
> GPIO5 (second servo in the retired two-servo design) is now the **Feed Return Valve** relay (2026-10-20).
> Full wiring, states, HA integration and the bench procedure: **`air_diverter_valve.md`**.

---

## ESPHome Code — Complete File

**Device name:** `tent-irrigation-controller`
**Framework:** `esp-idf`
**Attenuation note:** Valid options are `0db`(1.1V), `2.5db`(1.5V), `6db`(2.2V), `12db`(3.9V), `auto`. Use `12db` for voltage divider output range (0.33–3.0V).

**Live source of truth:** `D:\Claude\Projects\esphome-config\tent-irrigation-controller.yaml` (deploys to ESPHome VM at `192.168.2.14:/root/config`). For any change, edit that file (or the dashboard copy) and trigger a build/flash via the ESPHome dashboard at http://192.168.2.14:6052.

> **The full config is no longer inlined here.** It drifted from the device and
> previously leaked the live API/OTA secrets. Authoritative sources, kept in sync:
>
> - **Local copy (version-controlled):** `D:\Claude\Projects\esphome-config\tent-irrigation-controller.yaml`
> - **Live dashboard (builds/flashes):** `http://192.168.2.14:6052` -> `tent-irrigation-controller.yaml`
>
> Secrets (`tent_irrigation_api_key`, `wifi_*`, `tent_irrigation_ap_password`) live in the
> dashboard `secrets.yaml`, not here. OTA uses the API key; there is no OTA password since 2026-09-20.
>
> **Power (2026-12-28):** the board is on its own smart plug, `switch.irrigation_controller_tent`. Keep it on:
> with it off no valve can open. To restart the board, switch it off for 45 s and on again; it comes back with all valves closed.
>
> **On-device failsafes (added 2026-06-19), independent of Home Assistant:**
> - Per-valve max-on watchdog - force-closes any valve open past `valve_max_on_time` (40 min).
> - `api: reboot_timeout: 10min` - reboots (outputs default OFF -> valves closed) if HA is unreachable.
> - Fill-full interlocks - `Feed Full` / `Flush Full` float trips immediately close the matching fill valve.
> - Pressure sensors publish NAN (HA `unknown`) below the 0.20 V electrical floor instead of
>   a fake 0 psi (2026-07-17; supersedes the removed `Pressure Sensor Fault` flag).
>
> Pressure transfer function: `psi = (V - 0.333) / (3.0 - 0.333) * 30` (0-30 psi sensor).
> Raw volts are averaged (5 x 2 s window) BEFORE conversion; below 0.20 V the sensor reports NAN.
> Flow K-factor: 62.72 pulses/L (bucket test 2026-05-10).

---

## ESPHome Component Reference

### ADC Sensor (`sensor/adc`)

| Config Key | Required | Default | Notes |
|------------|----------|---------|-------|
| `pin` | Yes | — | Must be ADC1 pin when WiFi active on ESP32 |
| `attenuation` | No | `0db` | ESP32 only: `0db`(1.1V) `2.5db`(1.5V) `6db`(2.2V) `12db`(3.9V) `auto` |
| `raw` | No | false | Returns raw counts instead of calibrated voltage |
| `samples` | No | 1 | Number of ADC readings averaged per update |
| `sampling_mode` | No | `avg` | `avg`, `min`, or `max` |
| `update_interval` | No | `60s` | — |

**ESP32-WROOM-32E ADC pin map:**
- ADC1 (WiFi-safe): GPIO32, 33, 34, 35, 36, 39
- ADC2 (disabled when WiFi active): GPIO0, 2, 4, 12–15, 25–27 — **do not use for analog sensors**

**Usable voltage range:** ~0.075V to ~3.12V with `auto` attenuation.

**WiFi + ADC noise:** WiFi transmissions cause brief ADC noise spikes even on ADC1. Mitigated by `sliding_window_moving_average`. Add `samples: 5` if jitter persists in HA.

---

### Pulse Counter Sensor (`sensor/pulse_counter`)

| Config Key | Required | Default | Notes |
|------------|----------|---------|-------|
| `pin` | Yes | — | Any interrupt-capable GPIO |
| `count_mode.rising_edge` | No | `INCREMENT` | `DISABLE`, `INCREMENT`, or `DECREMENT` |
| `count_mode.falling_edge` | No | `DISABLE` | `DISABLE`, `INCREMENT`, or `DECREMENT` |
| `use_pcnt` | No | `true` | Use ESP32 hardware pulse counter (max 8 channels) |
| `internal_filter` | No | `13us` | Discard pulses shorter than this |
| `update_interval` | No | `60s` | — |
| `total` | No | — | Sub-sensor tracking cumulative pulse count |

**Converting to flow:**
```yaml
filters:
  - lambda: return x / K_FACTOR;  # K_FACTOR = pulses per liter (from sensor datasheet)
```

---

### Dallas Temperature Sensor (`sensor/dallas_temp`)

| Config Key | Required | Default | Notes |
|------------|----------|---------|-------|
| `address` | No* | — | Hardware address (preferred with multiple sensors) |
| `index` | No* | — | Zero-based order on bus |
| `resolution` | No | 12 | 9–12 bits |
| `update_interval` | No | `60s` | — |
| `one_wire_id` | No | — | Required only with multiple 1-Wire buses |

**Scanning for addresses:** Flash with `one_wire:` configured and check ESPHome logs — addresses printed on boot.

---

### GPIO Binary Sensor (`binary_sensor/gpio`)

| Config Key | Default | Notes |
|------------|---------|-------|
| `use_interrupt` | `true` | Hardware interrupt — 98% lower CPU vs polling |
| `interrupt_type` | `ANY` | `ANY`, `RISING`, or `FALLING` |

**Debounce filter** (float switches/reed contacts):
```yaml
filters:
  - delayed_on: 10ms
  - delayed_off: 10ms
```

---

### Sensor Base — Common Filters

| Filter | Purpose |
|--------|---------|
| `lambda` | Custom math transform — `x` is the input value |
| `calibrate_linear` | Map measured values to known-good values |
| `sliding_window_moving_average` | Smooth noisy signals (e.g., ESP32 ADC) |
| `median` | Remove outliers over a sliding window |
| `delta` | Only publish if change exceeds threshold |
| `throttle` | Limit publish frequency |
| `round` | Round to N decimal places |

**Accessing sensor values in automations:**
- `id(sensor_id).state` — current filtered value
- `id(sensor_id).raw_state` — pre-filter value
- `on_value_range` trigger — fire automations when value crosses a threshold

---

## Phase 2 — Needle Valve Stepper Config

*Future addition — no timeline set. See `reservoir_temp_mixing.md` for full context.*

Append the following blocks to the `tent-irrigation-controller` ESPHome config. Assign step/dir GPIOs to free pins at install time (⚠ **no plain GPIO is free** — GPIO5 and GPIO33 are taken; since 2026-10-23 strapping pin GPIO2 is free again (MAIN dropped), otherwise only GPIO0/12/15 remain, so this needs GPIO2, an I/O expander, or a pin freed first).

```yaml
# --- Phase 2: Needle valve stepper (hot/cold mixing) ---

stepper:
  - platform: a4988
    id: needle_valve_stepper
    step_pin: GPIOXX    # TBD — free GPIO, assign at install
    dir_pin: GPIOXX     # TBD — free GPIO, assign at install
    max_speed: 250 steps/s
    acceleration: 100 steps/s²

number:
  - platform: template
    id: needle_valve_position
    name: "Needle Valve Position"
    min_value: 0
    max_value: 1000     # calibrate full open→close range in steps at install
    step: 1
    optimistic: true
    set_action:
      - stepper.set_target:
          id: needle_valve_stepper
          target: !lambda return (int) x;
```

**Calibration (at install):**
1. Power on with stepper at known position (fully closed = 0)
2. Jog open slowly via `number.needle_valve_position` until fully open, note step count
3. Set `max_value` to that count
4. Mark physical "closed" position on coupler/bracket for re-homing after power loss

