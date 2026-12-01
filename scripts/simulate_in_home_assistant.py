"""Run the blueprint inside a real Home Assistant core and simulate STYRBAR events.

Boots Home Assistant from a temporary config dir, creates one automation from the
blueprint, replaces the light/homeassistant services with recorders that update
fake light states, then fires the zha_event payloads a STYRBAR sends (as defined
by the zha-quirks "Remote Control N2" quirk) and checks what got called.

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

DEV = "styrbar_device_id"
HOLD_MS = 100
MAX_STEPS = 12

calls: list[tuple[str, list[str], dict]] = []


def ct_light(bri, ct):
    return {
        "brightness": bri,
        "supported_color_modes": ["color_temp"],
        "min_color_temp_kelvin": 2200,
        "max_color_temp_kelvin": 4000,
        "color_temp_kelvin": ct,
    }


def dim_light(bri):
    return {"brightness": bri, "supported_color_modes": ["brightness"]}


async def boot(blueprint: Path):
    from homeassistant import bootstrap
    from homeassistant.runner import RuntimeConfig

    cfg = Path(tempfile.mkdtemp())
    dst = cfg / "blueprints/automation/lubosbury"
    dst.mkdir(parents=True)
    shutil.copy(blueprint, dst / blueprint.name)

    inputs = {
        "remote": DEV,
        "target": ["light.a", "light.b", "switch.s"],
        "hold_interval": HOLD_MS,
        "max_hold_steps": MAX_STEPS,
        "left_hold_action": [
            {"action": "homeassistant.turn_on", "target": {"entity_id": "switch.custom"}}
        ],
    }
    automation = [
        {
            "id": "styrbar",
            "alias": "styrbar",
            "use_blueprint": {"path": f"lubosbury/{blueprint.name}", "input": inputs},
        }
    ]
    (cfg / "configuration.yaml").write_text(
        "homeassistant:\n  name: test\n  latitude: 0\n  longitude: 0\n"
        "  elevation: 0\n  unit_system: metric\n  time_zone: UTC\n"
        f"automation: {json.dumps(automation)}\n"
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
    st = hass.states.get("automation.styrbar")
    assert st is not None and st.state == "on", f"automation did not load: {st}"

    def reset(a_bri=128, b_bri=128, a_ct=3000, a_on=True):
        calls.clear()
        hass.states.async_set("light.a", "on" if a_on else "off", ct_light(a_bri, a_ct))
        hass.states.async_set("light.b", "on", dim_light(b_bri))

    async def fire(command, cluster, args=(), params=None, wait=0.2):
        hass.bus.async_fire(
            "zha_event",
            {
                "device_ieee": "00:00:00:00:00:00:00:01",
                "unique_id": "00:00:00:00:00:00:00:01:1:0x0006",
                "device_id": DEV,
                "endpoint_id": 1,
                "cluster_id": cluster,
                "command": command,
                "args": list(args),
                "params": params if params is not None else {},
            },
        )
        await asyncio.sleep(wait)

    def bri(entity):
        return hass.states.get(entity).attributes["brightness"]

    failures = []

    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if not cond else ""))
        if not cond:
            failures.append(name)

    targets = ["light.a", "light.b", "switch.s"]

    reset()
    await fire("on", 6)
    check("top press turns everything on", calls == [("homeassistant.turn_on", targets, {})], calls)

    reset()
    await fire("off", 6)
    check("bottom press turns everything off", calls == [("homeassistant.turn_off", targets, {})], calls)

    reset(a_bri=26, b_bri=26)
    await fire("move_with_on_off", 8, [0, 83], {"move_mode": 0, "rate": 83}, wait=0.45)
    await fire("move_up_release", 8, wait=0.3)
    steps = [c for c in calls if c[0] == "light.turn_on"]
    check("top hold turns switches on", calls[0] == ("homeassistant.turn_on", ["switch.s"], {}), calls[:1])
    check("top hold brightens lights in steps", 2 <= len(steps) <= 6 and all(c[2]["brightness_step_pct"] == 10 for c in steps), steps)
    check("release stops brightening", bri("light.a") < 255, bri("light.a"))

    reset(a_bri=230, b_bri=230)
    await fire("move_with_on_off", 8, [0, 83], {"move_mode": 0, "rate": 83}, wait=1.0)
    check("brightening stops at 100%", len([c for c in calls if c[0] == "light.turn_on"]) == 1, calls)

    reset(a_bri=77, b_bri=40)
    await fire("move", 8, [1, 83], {"move_mode": 1, "rate": 83}, wait=2.0)
    check("bottom hold dims and stops at minimum", len(calls) <= 6 and calls[-1][2]["brightness_pct"] == 1, calls)
    check("dimming never turns lights off", hass.states.get("light.a").state == "on" and hass.states.get("light.b").state == "on")

    reset(a_ct=3000)
    await fire("press", 5, [257, 13, 0], {"param1": 257, "param2": 13, "param3": 0})
    check("left press = warmer, only CT-capable lights", calls == [("light.turn_on", ["light.a"], {"color_temp_kelvin": 2750, "transition": HOLD_MS / 1000})], calls)

    reset(a_ct=3900)
    await fire("press", 5, [256, 13, 0], {"param1": 256, "param2": 13, "param3": 0})
    check("right press = cooler, clamped to max", calls and calls[0][2]["color_temp_kelvin"] == 4000, calls)

    reset(a_ct=3000)
    await fire("release", 5, [0], {"param1": 0}, wait=0.05)
    await fire("hold", 5, [3328, 0], {"param1": 3328, "param2": 0}, wait=0.35)
    await fire("release", 5, [9], {"param1": 9}, wait=0.3)
    cts = [c[2]["color_temp_kelvin"] for c in calls]
    check("right hold keeps getting cooler until release", len(cts) >= 2 and cts == sorted(cts) and len(cts) < MAX_STEPS, cts)

    reset()
    await fire("hold", 5, [3329, 0], {"param1": 3329, "param2": 0})
    check("custom left hold action overrides default", calls == [("homeassistant.turn_on", ["switch.custom"], {})], calls)

    reset(a_ct=3000)
    await fire("press", 5, [257, 13, 0], params={})
    check("arrow detection works from args only", len(calls) == 1 and calls[0][2]["color_temp_kelvin"] == 2750, calls)

    reset(a_ct=3000, a_on=False)
    await fire("press", 5, [256, 13, 0], {"param1": 256, "param2": 13, "param3": 0})
    check("arrows leave lights that are off alone", calls == [], calls)

    reset()
    await fire("on", 6, wait=0.0)
    hass.bus.async_fire("zha_event", {"device_id": "other", "endpoint_id": 1, "cluster_id": 6, "command": "off", "args": [], "params": {}})
    await asyncio.sleep(0.2)
    check("events from other devices are ignored", all(c[0] != "homeassistant.turn_off" for c in calls), calls)

    await hass.async_stop()
    print(f"\n{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    sys.exit(asyncio.run(run(Path(sys.argv[1]).resolve())))
