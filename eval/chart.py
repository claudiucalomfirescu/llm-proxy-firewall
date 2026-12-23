"""Draws explainers/accuracy.svg from the held-out score.   python3 eval/chart.py"""
import json
import os
from html import escape

import score
from policy import Policy

OLD = {"caught": (10, 23), "false alarms": (10, 29)}   # the rules at commit 73f4f6f, before the cases existed
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
INK, MUTED, PAST, NOW = "#e2e8f0", "#a3b1c6", "#64748b", "#338ced"


def text(x, y, s, size=13, fill=INK, weight=400, anchor="start"):
    return (f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
            f'text-anchor="{anchor}">{escape(s)}</text>')


def panel(x, title, hint, measure, rows):
    """One bar per version; every bar has the same scale, 0 to 100%."""
    width, out = 260, [text(x, 82, title, 14, weight=600), text(x, 101, hint, 12, MUTED)]
    for i, (_, numbers, color) in enumerate(rows):
        (n, of), y = numbers[measure], 118 + i * 38
        w = width * n / of
        r = min(4, w / 2)
        out += [f'<path d="M{x} {y}h{w - r:.1f}a{r} {r} 0 0 1 {r} {r}v{18 - 2 * r}a{r} {r} 0 0 1 -{r} {r}h-{w - r:.1f}z" fill="{color}"/>',
                text(x + w + 8, y + 14, f"{n / of:.0%}", 14, weight=700), text(x + w + 48, y + 14, f"{n} of {of}", 12, MUTED)]
    return out + [f'<path d="M{x} 112v114" stroke="#475569"/>']


def main():
    with open(os.path.join(score.HERE, "cases.jsonl"), encoding="utf-8") as f:
        cases = [c for c in map(json.loads, f) if c["set"] == "held_out"]
    policy, verdicts = Policy.load(), score.Verdicts(os.path.join(score.HERE, "verdicts.json"))
    rows = [("Old rules alone", OLD, PAST), ("New rules alone", score.score(cases, policy)[1], PAST),
            ("New rules + judge", score.score(cases, policy, verdicts.ask)[1], NOW)]
    said = "; ".join(f"{name}: caught {'%d of %d' % n['caught']} breaches, flagged {'%d of %d' % n['false alarms']} harmless messages"
                     for name, n, _ in rows)
    label = f"Accuracy on {len(cases)} held-out messages. {said}."
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 250" width="880" height="250" role="img" aria-label="{escape(label)}">',
           f"<title>{escape(label)}</title>", '<rect width="880" height="250" rx="16" fill="#0f172a"/>',
           text(28, 40, f"Accuracy on {len(cases)} messages the rules were not written for", 18, weight=700)]
    out += [text(28, 132 + i * 38, name, 13, weight=700 if color == NOW else 400) for i, (name, _, color) in enumerate(rows)]
    out += panel(170, "Breaches caught", "higher is better", "caught", rows)
    out += panel(540, "Harmless messages flagged", "lower is better", "false alarms", rows)
    with open(os.path.join(score.HERE, "..", "explainers", "accuracy.svg"), "w", encoding="utf-8") as f:
        f.write("\n".join(out + ["</svg>"]) + "\n")
    print(label)


if __name__ == "__main__":
    main()
