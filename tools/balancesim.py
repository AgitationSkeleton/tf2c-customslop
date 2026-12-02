"""Power-budget measurement and simulation (user 2026-12-02, balance tiers; see balance.py / power.py).

  python -I balancesim.py catalogue            every catalogued weapon (state catalogue + summary.json)
  python -I balancesim.py sim [--n 320]        REAL planner + roller, balance off (before) vs on (after),
                                               same seeds; offline schema gate on the emitted fragments
  python -I balancesim.py audit [--n 200]      non-joke stats that scope / whitelist / relevance /
                                               signature data say don't work for the item class / class
Read-only: no state, queue or server writes. Runs itself at BELOW_NORMAL priority.
Writes analysis/balance_<mode>.json.
"""
import argparse
import collections
import copy
import ctypes
import datetime as dt
import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
try:
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
except Exception:
    pass
import slopqueue as Q  # noqa: E402
import pipeline as PL  # noqa: E402
import signature as SIG  # noqa: E402
import varietyrules as VR  # noqa: E402
import power as PW  # noqa: E402
import balance as BAL  # noqa: E402
import attreffect  # noqa: E402
import attrscope  # noqa: E402
import relevance  # noqa: E402

MAIN = os.environ.get("CUSTOMSLOP_MAIN_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def make_ctx(balance_on=True):
    c = copy.deepcopy(Q.cfg())
    c["_attr_registry"], c["_used_hues"] = {}, []
    c.setdefault("balance", {})
    c["balance"] = dict(c["balance"], enabled=balance_on)
    return PL.Ctx(c)


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None


def dist(Ps):
    bins = [(0, 0.6), (0.6, 0.85), (0.85, 1.25), (1.25, 1.6), (1.6, 2.5), (2.5, 5), (5, 10), (10, 1e9)]
    return {"%g-%g" % b: sum(1 for p in Ps if b[0] <= p < b[1]) for b in bins}


def summarize(scored):
    Ps = [s["P"] for s in scored]
    return dict(n=len(Ps), median=round(pct(Ps, 0.5) or 0, 2), p90=round(pct(Ps, 0.9) or 0, 2),
                max=round(max(Ps or [0]), 1), hist=dist(Ps),
                better_2x=sum(1 for p in Ps if p >= 2),
                better_2x_no_down=sum(1 for s in scored if PW.verdict(s)),
                better_2x_no_down_pct=round(100.0 * sum(1 for s in scored if PW.verdict(s)) / max(1, len(Ps)), 1),
                better_5x=sum(1 for p in Ps if p >= 5))


def line(ctx, a):
    ln = PL.attrdesc.line(ctx.defs.get(a["name"].lower(), {}), a["value"], ctx.L) if ctx.defs.get(a["name"].lower()) \
        else None
    return (ln[0] if ln else a.get("line") or "%s=%s" % (a["cls"], a["value"])) + (" [joke]" if a.get("joke") else "")


def catalogue(a):
    ctx = make_ctx()
    eff = BAL.effect_lookup(ctx)
    st = json.load(open(os.path.join(MAIN, "state", "catalogue.json")))
    out = []
    for k, w in sorted(st["weapons"].items()):
        try:
            s = json.load(open(os.path.join(MAIN, w["dir"], "summary.json")))
        except (OSError, ValueError, KeyError):
            continue
        base = [x for x in s["attributes"] if x.get("base")]
        W = BAL.weapon_of(ctx, s.get("item_class"), list(s.get("classes") or {}), base, s.get("family"))
        sc = PW.score(s["attributes"], W, eff)
        out.append(dict(defindex=int(k), name=s.get("name"), status=w.get("status"), ic=s.get("item_class"),
                        P=round(sc["P"], 2), up=round(math.exp(sc["up"]), 2), down=round(math.exp(sc["down"]), 2),
                        n_real_down=sc["n_real_down"], flag=PW.verdict(sc),
                        stats=["%s (%+.2f)" % (line(ctx, r), x) for r, _, x in sc["parts"]],
                        jokes=[line(ctx, r) for r in s["attributes"] if r.get("joke")], _sc=sc))
    res = dict(all=summarize([o["_sc"] for o in out]), live=summarize([o["_sc"] for o in out if o["status"] == "live"]),
               flagged=[{k: v for k, v in o.items() if k != "_sc"} for o in out if o["flag"]],
               weapons=[{k: v for k, v in o.items() if k != "_sc"} for o in sorted(out, key=lambda o: -o["P"])])
    json.dump(res, open(os.path.join(ROOT, "analysis", "balance_catalogue.json"), "w"), indent=1, default=str)
    print(json.dumps(dict(all=res["all"], live=res["live"]), indent=1))
    print("flagged (>=2x, no real downside):", len(res["flagged"]))
    for o in res["weapons"][:a.top]:
        print("%6.2f %s %s %s %s" % (o["P"], o["defindex"], o["status"], o["ic"], "FLAG" if o["flag"] else ""))
        for s_ in o["stats"]:
            print("        ", s_)


def roll_one(ctx, rng, hist, slot, taken, recipe_extra=None):
    d, cl = PL.plan_weapon(ctx, rng, slot, hist, taken)
    fam, slot, _, classes, _, ic, _ = PL.choose_classes(ctx, rng, d, {"class": cl})
    rec = {"_history": hist, "_base_attrs": PL.base_attributes(ctx, d)}
    rec.update(recipe_extra or {})
    attrs = PL.roll_attributes(ctx, rng, fam, slot, rec, ic, list(classes))
    return d, fam, slot, classes, ic, rec, attrs


def sim(a):
    from sigsim import gate
    res = {}
    weapons = {}
    for mode in ("before", "after"):
        ctx = make_ctx(balance_on=(mode == "after"))
        eff = BAL.effect_lookup(ctx)
        st = Q.load_state(ctx.cfg)
        start = dt.date.today() + dt.timedelta(days=1)
        hist = VR.History.from_catalogue(st, start)
        rng = random.Random(a.seed)
        made, gate_errs, di, n = [], [], 29500, 0
        night = 0
        while n < a.n:
            hist.today = start + dt.timedelta(days=night)
            taken = set()
            for sl in [Q.SLOTS[i % len(Q.SLOTS)] for i in range(night, night + 5)]:
                try:
                    d, fam, slot, classes, ic, rec, attrs = roll_one(ctx, rng, hist, sl, taken)
                except RuntimeError as e:
                    made.append(dict(error=str(e)))
                    continue
                taken |= set(classes)
                hist.add_weapon(d["mp"], ic, list(classes), attrs)
                di += 1
                n += 1
                if a.gate:
                    errs = gate(ctx, d, slot, list(classes), ic, attrs, di)
                    if errs:
                        gate_errs.append(dict(ic=ic, errs=errs[:3]))
                base = [x for x in attrs if x.get("base")]
                W = BAL.weapon_of(ctx, ic, list(classes), base, fam)
                sc = PW.score(attrs, W, eff)
                b = rec.get("_balance") or {}
                made.append(dict(ic=ic, classes=list(classes), tier=b.get("tier"), steps=b.get("steps"),
                                 ok=b.get("in_band"), P=round(sc["P"], 2), flag=PW.verdict(sc),
                                 n_stats=sum(1 for x in attrs if not x.get("base") and not x.get("joke")),
                                 stats=["%s (%+.2f)" % (line(ctx, r), x) for r, _, x in sc["parts"]] +
                                       [line(ctx, r) for r in attrs if r.get("joke")],
                                 _sc=sc))
            night += 1
        ok = [m for m in made if "error" not in m]
        summ = summarize([m["_sc"] for m in ok])
        tiers = collections.Counter(m["tier"] for m in ok)
        per_tier = {}
        for t in tiers:
            ms = [m for m in ok if m["tier"] == t]
            per_tier[str(t)] = dict(n=len(ms), in_band=sum(1 for m in ms if m["ok"]),
                                    median_P=round(pct([m["P"] for m in ms], 0.5), 2),
                                    max_P=max(m["P"] for m in ms), flagged=sum(1 for m in ms if m["flag"]),
                                    mean_stats=round(sum(m["n_stats"] for m in ms) / len(ms), 2))
        res[mode] = dict(summary=summ, failed=len(made) - len(ok), gate_errors=gate_errs[:20], n_gate_errors=len(gate_errs),
                         tiers=per_tier)
        weapons[mode] = [{k: v for k, v in m.items() if k != "_sc"} for m in ok]
        print("==", mode, json.dumps(res[mode], indent=1, default=str))
    ex = {}
    for m in weapons["after"]:
        ex.setdefault(m["tier"], [])
        if len(ex[m["tier"]]) < 4:
            ex[m["tier"]].append(m)
    res["examples"] = ex
    res["flagged_after"] = [m for m in weapons["after"] if m["flag"]]
    json.dump(dict(res, weapons=weapons), open(os.path.join(ROOT, "analysis", "balance_sim.json"), "w"), indent=1,
              default=str)
    for t, ms in ex.items():
        for m in ms[:a.examples]:
            print("--", t, "P=%.2f" % m["P"], m["ic"], m["classes"], "in_band" if m["ok"] else "OUT", m["steps"])
            for s_ in m["stats"]:
                print("       ", s_)
    print("flagged after:", [(m["tier"], m["ic"], m["P"]) for m in res["flagged_after"]])


def works_report(ctx, ic, classes, fam, slot, a, base):
    """Why a non-joke rolled stat would NOT work here (empty = fine)."""
    why = []
    if a.get("signature") or a.get("base") or a.get("joke") or a.get("hidden"):
        return why
    p = ctx.pool_all.get(a.get("base_def") or a["name"])
    if p is None:
        return why
    cls = p["cls"]
    plugin = cls in PL.PLUGIN_STATS and ctx.cfg.get("mechanics_plugin", True)
    info = ctx.attr_scope.get(cls) if ctx.attr_scope is not None else None
    if not plugin and info is not None and not attrscope.works_on(info, ic, ctx.attr_links):
        why.append("attrscope: not read for %s (%s)" % (ic, ",".join(sorted({s_['file'] for s_ in info.get('sites', [])}))))
    if not plugin and not attreffect.allowed(p, ic):
        why.append("attreffect: not allowed on %s" % ic)
    prov = relevance.provides(ic, fam, classes, slot)
    need = relevance.needs(p, ctx.attr_cat)
    if not plugin and need not in prov:
        why.append("relevance: needs %s" % need)
    if (ic or "").lower() in PW.NO_DAMAGE or SIG.KIND_OF(ic) in SIG.NO_DAMAGE_KINDS:
        if VR.group_of(p) not in VR.NO_DAMAGE_GROUPS or VR.ON_HIT_RX.search("%s %s" % (cls, p["name"])):
            why.append("no-damage kind: damage/on-hit stat")
    if SIG.leaks(cls, ic):
        why.append("leaks onto the player")
    # independent read-site check (2024 source, attrscope sites): code that only runs for one weapon base
    if info is not None and not plugin and not any(x["scope"] == "active" for x in info.get("sites", [])):
        files = {x["file"].rsplit(".", 1)[0] for x in info.get("sites", [])}
        melee = fam == "melee"
        if files and files <= {"tf_weaponbase_melee", "tf_weapon_throwingknife"} and not melee:
            why.append("site: CTFWeaponBaseMelee only, on a non-melee weapon")
        if files and files <= {"tf_weaponbase_gun", "tf_weapon_throwingknife", "tf_weapon_coilgun"} and                 (melee or (ic or "") in GUNLESS):
            why.append("site: CTFWeaponBaseGun::FireProjectile only, on a weapon that never calls it")
    if cls == "mod_ammo_per_shot" and "flamethrower" in (ic or ""):
        why.append("site: the flamethrower spends ammo per second, never GetAmmoPerShot")
    if cls in ("blast_dmg_to_self", "mult_dmgself_push_force") and not PW.EXPLOSIVE.search(ic or ""):
        why.append("self blast stat on a weapon with no self-damaging explosion")
    if p["name"] == "melee attack rate bonus" and fam != "melee":
        why.append("text says melee on a non-melee weapon")
    return why


GUNLESS = {"tf_weapon_medigun", "tf_weapon_lunchbox", "tf_weapon_lunchbox_drink", "tf_weapon_buff_item"}


def audit(a):
    ctx = make_ctx(balance_on=a.balance)
    st = Q.load_state(ctx.cfg)
    start = dt.date.today() + dt.timedelta(days=1)
    hist = VR.History.from_catalogue(st, start)
    rng = random.Random(a.seed + 7)
    bad = collections.Counter()
    exs = {}
    n = 0
    night = 0
    seen = collections.Counter()
    while n < a.n:
        hist.today = start + dt.timedelta(days=night)
        taken = set()
        for sl in [Q.SLOTS[i % len(Q.SLOTS)] for i in range(night, night + 5)]:
            try:
                d, fam, slot, classes, ic, rec, attrs = roll_one(ctx, rng, hist, sl, taken)
            except RuntimeError:
                continue
            taken |= set(classes)
            hist.add_weapon(d["mp"], ic, list(classes), attrs)
            n += 1
            base = [x for x in attrs if x.get("base")]
            for x in attrs:
                if x.get("base") or x.get("joke"):
                    continue
                seen[x["cls"]] += 1
                for w in works_report(ctx, ic, list(classes), fam, slot, x, base):
                    key = (x["cls"], x["name"], ic, w)
                    bad[key] += 1
                    exs.setdefault(key, sorted(classes))
        night += 1
    # forced no-damage kinds: every one of their donors x every eligible class, several rolls each
    nd_bad = collections.Counter()
    for dn in ctx.donors:
        ic0 = dn["kv"].get("item_class")
        if SIG.KIND_OF(ic0) not in SIG.NO_DAMAGE_KINDS or not PL.eligible(ctx, dn):
            continue
        for cl, ic in PL.eligible(ctx, dn):
            for _ in range(a.forced):
                rec = {"_history": hist, "_base_attrs": PL.base_attributes(ctx, dn)}
                attrs = PL.roll_attributes(ctx, rng, dn["fam"], dn["slot"], rec, ic, [cl])
                for x in attrs:
                    if x.get("base") or x.get("joke"):
                        continue
                    for w in works_report(ctx, ic, [cl], dn["fam"], dn["slot"], x, []):
                        nd_bad[(x["cls"], x["name"], ic, w)] += 1
    out = dict(weapons=n, findings=[dict(cls=k[0], name=k[1], ic=k[2], why=k[3], n=v, classes=exs[k])
                                    for k, v in bad.most_common()],
               no_damage_forced=[dict(cls=k[0], name=k[1], ic=k[2], why=k[3], n=v) for k, v in nd_bad.most_common()])
    json.dump(out, open(os.path.join(ROOT, "analysis", "balance_audit%s.json" % a.tag), "w"), indent=1, default=str)
    print("weapons", n, "findings", len(out["findings"]), "no-damage forced findings", len(out["no_damage_forced"]))
    for f in out["findings"] + out["no_damage_forced"]:
        print(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("catalogue", "sim", "audit"))
    ap.add_argument("--n", type=int, default=320)
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--examples", type=int, default=3)
    ap.add_argument("--forced", type=int, default=8)
    ap.add_argument("--gate", action="store_true", help="offline schema gate on every fragment")
    ap.add_argument("--balance", action="store_true", help="audit: with the balance shaper on")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    {"catalogue": catalogue, "sim": sim, "audit": audit}[a.mode](a)


if __name__ == "__main__":
    main()
