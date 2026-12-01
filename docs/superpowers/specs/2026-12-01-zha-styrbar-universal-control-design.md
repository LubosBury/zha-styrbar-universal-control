# zha-styrbar-universal-control — design

## Goal

One blueprint that lets an IKEA STYRBAR remote (ZHA, model `Remote Control N2`) control any
light in Home Assistant, with the same structure as `zha-tradfri-onof-universal`: one
`zha_event` trigger, a `variables` step that decodes the event, and a `choose` with one
branch per button action.

## Button mapping

| Button | Press | Hold (until release) |
|---|---|---|
| Top (I) | `homeassistant.turn_on` on all targets | lights: `brightness_step_pct` +step per interval; switches: turn on once |
| Bottom (O) | `homeassistant.turn_off` on all targets | lights: per-light `brightness_pct` = max(min, current − step) |
| Left | color bulbs: hue −step°; white-only bulbs: −step K (warmer) | repeat |
| Right | color bulbs: hue +step°; white-only bulbs: +step K (cooler) | repeat |

An `arrow_mode` input (default `color`) switches the arrows to `color_temp`, where every
CT-capable bulb, color bulbs included, gets warmer / cooler. Arrow press/hold can each be
overridden by a custom action input (runs once instead of the color change).

## Decisions

- **Targets**: `light` + `switch`, like the TRÅDFRI blueprint. Brightness/CT only apply to the
  light subset, instead of requiring *all* targets to be lights.
- **Hold loops end on release** via `mode: restart`: every remote event restarts the
  automation, which cancels the loop. A `max_hold_steps` limit and a "limit reached" check
  stop the loop if the release is lost.
- **Dimming never turns a light off**: `brightness_step_pct` going to 0 switches a light off,
  so dimming sets an explicit `brightness_pct` per light clamped to `min_brightness`.
  The stop check compares rounded percentages, since 1 % maps to brightness 3/255 = 1.18 %.
- **Color temperature** has no step parameter in `light.turn_on`, so the new Kelvin value is
  computed per light from `color_temp_kelvin` and clamped to its own min/max. Lights that are
  off or lack CT support are skipped; a light in a color mode (no current CT) starts from the
  middle of its range.
- **Color (default arrow mode)**: a bulb counts as color-capable if its
  `supported_color_modes` contains `hs`, `xy`, `rgb`, `rgbw` or `rgbww`. The new hue is
  `(current hue ± step) mod 360`, sent as `hs_color`. Saturation is kept, except when the bulb
  is in `color_temp` mode or below 30 % saturation, where it is set to 100 % — otherwise a white
  bulb would "change color" invisibly. Bulbs that are not color-capable fall back to the color
  temperature step, so the arrows do something on every tunable bulb.
- **Arrow detection** reads `params.param1`, falling back to `args[0]`, so it works with old
  and new ZHA event payloads.
- **Release events** differ between quirk versions (`move_up_release` / `move_down_release`
  vs `stop` / `stop_with_on_off`); none needs a branch, the restart handles all of them.
- Modern syntax (`triggers:` / `actions:` / `action:`) and collapsible input sections, so
  `min_version` is 2024.10.

## Verification

- `scripts/validate_blueprint.py`: structural check with PyYAML.
- `scripts/simulate_in_home_assistant.py`: boots a real Home Assistant core, loads the
  blueprint, fires the zha_event payloads from the zha-quirks STYRBAR quirk and asserts the
  resulting service calls (22 scenarios, covering both arrow modes).
