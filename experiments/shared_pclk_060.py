"""Necessary agreement for simultaneous F072 USARTs *explicitly* clocked by PCLK.
RM0091 Rev 10 §6.4.13 pp.132-133. No reset default or installed clock inferred.
"""

from pathlib import Path
from endpoint_rules_058 import band, need
import mcu_io_060 as io

MODE = "pclk_8n1_over16_majority_no_wakeup"
SOURCE = "https://www.st.com/web/en/resource/technical/document/reference_manual/DM00031936.pdf#page=133"


def check(binding, row):
    data = dict(
        status="UNKNOWN",
        source=SOURCE,
        locator="RM0091 Rev 10 §6.4.13 RCC_CFGR3 p.133",
        scope="Only if both F072 USARTs declare PCLK under a single simultaneous review. Interval overlap does not prove actual clock selection or physical frequency.",
    )
    units = ("USART1", "USART2")
    if row is None:
        return dict(data, reason="missing_joint_row")
    if binding["controller"] != "STM32F072C8T6" or any(
        unit not in binding["ports"] for unit in units
    ):
        return dict(data, reason="unsupported_clock_tree")
    if any(row.get("peers", {}).get(u, {}).get("mode") != MODE for u in units):
        return dict(data, reason="no_common_pclk_declaration")
    need(io.base.reviewed([row], binding) is not None, "different clock binding")
    ranges = {}
    for unit in units:
        item = row["bands"].get(unit + "/pclk_hz")
        if item is None:
            return dict(data, reason="missing_clock_interval")
        ranges[unit] = band(item["interval"])
    lo = max(x[0] for x in ranges.values())
    hi = min(x[1] for x in ranges.values())
    return dict(
        data,
        status="FAIL" if lo > hi or hi <= 0 else "PASS",
        mode=MODE,
        intervals_hz={u: list(map(float, r)) for u, r in ranges.items()},
        signed_overlap_hz=float(hi - lo),
    )


def audit(package, receipt):
    book, binding, _ = io.context(Path(package), receipt)
    row = io.base.reviewed(book["reviewed"], binding)
    return dict(
        check(binding, row),
        identity=binding["identity"],
        authority_sha256=book["sources"]["rmf0"]["sha256"],
        review_sha256=io.base.replay.checksum(row) if row else None,
        method_sha256=io.base.sha(Path(__file__)),
    )
