"""Independent read-only checks. Synthetic rows never change reviewed evidence."""

from pathlib import Path
from copy import deepcopy
from endpoint_controls_058 import synthetic
from endpoint_rules_058 import need
import mcu_io_060 as io
import shared_pclk_060 as model


def controls(package, receipt):
    package = Path(package)
    _, binding, trace = io.context(package, receipt)
    fake = synthetic(binding)
    log = {}

    def trial(label, change, expected, prior=None):
        row = deepcopy(fake)
        for field, value in change.items():
            if field == "mode":
                row["peers"]["USART1"]["mode"] = value
            elif value is None:
                row["bands"].pop(field)
            else:
                row["bands"][field]["interval"] = value
        result = model.check(binding, row)
        need(result["status"] == expected, label)
        if prior is not None:
            actual = io.decide(binding, [row], trace)["status"]
            need(actual == prior, "historical check " + label)
        log[label] = result["status"]

    trial("common", {}, "PASS", "PASS")
    trial(
        "disjoint_passes_each_rate",
        {"USART1/pclk_hz": [15990000, 16010000, 0], "USART1/brr": [139, 139, 0]},
        "FAIL",
        "PASS",
    )
    trial("missing", {"USART2/pclk_hz": None}, "UNKNOWN", "UNKNOWN")
    trial("other_clock", {"mode": "sysclk"}, "UNKNOWN")
    trial("undocumented_clock", {"mode": ""}, "UNKNOWN")
    trial("one_hz_gap", {"USART1/pclk_hz": [31979999, 31979999, 0]}, "FAIL", "PASS")
    trial(
        "error_closes_gap", {"USART1/pclk_hz": [31979999, 31979999, 1]}, "PASS", "PASS"
    )
    trial(
        "single_common_value",
        {"USART1/pclk_hz": [31980000, 31980000, 0]},
        "PASS",
        "PASS",
    )
    wrong = deepcopy(binding)
    wrong["identity"]["routes_sha256"] = "f" * 64
    try:
        model.check(wrong, fake)
    except ValueError as e:
        log["foreign_board"] = str(e)
    else:
        raise ValueError("foreign review")
    return dict(actual=model.audit(package, receipt), controls=log)
