"""Effects-layer simulation: the REAL planner (pipeline.plan_weapon / choose_classes), stat roller
(pipeline.roll_attributes) and effects roll (effects.roll, called the way make_weapon calls it) night after
night from the real catalogue history - no models, icons or state writes. Reports how many weapons get an
effect, the per-effect / per-item-class distribution, how often one effect repeats inside 7 days, and that every
effect sits on an item class it applies to; plus an offline schema check of sample items (validate_model.schema_check).

  python -I fxsim.py [--weapons 200] [--per-night 5] [--seed 7]   -> analysis/effects_sim.json
"""
import argparse
import collections
import copy
import datetime as dt
import json
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import slopqueue as Q  # noqa: E402
import pipeline as PL  # noqa: E402
import effects as FX  # noqa: E402
import kv  # noqa: E402
import validate_model as VM  # noqa: E402
import varietyrules as VR  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weapons", type=int, default=200)
    ap.add_argument("--per-night", type=int, default=5)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    cfg = copy.deepcopy(Q.cfg())
    cfg["_attr_registry"] = dict(cfg.get("_attr_registry") or {})
    ctx = PL.Ctx(cfg)
    st = Q.load_state(Q.cfg())
    rng = random.Random(a.seed)
    start = dt.date.today() + dt.timedelta(days=1)
    hist = VR.History.from_catalogue(st, start)
    made, fails, n = [], 0, 0
    slot_have = collections.Counter()
    while len(made) < a.weapons:
        day = start + dt.timedelta(days=n)
        hist.today = day
        slots = []
        while len(slots) < a.per_night:
            r = list(Q.SLOTS)
            rng.shuffle(r)
            if slots:
                r.sort(key=lambda s_: slot_have[s_])
            for s_ in r[:a.per_night - len(slots)]:
                slots.append(s_)
                slot_have[s_] += 1
        taken = set()
        for sl in slots:
            try:
                d, cl = PL.plan_weapon(ctx, rng, sl, hist, taken)
                fam, slot, _, classes, _, ic, _ = PL.choose_classes(ctx, rng, d, {"class": cl})
                rec = {"_history": hist, "_base_attrs": PL.base_attributes(ctx, d)}
                attrs = PL.roll_attributes(ctx, rng, fam, slot, rec, ic, list(classes))
            except RuntimeError:
                fails += 1
                continue
            ic_ = ic or d["kv"].get("item_class")
            fx = FX.roll(cfg, rng, ic_, hist, [x["name"] for x in attrs] + [x["cls"] for x in attrs])
            taken |= set(classes)
            hist.add_weapon(d["mp"], ic, list(classes), [])
            made.append(dict(day=n, ic=ic_, fam=fam, classes=list(classes), donor=d, attrs=attrs, fx=fx,
                             n_stats=sum(1 for x in attrs if not x.get("base"))))
        n += 1
    made = made[:a.weapons]
    with_fx = [m for m in made if m["fx"]["effects"]]
    per_key = collections.Counter(e["key"] for m in made for e in m["fx"]["effects"])
    per_n = collections.Counter(len(m["fx"]["effects"]) for m in made)
    per_fam = collections.defaultdict(collections.Counter)
    for m in made:
        for e in m["fx"]["effects"]:
            per_fam[m["fam"]][e["key"]] += 1
    per_val = collections.defaultdict(collections.Counter)
    for m in made:
        for e in m["fx"]["effects"]:
            per_val[e["key"]][str(e["value"])] += 1
    # placement check: every effect on an item class it applies to
    wrong = [(m["ic"], e["key"]) for m in made for e in m["fx"]["effects"]
             if not re.search(FX.BY_KEY[e["key"]]["req"], m["ic"] or "")
             or (FX.BY_KEY[e["key"]].get("not_req") and re.search(FX.BY_KEY[e["key"]]["not_req"], m["ic"] or ""))]
    # repeats inside any 7-day window
    worst7 = collections.Counter()
    for w0 in range(0, max(1, n - 6)):
        c = collections.Counter(e["key"] for m in made if w0 <= m["day"] < w0 + 7 for e in m["fx"]["effects"])
        for k, v in c.items():
            worst7[k] = max(worst7[k], v)
    holiday = sum(1 for m in made for e in m["fx"]["effects"] if e["holiday"])
    # offline schema check on every weapon that got an effect (emit with a fake model set)
    own = {nm.lower(): dict(integer=False, string=bool(dd.get("string"))) for nm, dd in ctx.attr_registry.items()}
    own["customslop ignite self on attack"] = dict(integer=False)
    serr = []
    for i, m in enumerate(with_fx):
        it = PL.emit(26000 + i, "FX Sim %d" % i, "sim", m["donor"], m["donor"]["slot"], {c: "1" for c in m["classes"]},
                     m["attrs"] + m["fx"]["attrs"], "models/customslop/sim", "sim", {"v": 1, "w": 1},
                     item_class=m["ic"], fx_visuals=m["fx"]["visuals"])
        frag = '"%d"\n{\n%s}\n' % (26000 + i, kv.dump(it, 1))
        e_ = VM.schema_check(frag, ctx.schema_defs, own, ctx.item_classes)
        if e_:
            serr.append((m["ic"], [e["key"] for e in m["fx"]["effects"]], e_[:2]))
    out = dict(weapons=len(made), nights=n, planner_fails=fails, with_effect=len(with_fx),
               share=round(len(with_fx) / max(1, len(made)), 3), effects_per_weapon=dict(sorted(per_n.items())),
               per_effect=dict(per_key.most_common()), per_family={k: dict(v.most_common()) for k, v in per_fam.items()},
               per_value={k: dict(v.most_common()) for k, v in per_val.items()},
               holiday_gated=holiday, wrong_placement=wrong, worst_repeat_in_7_days=dict(worst7.most_common()),
               schema_errors=serr, stats_per_weapon=dict(collections.Counter(m["n_stats"] for m in made)),
               examples=[dict(ic=m["ic"], classes=m["classes"], effects=m["fx"]["effects"], lines=m["fx"]["lines"])
                         for m in with_fx[:12]])
    json.dump(out, open(os.path.join(ROOT, "analysis", "effects_sim.json"), "w", encoding="utf-8"), indent=1, default=str, ensure_ascii=False)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "examples"}, indent=1, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
