import math


def decorate_breakdown(entries, *, chart="donut"):
    """Add deterministic presentation fields to bounded aggregate entries."""

    entries = [dict(entry) for entry in entries]
    total = sum(entry["total"] for entry in entries)
    circumference = 2 * math.pi * 43
    offset = 0.0
    angle = -90.0

    for index, entry in enumerate(entries):
        entry["color_class"] = f"analytics-color-{index % 8 + 1}"
        entry["percentage"] = round(entry["total"] * 100 / total, 1) if total else 0
        if chart == "donut":
            length = circumference * entry["total"] / total if total else 0
            entry["dasharray"] = f"{length:.2f} {circumference - length:.2f}"
            entry["dashoffset"] = f"{-offset:.2f}"
            offset += length
        elif total:
            if entry["total"] == total:
                entry["path"] = "M 50 2 A 48 48 0 1 1 50 98 A 48 48 0 1 1 50 2 Z"
            else:
                next_angle = angle + 360 * entry["total"] / total
                start_x = 50 + 48 * math.cos(math.radians(angle))
                start_y = 50 + 48 * math.sin(math.radians(angle))
                end_x = 50 + 48 * math.cos(math.radians(next_angle))
                end_y = 50 + 48 * math.sin(math.radians(next_angle))
                large_arc = 1 if next_angle - angle > 180 else 0
                entry["path"] = (
                    f"M 50 50 L {start_x:.2f} {start_y:.2f} "
                    f"A 48 48 0 {large_arc} 1 {end_x:.2f} {end_y:.2f} Z"
                )
                angle = next_angle

    return {"total": total, "items": entries}


def line_points(values):
    if not values:
        return ""
    max_value = max(values) or 1
    last_index = max(len(values) - 1, 1)
    return " ".join(
        f"{round(index * 1000 / last_index)},"
        f"{100 - round(value * 90 / max_value)}"
        for index, value in enumerate(values)
    )


def area_points(values):
    if not values:
        return ""
    return f"0,100 {line_points(values)} 1000,100"
