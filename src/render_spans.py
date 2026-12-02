"""Section time spans from the voice-over timeline (shared by render.py and visuals.py)."""


def section_spans(timeline: list[dict], total: float) -> list[tuple[str, float, float]]:
    order, starts = [], {}
    for seg in timeline:
        if seg["section"] not in starts:
            order.append(seg["section"])
            starts[seg["section"]] = seg["start"]
    spans = []
    for i, name in enumerate(order):
        a = 0.0 if i == 0 else starts[name] - 0.15
        b = total if i == len(order) - 1 else starts[order[i + 1]] - 0.15
        spans.append((name, max(0.0, a), b))
    return spans
