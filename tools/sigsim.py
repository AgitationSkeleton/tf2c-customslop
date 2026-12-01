"""Signature-stat simulation: the REAL planner (pipeline.plan_weapon) + roller (roll_attributes v3 with
signature.py) for N weapons from the real catalogue history - no models, icons or state writes - and
the offline schema gate (validate_model.schema_check, the check 5205's loader would fail on) on the
emitted item fragments. Also forced examples per kind (medigun, lunchbox, sticky, bow, flare gun,
umbrella, brick, ...).

  python -I sigsim.py [--nights 20] [--per-night 5] [--untested]
Writes analysis/signature_sim.json.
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
import signature as SIG  # noqa: E402
import validate_model as VM  # noqa: E402
import varietyrules as VR  # noqa: E402
import kv  # noqa: E402

EXAMPLE_KINDS = ["medigun", "lunchbox", "sticky", "bow", "flaregun", "umbrella", "brick", "mirv", "coilgun", "wrench",
                 "jar", "taser", "rocket", "grenadelauncher", "minigun", "sniperrifle", "flamethrower", "knife"]


def lines(ctx, attrs):
    out = []
    for a in attrs:
        if a.get("base"):
            continue
        ln = PL.attrdesc.line(ctx.defs.get(a["name"].lower(), {}), a["value"], ctx.L)
        out.append(dict(name=a["name"], value=a["value"], line=ln[0] if ln else None, signature=a.get("signature"),
                        status=a.get("sig_status"), joke=a.get("joke", False)))
    return out


def gate(ctx, d, slot, classes, ic, attrs, di):
    it = PL.emit(di, "Sim", "sim", d, slot, {c: "1" for c in classes}, attrs, "models/customslop/sim", "sim", {},
                 None, itn="#TF_Weapon_Shotgun", item_class=ic, item_keys={})
    frag = '"%d"\n{\n%s}\n' % (di, kv.dump(it, 1))
    own = {n.lower(): dict(integer=False, string=bool(r.get("string"))) for n, r in ctx.attr_registry.items()}
    own["customslop ignite self on attack"] = dict(integer=False)
    return VM.schema_check(frag, ctx.schema_defs, own, ctx.item_classes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nights", type=int, default=20)
    ap.add_argument("--per-night", type=int, default=5)
    ap.add_argument("--seed", type=int, default=20261201)
    ap.add_argument("--untested", action="store_true", help="cfg signature_allow_untested")
    a = ap.parse_args()
    c = copy.deepcopy(Q.cfg())
    c["_attr_registry"], c["_used_hues"] = {}, []
    c["signature_allow_untested"] = a.untested
    ctx = PL.Ctx(c)
    st = Q.load_state(c)
    rng = random.Random(a.seed)
    start = dt.date.today() + dt.timedelta(days=1)
    hist = VR.History.from_catalogue(st, start)
    made, gate_errs, di = [], [], 29500
    for n in range(a.nights):
        hist.today = start + dt.timedelta(days=n)
        slots = [Q.SLOTS[i % len(Q.SLOTS)] for i in range(n, n + a.per_night)]
        taken = set()
        for sl in slots:
            try:
                d, cl = PL.plan_weapon(ctx, rng, sl, hist, taken)
                fam, slot, _, classes, _, ic, _ = PL.choose_classes(ctx, rng, d, {"class": cl})
                rec = {"_history": hist, "_base_attrs": PL.base_attributes(ctx, d)}
                attrs = PL.roll_attributes(ctx, rng, fam, slot, rec, ic, list(classes))
            except RuntimeError as e:
                made.append(dict(error=str(e)))
                continue
            taken |= set(classes)
            hist.add_weapon(d["mp"], ic, list(classes), attrs)
            di += 1
            errs = gate(ctx, d, slot, list(classes), ic, attrs, di)
            if errs:
                gate_errs.append(errs[:3])
            made.append(dict(night=n, ic=ic, kind=SIG.KIND_OF(ic), classes=list(classes), slot=slot,
                             n_sig=sum(1 for x in attrs if x.get("signature") and not x.get("hidden")),
                             n_stats=sum(1 for x in attrs if not x.get("base")), lines=lines(ctx, attrs)))
    ok = [m for m in made if "error" not in m]
    per = collections.defaultdict(lambda: [0, 0])
    for m in ok:
        per[m["kind"]][0] += 1
        per[m["kind"]][1] += m["n_sig"] > 0
    # forced examples: the kind's donor, an eligible class
    ex = {}
    for kind in EXAMPLE_KINDS:
        ds = [d for d in ctx.donors if SIG.KIND_OF(d["kv"].get("item_class")) == kind and PL.eligible(ctx, d)]
        if not ds:
            continue
        d = ds[0]
        el = PL.eligible(ctx, d)
        home = [x for x in el if x[0] in d["classes"]]
        cl, ic = (home or el)[0]
        rec = {"_history": hist, "_base_attrs": PL.base_attributes(ctx, d)}
        attrs = PL.roll_attributes(ctx, rng, d["fam"], d["slot"], rec, ic, [cl])
        di += 1
        errs = gate(ctx, d, d["slot"], [cl], ic, attrs, di)
        ex[kind] = dict(donor="%s:%s" % (d["src"], d["id"]), cls=cl, ic=ic, gate=errs or "ok", lines=lines(ctx, attrs))
    res = dict(untested=a.untested, weapons=len(ok), failed=len(made) - len(ok),
               with_signature=sum(1 for m in ok if m["n_sig"]), per_kind={k: dict(n=v[0], with_sig=v[1])
                                                                          for k, v in sorted(per.items(), key=str)},
               sig_stats_mean=round(sum(m["n_sig"] for m in ok) / max(1, len(ok)), 2),
               gate_errors=gate_errs, examples=ex, registry_defs=len(ctx.attr_registry), weapons_detail=ok)
    out = os.path.join(ROOT, "analysis", "signature_sim%s.json" % ("_untested" if a.untested else ""))
    json.dump(res, open(out, "w"), indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items() if k not in ("weapons_detail", "examples")}, indent=1, default=str))
    for k, e in ex.items():
        print("==", k, e["cls"], e["ic"], "gate", e["gate"])
        for l in e["lines"]:
            print("   %s%s %s" % ("*" if l["signature"] else " ", "J" if l["joke"] else " ", l["line"]))


if __name__ == "__main__":
    main()
