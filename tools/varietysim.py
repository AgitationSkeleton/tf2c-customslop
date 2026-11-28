"""Cooldown experiment (user 2026-11-28: "weekly cycles should prevent samey weapons over a course of
7 days but experiment with more duration"). Runs the REAL planner (pipeline.plan_weapon) and stat
roller (pipeline.roll_attributes v3) night after night - no models, icons or state writes - starting
from the real catalogue history, for several cooldown settings, and reports how samey any 7-day
window gets and how often a cooldown had to give way (every candidate still cooling down).

  python -I varietysim.py [--nights 60] [--per-night 5] [--out ../analysis/variety_audit/COOLDOWN_SIM.md]
"""
import argparse
import collections
import copy
import datetime as dt
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import slopqueue as Q  # noqa: E402
import pipeline as PL  # noqa: E402
import varietyrules as VR  # noqa: E402

SETTINGS = [   # name, model, item_class, gimmick, core
    ("A: weekly (7 days) everything", 7, 7, 7, 1),
    ("B: models 14, gimmicks 10", 14, 7, 10, 1),
    ("C: models 28, gimmicks 14", 28, 7, 14, 1),
    ("D: models 42, gimmicks 21", 42, 10, 21, 1),
    ("E: models 60, gimmicks 28", 60, 14, 28, 1),
]
WATCH = ["tranq", "objective_crit", "airborne_crit", "heal_on_hit", "jump", "random_crits", "healing_in", "dmg_taken",
         "movespeed", "bleed", "crit_vs_condition", "self_knockback"]


def run(ctx, st, setting, nights, per_night, seed):
    name, cm, ci, cg, cc = setting
    VR.COOLDOWN.update(model=cm, item_class=ci, gimmick=cg, core=cc)
    falls = collections.Counter()
    orig = VR.cooldown_filter

    def counting(items, age, days):
        items = list(items)
        if items and not any(age(x) >= days for x in items):
            falls[days] += 1
        return orig(items, age, days)
    VR.cooldown_filter = counting
    rng = random.Random(seed)
    start = dt.date.today() + dt.timedelta(days=1)
    hist = VR.History.from_catalogue(st, start)
    made = []
    slot_have = collections.Counter()
    for n in range(nights):
        day = start + dt.timedelta(days=n)
        hist.today = day
        slots = []
        while len(slots) < per_night:           # nightly_slots: every 3 cover all slots, then fewest-first
            r = list(Q.SLOTS)
            rng.shuffle(r)
            if slots:
                r.sort(key=lambda s_: slot_have[s_])
            for s_ in r[:per_night - len(slots)]:
                slots.append(s_)
                slot_have[s_] += 1
        taken = set()
        for sl in slots:
            try:
                d, cl = PL.plan_weapon(ctx, rng, sl, hist, taken)
                fam, slot, _, classes, _, ic, _ = PL.choose_classes(ctx, rng, d, {"class": cl})
                rec = {"_history": hist, "_base_attrs": PL.base_attributes(ctx, d)}
                attrs = PL.roll_attributes(ctx, rng, fam, slot, rec, ic, list(classes))
            except RuntimeError as e:
                falls["planner_fail"] += 1
                continue
            taken |= set(classes)
            hist.add_weapon(d["mp"], ic, list(classes), [])
            made.append(dict(day=n, cls=list(classes), slot=slot, model=VR.model_key(d["mp"]), ic=ic,
                             src=d["src"], gim=[a["gimmick"] for a in attrs if not a.get("base") and not a.get("joke")],
                             grp=[a.get("group") for a in attrs if not a.get("base") and not a.get("joke")],
                             vals=[a["value"] for a in attrs if not a.get("base") and isinstance(a["value"], (int, float))
                                   and str(a.get("cls", "")).startswith("mult_")]))
    VR.cooldown_filter = orig
    # 7-day windows
    worst_gim, worst_watch, model_rep, ic_rep, cls_spread, crit_share = [], collections.Counter(), [], [], [], []
    for w0 in range(0, nights - 6):
        win = [m for m in made if w0 <= m["day"] < w0 + 7]
        g = collections.Counter(k for m in win for k, gr in zip(m["gim"], m["grp"]) if gr not in VR.CORE_GROUPS)
        worst_gim.append(max(g.values()) if g else 0)
        for k in WATCH:
            worst_watch[k] = max(worst_watch[k], sum(1 for m in win if k in m["gim"]))
        mc = collections.Counter(m["model"] for m in win)
        model_rep.append(sum(v - 1 for v in mc.values()))
        ic_ = collections.Counter(m["ic"] for m in win)
        ic_rep.append(max(ic_.values()))
        cc_ = collections.Counter(c for m in win for c in m["cls"])
        cls_spread.append((min(cc_.get(c, 0) for c in VR.PLAYER_MODEL), max(cc_.values())))
        crit_share.append(sum(1 for m in win if "crit" in m["grp"]) / max(1, len(win)))
    vals = [abs(v) for m in made for v in m["vals"] if v > 0]
    import math
    under2 = sum(1 for v in vals if abs(math.log(v)) < math.log(2)) / max(1, len(vals))
    nst = collections.Counter(len(m["gim"]) for m in made)
    return dict(name=name, made=len(made), fallbacks=dict(falls), stats_per_weapon=dict(sorted(nst.items())),
                core_share=round(sum(1 for m in made for g in m["grp"] if g in VR.CORE_GROUPS) /
                                 max(1, sum(len(m["grp"]) for m in made)), 2),
                worst_noncore_gimmick_in_7d=max(worst_gim), mean_worst_gimmick=round(sum(worst_gim) / len(worst_gim), 2),
                watch_max_weapons_in_7d=dict(worst_watch), model_repeats_in_7d_max=max(model_rep),
                item_class_max_in_7d=max(ic_rep), class_min_max_in_7d=[min(a for a, _ in cls_spread), max(b for _, b in cls_spread)],
                crit_weapon_share=round(sum(crit_share) / len(crit_share), 2), mult_under_2x=round(under2, 2),
                classes_total=dict(collections.Counter(c for m in made for c in m["cls"])),
                sources=dict(collections.Counter(m["src"] for m in made)),
                distinct_models=len({m["model"] for m in made}), distinct_ic=len({m["ic"] for m in made}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nights", type=int, default=60)
    ap.add_argument("--per-night", type=int, default=5)
    ap.add_argument("--seed", type=int, default=20261128)
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "variety_audit", "cooldown_sim.json"))
    a = ap.parse_args()
    c = copy.deepcopy(Q.cfg())
    c["_attr_registry"] = {}
    c["_used_hues"] = []
    ctx = PL.Ctx(c)
    st = Q.load_state(c)
    pool = [d for d in ctx.donors if PL.eligible(ctx, d)]
    elig = collections.Counter(cl for d in pool for cl, _ in PL.eligible(ctx, d))
    print("donors", len(ctx.donors), "eligible", len(pool), "per class", dict(elig))
    print("by slot", dict(collections.Counter(d["slot"] for d in pool)), "by family",
          dict(collections.Counter(d["fam"] for d in pool)))
    res = dict(donors=len(ctx.donors), eligible=len(pool), eligible_per_class=dict(elig),
               ineligible=[("%s:%s" % (d["src"], d["id"]), d["slot"], d["kv"].get("item_class")) for d in ctx.donors
                           if not PL.eligible(ctx, d)], runs=[])
    for s in SETTINGS:
        r = run(ctx, st, s, a.nights, a.per_night, a.seed)
        res["runs"].append(r)
        print(json.dumps(r))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(res, open(a.out, "w"), indent=1)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
