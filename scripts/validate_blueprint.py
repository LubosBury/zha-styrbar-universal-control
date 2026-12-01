"""Structural check of the STYRBAR blueprint (needs only PyYAML).

Usage: python scripts/validate_blueprint.py blueprints/automation/lubosbury/zha-styrbar-universal-control.yaml
"""
import sys

import yaml


class BlueprintLoader(yaml.SafeLoader):
    pass


def _construct_input(loader, node):
    return loader.construct_scalar(node)


BlueprintLoader.add_constructor("!input", _construct_input)


def flat_inputs(inputs):
    """Flatten collapsible input sections into one dict."""
    out = {}
    for key, value in inputs.items():
        if isinstance(value, dict) and "input" in value and "selector" not in value:
            out.update(flat_inputs(value["input"]))
        else:
            out[key] = value
    return out


def main(path):
    with open(path) as f:
        data = yaml.load(f, Loader=BlueprintLoader)

    bp = data["blueprint"]
    assert bp["domain"] == "automation", "domain must be automation"
    assert bp["name"], "blueprint must have a name"
    assert bp["source_url"].endswith(path.split("/")[-1]), "source_url must point at this file"

    inputs = flat_inputs(bp["input"])
    for name in (
        "remote",
        "target",
        "brightness_step",
        "min_brightness",
        "hold_interval",
        "max_hold_steps",
        "arrow_mode",
        "hue_step",
        "color_temp_step",
        "left_press_action",
        "right_press_action",
        "left_hold_action",
        "right_hold_action",
    ):
        assert name in inputs, f"missing '{name}' input"

    remote_filter = inputs["remote"]["selector"]["device"]["filter"][0]
    assert remote_filter["integration"] == "zha"
    assert remote_filter["manufacturer"] == "IKEA of Sweden"
    assert remote_filter["model"] == "Remote Control N2"

    target_selector = inputs["target"]["selector"]["entity"]
    assert set(target_selector["filter"][0]["domain"]) == {"light", "switch"}
    assert target_selector["multiple"] is True

    assert inputs["arrow_mode"]["default"] == "color", "arrows must change color by default"
    modes = {o["value"] for o in inputs["arrow_mode"]["selector"]["select"]["options"]}
    assert modes == {"color", "color_temp"}, f"unexpected arrow modes {modes}"

    for name in ("left_press_action", "right_press_action", "left_hold_action", "right_hold_action"):
        assert inputs[name]["default"] == [], f"'{name}' must default to an empty action"

    assert data["mode"] == "restart", "mode must be restart so release events stop hold loops"

    triggers = data["triggers"]
    assert len(triggers) == 1
    assert triggers[0]["trigger"] == "event"
    assert triggers[0]["event_type"] == "zha_event"

    actions = data["actions"]
    variables = actions[0]["variables"]
    for name in ("command", "cluster_id", "endpoint_id", "param1", "arrow", "light_targets"):
        assert name in variables, f"missing variable '{name}'"

    choose = actions[1]["choose"]
    assert len(choose) == 9, f"expected 9 choose branches, got {len(choose)}"
    text = [str(branch) for branch in choose]

    assert "'on'" in text[0] and "homeassistant.turn_on" in text[0]
    assert "'off'" in text[1] and "homeassistant.turn_off" in text[1]
    assert "move_with_on_off" in text[2] and "brightness_step_pct" in text[2]
    assert "'move'" in text[3] and "brightness_pct" in text[3] and "min_brightness" in text[3]
    for i, name in enumerate(("left_press_action", "right_press_action", "left_hold_action", "right_hold_action"), start=4):
        assert choose[i]["sequence"] == name, f"branch {i} must run the '{name}' input"
    assert "hs_color" in text[8] and "color_temp_kelvin" in text[8]

    print(f"OK: {path} is a structurally valid blueprint ({len(choose)} choose branches)")


if __name__ == "__main__":
    main(sys.argv[1])
