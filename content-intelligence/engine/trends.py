"""Trend classification from Google's relative weekly index. Conservative on purpose."""
from statistics import mean, median, pstdev

LABELS = {
    "emerging": "Emerging: rising for weeks and above last year",
    "rising": "Rising recently, not yet above last year",
    "seasonal": "Seasonal: this rise happens at the same time each year",
    "spike": "Event spike: one or two weeks, not a sustained trend",
    "growing": "Evergreen and growing year on year",
    "evergreen": "Evergreen: steady interest all year",
    "stable": "Stable",
    "declining": "Declining",
    "insufficient": "Too few searches to judge a trend",
    "unknown": "Unknown: no usable data",
}
RISING = {"emerging", "rising"}


def classify(values, provisional=2):
    """values: weekly index, oldest first, without Google's 'partial' point.

    Compares the last 6 settled weeks with the 12 before them, with the same weeks last year,
    and with what those weeks usually do. Returns a dict with the class and every number used.
    """
    v = list(values)[:-provisional] if provisional else list(values)
    out = {"class": "unknown", "weeks": len(v)}
    if len(v) < 40:
        return out
    r26 = v[-26:]
    out["nonzero_26w"] = round(sum(x > 0 for x in r26) / 26, 2)
    if out["nonzero_26w"] < 0.7 or mean(r26) < 3:
        out["class"] = "insufficient"
        return out
    recent, prior = v[-6:], v[-18:-6]
    mr, mp = mean(recent), mean(prior)
    growth = mr / mp - 1 if mp else None
    noise = max(pstdev(prior), 1.0)
    z = (mr - mp) / (noise / 6 ** 0.5)
    above = sum(x > mp for x in recent)
    out.update(recent=round(mr, 1), prior=round(mp, 1), growth=None if growth is None else round(growth, 2), z=round(z, 1), weeks_above=above)
    yoy = None
    if len(v) >= 60:
        ly = mean(v[-58:-52])
        yoy = mr / ly - 1 if ly > 0 else None
        out["yoy"] = None if yoy is None else round(yoy, 2)
    yearly = None
    if len(v) >= 104:
        a, b = mean(v[-52:]), mean(v[-104:-52])
        yearly = a / b - 1 if b else None
        out["year_vs_previous"] = None if yearly is None else round(yearly, 2)
    usual = []
    for y in range(1, 5):                       # what the same six weeks did in earlier years
        o = 52 * y
        if len(v) >= o + 18:
            p = mean(v[-18 - o:-6 - o])
            if p > 0:
                usual.append(mean(v[-6 - o:len(v) - o]) / p - 1)
    if len(usual) >= 2:
        out["usual_change"] = round(median(usual), 2)
    if growth is None:
        return out
    med = median(r26)
    top = sorted(recent, reverse=True)
    if med > 0 and top[0] >= 2.2 * med and median(recent) < 1.35 * med:
        out["class"] = "spike"
    elif growth >= 0.2 and z >= 2 and above >= 4:
        if "usual_change" in out and out["usual_change"] >= 0.6 * growth and (yoy is None or yoy < 0.25):
            out["class"] = "seasonal"
        else:
            out["class"] = "emerging" if yoy is not None and yoy >= 0.1 else "rising"
    elif growth <= -0.2 and z <= -2 and above <= 2:
        out["class"] = "declining"
    elif len(v) >= 104 and sum(x > 0 for x in v[-104:]) / 104 >= 0.9:
        out["class"] = "growing" if yearly is not None and yearly >= 0.15 else "evergreen"
    else:
        out["class"] = "stable"
    return out


def explain(t):
    if t["class"] in ("unknown", "insufficient"):
        return LABELS[t["class"]]
    pct = lambda x: "n/a" if x is None else f"{x:+.0%}"  # noqa: E731
    s = f"{LABELS[t['class']]}. Last 6 settled weeks vs the 12 before: {pct(t.get('growth'))}; vs same weeks last year: {pct(t.get('yoy'))}"
    if "usual_change" in t:
        s += f"; usual change at this time of year: {pct(t['usual_change'])}"
    return s
