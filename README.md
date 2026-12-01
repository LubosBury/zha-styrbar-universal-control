# zha-styrbar-universal-control

A Home Assistant blueprint that lets an **IKEA STYRBAR** 4-button remote (E2001 / E2002)
connected via ZHA control **any `light`** in Home Assistant — single bulbs, light groups,
ZHA, Hue, Wi-Fi, whatever — plus optional `switch` entities for plain on/off.

Sister project of [zha-tradfri-onof-universal](https://github.com/LubosBury/zha-tradfri-onof-universal)
(the same idea for the 2-button TRÅDFRI on/off switch).

## Behavior

| Button | Press | Hold |
|---|---|---|
| **Top (I)** | Turn target(s) on | Brighten lights step by step until released (switches just turn on) |
| **Bottom (O)** | Turn target(s) off | Dim lights step by step until released — stops at the minimum, never turns a light off |
| **Left arrow** | Change color one step back around the color wheel | Keep cycling colors until released |
| **Right arrow** | Change color one step forward around the color wheel | Keep cycling colors until released |

- Brightness and color only affect the **lights** in the selection; switches only follow on/off.
- **Arrows on different bulbs** (default "Color" mode):
  - color bulbs (RGB / hue) move around the color wheel by the color step (default 30°);
    a bulb that is currently white jumps to full saturation so the change is visible,
    a colored bulb keeps its saturation;
  - white-only bulbs (tunable white) get warmer (left) / cooler (right) instead;
  - dimmable-only bulbs and bulbs that are **off** are left alone.
- Prefer warm/cool white on the arrows? Set **Arrow function** to *Color temperature* and all
  bulbs get warmer (left) / cooler (right), including color bulbs.
- Each light is adjusted from its own current value and clamped to its own range (min/max
  brightness, min/max Kelvin).
- Holding stops when you release the button, when the light hits its limit, or after a
  configurable number of steps (safety net in case the release event gets lost).

### Custom arrow actions

Each arrow event (left press, right press, left hold, right hold) can be replaced with your own
action — e.g. switch scenes, control a media player, or toggle another device. If a custom action
is set, it runs **instead of** the color change. A custom hold action runs once per hold.

### Settings

| Setting | Default | |
|---|---|---|
| Brightness step | 10 % | Change per step while top/bottom is held |
| Minimum brightness | 1 % | Dimming stops here |
| Hold step interval | 400 ms | Time between steps while held; also used as transition |
| Maximum steps per hold | 20 | Safety limit per hold |
| Arrow function | Color | *Color* (hue) or *Color temperature* (warm / cool white) |
| Color step | 30° | Hue change per arrow press / hold step (12 steps = full color wheel) |
| Color temperature step | 250 K | Kelvin change per arrow step (color-temperature mode and white-only bulbs) |

## Install

### One-click import

[![Open your Home Assistant instance and show the blueprint import dialog with this blueprint pre-filled.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FLubosBury%2Fzha-styrbar-universal-control%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Flubosbury%2Fzha-styrbar-universal-control.yaml)

### Manual

1. Copy [`blueprints/automation/lubosbury/zha-styrbar-universal-control.yaml`](blueprints/automation/lubosbury/zha-styrbar-universal-control.yaml)
   into your Home Assistant config under
   `config/blueprints/automation/lubosbury/zha-styrbar-universal-control.yaml`.
2. In Home Assistant, go to **Settings → Automations & Scenes → Blueprints** and reload,
   or restart Home Assistant.
3. Create a new automation from the **"ZHA - IKEA STYRBAR remote (universal: lights &
   switches)"** blueprint, pick your remote and the lights (and/or switches) to control.

One remote can drive several automations, and one automation can drive many lights.

## Requirements

- Home Assistant **2024.10** or newer with the [ZHA integration](https://www.home-assistant.io/integrations/zha/).
- An IKEA STYRBAR remote paired via ZHA (shows up as model `Remote Control N2`).

## How it works

The blueprint listens to `zha_event`s from the remote, as defined by the
[zha-quirks STYRBAR quirk](https://github.com/zigpy/zha-device-handlers/blob/dev/zhaquirks/ikea/fourbtnremote.py):

| Event | Cluster | Command | Args |
|---|---|---|---|
| Top press | 6 (On/Off) | `on` | |
| Bottom press | 6 (On/Off) | `off` | |
| Top hold | 8 (Level) | `move_with_on_off` | move_mode 0 |
| Bottom hold | 8 (Level) | `move` | move_mode 1 |
| Top/bottom release | 8 (Level) | `move_up_release` / `move_down_release` (older ZHA: `stop` / `stop_with_on_off`) | |
| Left press | 5 (Scenes) | `press` | 257, 13, 0 |
| Right press | 5 (Scenes) | `press` | 256, 13, 0 |
| Left hold | 5 (Scenes) | `hold` | 3329, 0 |
| Right hold | 5 (Scenes) | `hold` | 3328, 0 |
| Arrow release | 5 (Scenes) | `release` | hold duration |

The automation runs in `restart` mode: any new event from the remote (including the release /
stop events) cancels a running hold loop, so the loop ends exactly when you let go.

## Troubleshooting

- **Holding an arrow also turns the lights on**: the STYRBAR firmware sends a stray `on` at the
  start of an arrow hold. Current ZHA versions drop it; update Home Assistant if you see this.
- **Arrows do nothing**: the light must be on and support color (`hs`, `xy` or `rgb*` in its
  `supported_color_modes`) or color temperature (`min_color_temp_kelvin` /
  `max_color_temp_kelvin` attributes). Plain dimmable bulbs have neither — assign custom arrow
  actions for those.
- **Remote not in the device picker**: check under **Settings → Devices** that the remote's
  model is `Remote Control N2` and the manufacturer `IKEA of Sweden`.

## Development

```bash
# Structural check (PyYAML only)
python scripts/validate_blueprint.py blueprints/automation/lubosbury/zha-styrbar-universal-control.yaml

# End-to-end: boots a real Home Assistant core, fires STYRBAR events, checks service calls
uv venv -p 3.14 .venv-ha
VIRTUAL_ENV=.venv-ha uv pip install homeassistant home-assistant-frontend numpy
.venv-ha/bin/python scripts/simulate_in_home_assistant.py blueprints/automation/lubosbury/zha-styrbar-universal-control.yaml
```

## License

MIT — see [LICENSE](LICENSE).
