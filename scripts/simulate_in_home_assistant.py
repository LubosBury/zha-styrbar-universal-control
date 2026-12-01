"""Run the blueprint inside a real Home Assistant core and simulate STYRBAR events.

Boots Home Assistant from a temporary config dir, creates two automations from the
blueprint (arrows in "color" mode and in "color_temp" mode, each bound to its own
fake remote), replaces the light/homeassistant services with recorders that update
fake light states, then fires the zha_event payloads a STYRBAR sends (as defined
by the zha-quirks "Remote Control N2" quirk) and checks what got called.

Fake lights:
  light.a  white-only, color temperature 2200-4000 K
  light.b  brightness only
  light.c  full color (hs + color temperature)

Setup (once):
    uv venv -p 3.14 .venv-ha
    VIRTUAL_ENV=.venv-ha uv pip install homeassistant home-assistant-frontend numpy
Run:
    .venv-ha/bin/python scripts/simulate_in_home_assistant.py \
        blueprints/automation/lubosbury/zha-styrbar-universal-control.yaml
"""
import asyncio
import json
import logging
import shutil
import sys
import tempfile
from pathlib import Path

DEV = "styrbar_color"
DEV_CT = "styrbar_color_temp"
HOLD_MS = 100
MAX_STEPS = 12
TARGETS = ["light.a", "light.b", "light.c", "switch.s"]
T = HOLD_MS / 1000

calls: list[tuple[str, list[str], dict]] = []


def ct_light(bri, ct):
    return {
        "brightness": bri,
        "supported_color_modes": ["color_temp"],
        "color_mode": "color_temp",
        "min_color_temp_kelvin": 2200,
        "max_color_temp_kelvin": 4000,
        "color_temp_kelvin": ct,
    }


def dim_light(bri):
    return {"brightness": bri, "supported_color_modes": ["brightness"], "color_mode": "brightness"}


def color_light(bri, hs=(100, 80), ct=None):
    return {
        "brightness": bri,
        "supported_color_modes": ["color_temp", "hs"],
        "color_mode": "color_temp" if ct else "hs",
        "min_color_temp_kelvin": 2000,
        "max_color_temp_kelvin": 6500,
        "color_temp_kelvin": ct,
        # HA reports hs_color in color_temp mode too (a near-white hue/saturation)
        "hs_color": [30.0, 15.0] if ct else list(hs),
    }


async def boot(blueprint: Path):
    from homeassistant import bootstrap
    from homeassistant.runner import RuntimeConfig

    cfg = Path(tempfile.mkdtemp())
    dst = cfg / "blueprints/automation/lubosbury"
    dst.mkdir(parents=True)
    shutil.copy(blueprint, dst / blueprint.name)

    def automation(auto_id, remote, extra):
        inputs = {
            "remote": remote,
            "target": TARGETS,
            "hold_interval": HOLD_MS,
            "max_hold_steps": MAX_STEPS,
            **extra,
        }
        return {
            "id": auto_id,
            "alias": auto_id,
            "use_blueprint": {"path": f"lubosbury/{blueprint.name}", "input": inputs},
        }

    automations = [
        # arrow_mode left at its default ("color")
        automation(
            "styrbar_color",
            DEV,
            {
                "left_hold_action": [
                    {"action": "homeassistant.turn_on", "target": {"entity_id": "switch.custom"}}
                ]
            },
        ),
        automation("styrbar_color_temp", DEV_CT, {"arrow_mode": "color_temp"}),
    ]
    (cfg / "configuration.yaml").write_text(
        "homeassistant:\n  name: test\n  latitude: 0\n  longitude: 0\n"
        "  elevation: 0\n  unit_system: metric\n  time_zone: UTC\n"
        f"automation: {json.dumps(automations)}\n"
    )
    hass = await bootstrap.async_setup_hass(RuntimeConfig(config_dir=str(cfg), skip_pip=True))
    assert hass is not None, "Home Assistant failed to boot"
    await hass.async_start()
    return hass


def install_fake_services(hass):
    async def light_turn_on(call):
        ids = call.data["entity_id"]
        ids = [ids] if isinstance(ids, str) else list(ids)
        data = {k: v for k, v in call.data.items() if k != "entity_id"}
        calls.append(("light.turn_on", sorted(ids), data))
        for e in ids:
            st = hass.states.get(e)
            attrs = dict(st.attributes)
            bri = (attrs.get("brightness") or 0) if st.state == "on" else 0
            if "brightness_step_pct" in data:
                bri = max(0, min(255, round(bri + data["brightness_step_pct"] * 255 / 100)))
            elif "brightness_pct" in data:
                bri = round(data["brightness_pct"] * 255 / 100)
            elif st.state == "off":
                bri = 255
            attrs["brightness"] = bri
            if "color_temp_kelvin" in data:
                attrs["color_temp_kelvin"] = data["color_temp_kelvin"]
                attrs["color_mode"] = "color_temp"
            if "hs_color" in data:
                attrs["hs_color"] = list(data["hs_color"])
                attrs["color_mode"] = "hs"
                attrs["color_temp_kelvin"] = None
            hass.states.async_set(e, "on" if bri > 0 else "off", attrs)

    async def ha_turn(call):
        ids = call.data["entity_id"]
        ids = [ids] if isinstance(ids, str) else list(ids)
        calls.append((f"homeassistant.{call.service}", sorted(ids), {}))

    hass.services.async_register("light", "turn_on", light_turn_on)
    hass.services.async_register("homeassistant", "turn_on", ha_turn)
    hass.services.async_register("homeassistant", "turn_off", ha_turn)


async def run(blueprint: Path) -> int:
    hass = await boot(blueprint)
    install_fake_services(hass)
    for auto in ("automation.styrbar_color", "automation.styrbar_color_temp"):
        st = hass.states.get(auto)
        assert st is not None and st.state == "on", f"{auto} did not load: {st}"

    def reset(a_bri=128, b_bri=128, c_bri=128, a_ct=3000, a_on=True, c_hs=(100, 80), c_ct=None):
        calls.clear()
        hass.states.async_set("light.a", "on" if a_on else "off", ct_light(a_bri, a_ct))
        hass.states.async_set("light.b", "on", dim_light(b_bri))
        hass.states.async_set("light.c", "on", color_light(c_bri, c_hs, c_ct))

    async def fire(command, cluster, args=(), params=None, wait=0.2, dev=DEV):
        hass.bus.async_fire(
            "zha_event",
            {
                "device_ieee": "00:00:00:00:00:00:00:01",
                "unique_id": "00:00:00:00:00:00:00:01:1:0x0006",
                "device_id": dev,
                "endpoint_id": 1,
                "cluster_id": cluster,
                "command": command,
                "args": list(args),
                "params": params if params is not None else {},
            },
        )
        await asyncio.sleep(wait)

    def attr(entity, name):
        return hass.states.get(entity).attributes[name]

    def for_entity(entity):
        return [c[2] for c in calls if c[1] == [entity]]

    left_press = ("press", 5, [257, 13, 0], {"param1": 257, "param2": 13, "param3": 0})
    right_press = ("press", 5, [256, 13, 0], {"param1": 256, "param2": 13, "param3": 0})

    failures = []

    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if not cond else ""))
        if not cond:
            failures.append(name)

    # ---------- top / bottom ----------
    reset()
    await fire("on", 6)
    check("top press turns everything on", calls == [("homeassistant.turn_on", TARGETS, {})], calls)

    reset()
    await fire("off", 6)
    check("bottom press turns everything off", calls == [("homeassistant.turn_off", TARGETS, {})], calls)

    reset(a_bri=26, b_bri=26, c_bri=26)
    await fire("move_with_on_off", 8, [0, 83], {"move_mode": 0, "rate": 83}, wait=0.45)
    await fire("move_up_release", 8, wait=0.3)
    steps = [c for c in calls if c[0] == "light.turn_on"]
    check("top hold turns switches on", calls[0] == ("homeassistant.turn_on", ["switch.s"], {}), calls[:1])
    check("top hold brightens lights in steps", 2 <= len(steps) <= 6 and all(c[2]["brightness_step_pct"] == 10 for c in steps), steps)
    check("release stops brightening", attr("light.a", "brightness") < 255, attr("light.a", "brightness"))

    reset(a_bri=230, b_bri=230, c_bri=230)
    await fire("move_with_on_off", 8, [0, 83], {"move_mode": 0, "rate": 83}, wait=1.0)
    check("brightening stops at 100%", len([c for c in calls if c[0] == "light.turn_on"]) == 1, calls)

    reset(a_bri=77, b_bri=40, c_bri=60)
    await fire("move", 8, [1, 83], {"move_mode": 1, "rate": 83}, wait=2.0)
    final = [attr(e, "brightness") for e in ("light.a", "light.b", "light.c")]
    check("bottom hold dims to minimum and stops", final == [3, 3, 3] and len(calls) <= 9, (final, len(calls)))
    check("dimming never turns lights off", all(hass.states.get(e).state == "on" for e in ("light.a", "light.b", "light.c")))

    # ---------- arrows, default "color" mode ----------
    reset(a_ct=3000, c_hs=(100, 80))
    await fire(*left_press)
    check("left press: color light hue -30, saturation kept", for_entity("light.c") == [{"hs_color": [70, 80], "transition": T}], calls)
    check("left press: white-only light gets warmer", for_entity("light.a") == [{"color_temp_kelvin": 2750, "transition": T}], calls)
    check("left press: brightness-only light untouched", for_entity("light.b") == [], calls)

    reset(c_hs=(350, 90))
    await fire(*right_press)
    check("right press: hue wraps past 360", for_entity("light.c") == [{"hs_color": [20, 90], "transition": T}], calls)

    reset(c_hs=(10, 90))
    await fire(*left_press)
    check("left press: hue wraps below 0", for_entity("light.c") == [{"hs_color": [340, 90], "transition": T}], calls)

    reset(c_ct=2700)
    await fire(*right_press)
    check("color light in white mode jumps to full saturation", for_entity("light.c") == [{"hs_color": [60, 100], "transition": T}], calls)

    reset(a_ct=3900)
    await fire(*right_press)
    check("white-only light clamped to its max", for_entity("light.a") == [{"color_temp_kelvin": 4000, "transition": T}], calls)

    reset(c_hs=(0, 100))
    await fire("release", 5, [0], {"param1": 0}, wait=0.05)
    await fire("hold", 5, [3328, 0], {"param1": 3328, "param2": 0}, wait=0.35)
    await fire("release", 5, [9], {"param1": 9}, wait=0.3)
    hues = [d["hs_color"][0] for d in for_entity("light.c")]
    check("right hold keeps cycling colors until release", len(hues) >= 2 and hues == sorted(hues) and len(hues) < MAX_STEPS, hues)

    reset()
    await fire("hold", 5, [3329, 0], {"param1": 3329, "param2": 0})
    check("custom left hold action overrides default", calls == [("homeassistant.turn_on", ["switch.custom"], {})], calls)

    reset(c_hs=(100, 80))
    await fire("press", 5, [257, 13, 0], params={})
    check("arrow detection works from args only", for_entity("light.c") == [{"hs_color": [70, 80], "transition": T}], calls)

    reset(a_on=False)
    hass.states.async_set("light.c", "off", {"supported_color_modes": ["color_temp", "hs"]})
    await fire(*right_press)
    check("arrows leave lights that are off alone", calls == [], calls)

    # ---------- arrows, "color_temp" mode ----------
    reset(a_ct=3000, c_hs=(100, 80))
    await fire(*left_press, dev=DEV_CT)
    check("color_temp mode: color light gets warmer, no hue change",
          for_entity("light.c") == [{"color_temp_kelvin": 4000, "transition": T}], calls)
    check("color_temp mode: white-only light gets warmer",
          for_entity("light.a") == [{"color_temp_kelvin": 2750, "transition": T}], calls)

    # ---------- isolation ----------
    reset()
    hass.bus.async_fire("zha_event", {"device_id": "other", "endpoint_id": 1, "cluster_id": 6, "command": "off", "args": [], "params": {}})
    await asyncio.sleep(0.2)
    check("events from other devices are ignored", calls == [], calls)

    await hass.async_stop()
    print(f"\n{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    sys.exit(asyncio.run(run(Path(sys.argv[1]).resolve())))
