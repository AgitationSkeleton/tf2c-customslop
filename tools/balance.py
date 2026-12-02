"""Power budget for the roller (user 2026-12-02): "very rare to get a customslop roll that is not only
objectively better than stock, but magnitudes above it with little to no real downsides. If such a
powerful weapon is to be rolled in greater chance, it should be handled as a 'glass cannon'
compromise where its downsides are so ridiculously counterintuitive to its use, while still overall
random."

Replaces the old standing rule "no balance weighting": stats and values are still drawn exactly as
before (groups, cooldowns, log-uniform values over the whole working range, jokes); this module only
SHAPES the result afterwards, by re-drawing values from the stat's own distribution and/or adding
real compensating downsides until the weapon's power (power.py) lands in the band of its TIER.

Tiers (cfg "balance" -> "tiers": share + band of P = exp(power), P 1.0 = stock):
  weak       funny / worse than stock on purpose (P 0.3-0.85)
  sidegrade  most weapons: big ups paired with real downs, or modest ups/downs (P 0.6-1.6)
  strong     clearly better (P 1.4-2.5) but always with at least one REAL downside
  glass      a huge upside (>= x3 on its own: damage / fire rate / main function), paid for by
             SEVERE downsides that hit how this weapon is used (slow melee, tiny clip + slow reload
             on a launcher, scoped fire-rate penalty on a sniper, damage vulnerability, ...),
             net P 0.8-3.5
  wild       anything goes, as before (no shaping) - the only source of "x5 better, no downside"
Downsides are only REAL working stats for this weapon/class: the roller's own candidate list (scope,
whitelist, relevance, signature, conflicts, no-damage gate), cooldown-preferred; never jokes.
"""
import math
import re

import power as PW

L = math.log

DEFAULTS = {
    "enabled": True,
    "tiers": {
        "weak": {"share": 0.08, "band": [0.3, 0.85]},
        "sidegrade": {"share": 0.55, "band": [0.6, 1.6]},
        "strong": {"share": 0.18, "band": [1.4, 2.5], "need_down": 1},
        "glass": {"share": 0.15, "band": [0.8, 3.5], "need_up": 3.0, "need_severe": 1},
        "wild": {"share": 0.04, "band": None},
    },
    "max_stats": 7,           # working (non-joke) stats after compensation
    "max_steps": 14,          # shaping steps (each: one value re-draw or one added / dropped stat)
    "samples": 40,            # value re-draws per attempt (rejection sampling from the stat's own roll)
    "max_added": 3,           # compensating stats added to one weapon at most
}

# downside rows that use a whitelisted, live-verified attribute class with CustomSlop text for its other
# side (mult_player_movespeed_active is read on the ACTIVE weapon - attrscope 'safe', tf_player_shared
# :5554/5621 - and multiplies max speed; the pool only has the "+X% faster" definition)
BAL_EXTRA = [
    dict(key="bal_slow_active", cls="mult_player_movespeed_active", v=(0.25, 0.85),
         text="%s1% slower move speed while active", fmt="value_is_inverted_percentage", effect="negative",
         why="active-weapon move speed multiplier (attrscope safe; rolled live upward since 2026-11)"),
]


# what makes a glass CANNON (need_up): stats that multiply what the weapon is for
CORE_UP = re.compile(r"^(mult_dmg|mult_postfiredelay|mult_bullets_per_shot|or_crit_vs_not_playercond|"
                     r"add_onkill_critboost_time|critboost|sniper_full_charge_damage_bonus|mult_engy_sentry_damage|"
                     r"mult_medigun_healrate|lunchbox_healing_scale|mod_buff_duration|"
                     r"mult_flame_size|mult_mirv_impact_damage|headshot_damage_modify)$")
_EXTRA = None


def extra_entries():
    """BAL_EXTRA as signature-style entries (pipeline.sig_row / Ctx.sig_def emit them)."""
    global _EXTRA
    if _EXTRA is None:
        import signature as SIG
        _EXTRA = [SIG.E(x["key"], x["cls"], x["v"], text=x["text"], fmt=x["fmt"], effect=x["effect"], status=SIG.V,
                        why=x["why"]) for x in BAL_EXTRA]
    return _EXTRA


def cfg(c):
    out = dict(DEFAULTS)
    user = (c or {}).get("balance") or {}
    for k, v in user.items():
        if k == "tiers" and isinstance(v, dict):
            t = {k2: dict(DEFAULTS["tiers"].get(k2, {}), **v2) for k2, v2 in v.items()}
            out["tiers"] = dict(DEFAULTS["tiers"], **t)
        elif not k.startswith("_"):
            out[k] = v
    return out


def effect_lookup(ctx):
    """row -> (effect colour, description_format) from the definition the row uses."""
    import signature as SIG
    sig = {e["key"]: e for _, e in SIG.all_entries()}

    def f(r):
        d = ctx.defs.get((r.get("name") or "").lower())
        if d:
            return d.get("effect"), d.get("fmt")
        e = sig.get(r.get("signature") or "")
        if e:
            if e["pool"]:
                p = ctx.pool_all.get(e["pool"]) if isinstance(ctx.pool_all, dict) else None
                if p:
                    return p.get("effect"), p.get("fmt")
            return e["effect"], e["fmt"]
        return None, None
    return f


def weapon_of(ctx, item_class, classes, base=(), family=None):
    import signature as SIG
    import pipeline as PL
    props = PL.weapon_props(ctx, item_class, classes, base)
    return PW.weapon(item_class, classes, family, props, SIG.KIND_OF(item_class))


def draw_tier(rng, bc, item_class):
    tiers = bc["tiers"]
    names = [t for t in ("weak", "sidegrade", "strong", "glass", "wild") if t in tiers] + \
        sorted(t for t in tiers if t not in ("weak", "sidegrade", "strong", "glass", "wild"))
    if (item_class or "").lower() in PW.NO_DAMAGE:
        names = [t for t in names if t != "glass"]          # nothing to make a cannon of
    w = [max(0.0, float(tiers[t].get("share", 0))) for t in names]
    return rng.choices(names, weights=w)[0] if sum(w) > 0 else "sidegrade"


def in_band(sc, t):
    band = t.get("band")
    if not band:
        return True
    lo, hi = L(band[0]), L(band[1])
    if not lo <= sc["total"] <= hi:
        return False
    if t.get("need_down") and sc["n_real_down"] < t["need_down"]:
        return False
    if t.get("need_severe") and sc["worst"] > PW.SEVERE:
        return False
    if t.get("need_up") and _best_up(sc) < L(t["need_up"]):
        return False
    return True


def _best_up(sc):
    """The biggest single CORE upside (damage, fire rate, pellets, clip, always-crit, main function)."""
    return max([x for r, _, x in sc["parts"] if CORE_UP.search(r.get("cls") or "")] + [0.0])


def distance(sc, t):
    """0 in band; else how far (log units) - the shaper keeps the draw that gets closest."""
    band = t.get("band")
    if not band:
        return 0.0
    lo, hi = L(band[0]), L(band[1])
    dist = max(0.0, lo - sc["total"], sc["total"] - hi)
    if t.get("need_down") and sc["n_real_down"] < t["need_down"]:
        dist += max(0.0, sc["worst"] - PW.DOWNSIDE) + 0.05
    if t.get("need_severe") and sc["worst"] > PW.SEVERE:
        dist += sc["worst"] - PW.SEVERE + 0.05
    if t.get("need_up"):
        dist += max(0.0, L(t["need_up"]) - _best_up(sc))
    return dist


# ---------------------------------------------------------------- shaping
# downsides that hit how THIS weapon is used (glass cannons prefer them: "a massive damage melee that
# slows you to a crawl", "a rocket launcher with a 1-rocket clip and a 4 s reload", ...)
COUNTER_USE = [
    ("melee", r"^(mult_player_movespeed_active|mult_postfiredelay|mult_melee_smack_delay|melee_range_multiplier|"
              r"melee_bounds_multiplier|mult_dmgtaken_active|self_mark_for_death|mult_single_wep_deploy_time)$"),
    ("explosive", r"^(mult_clipsize|mult_reload_time|blast_dmg_to_self|mult_projectile_speed|mod_rocket_gravity|"
                  r"mult_explosion_radius|add_max_pipebombs|stickybomb_charge_rate|mult_postfiredelay)$"),
    ("sniper", r"^(mult_postfiredelay_scoped|mult_sniper_charge_per_sec|headshot_is_minicrit|no_headshot|"
               r"bodyshot_damage_modify|mult_player_movespeed_active|mult_dmgtaken_active|mult_postfiredelay)$"),
    ("flame", r"^(mult_flame_size|mult_flame_ammopersec|airblast_disabled|mult_dmgtaken_active|mult_airblast_cost|"
              r"mult_player_movespeed_active)$"),
    ("hitscan", r"^(mult_spread_scale|mult_clipsize|mult_reload_time|mod_ammo_per_shot|mult_postfiredelay|"
                r"mult_minigun_spinup_time|mult_player_movespeed_active)$"),
    ("projectile", r"^(mult_projectile_speed|mult_clipsize|mult_reload_time|mult_postfiredelay|mod_ammo_per_shot)$"),
    ("any", r"^(mult_dmgtaken_active|mult_player_movespeed_active)$"),
]


def counter_use(W, cls):
    for flag, rx in COUNTER_USE:
        if (flag == "any" or W.get(flag)) and re.search(rx, cls or ""):
            return True
    return False


class Shaper:
    """Runs inside pipeline.roll_attributes (R = its candidate data and closures, see there)."""

    def __init__(self, ctx, rng, bc, R):
        import pipeline as PL
        import signature as SIG
        import varietyrules as VR
        self.PL, self.SIG, self.VR = PL, SIG, VR
        self.ctx, self.rng, self.bc, self.R = ctx, rng, bc, R
        self.eff = effect_lookup(ctx)
        self.W = weapon_of(ctx, R["item_class"], R["classes"], R["base"], R["fam"])
        self.added = 0
        self.log = []

    # -------------------------------------------------- helpers
    def score(self, out):
        return PW.score(list(self.R["base"]) + list(out), self.W, self.eff)

    def pmap(self):
        return {p["name"]: p for p in self.R["chosen"]}

    def finish(self, p):
        rows = self.PL.finish_attributes(self.ctx, self.rng, [p], self.R["fam"], {})
        return rows or None

    def redraw(self, p):
        """A fresh value for pool row p from its OWN distribution (same roll as the roller)."""
        if "_sig" in p:
            e = p["_sig"]
            if e["variants"] or not e["v"] or e["v"][0] == e["v"][1]:
                return None
            v, vi = self.SIG.roll(e, self.rng)
            p = dict(p, _sig_value=v, _sig_vi=vi)
        rows = self.finish(p)
        return (p, rows) if rows else None

    def working(self, out):
        return [r for r in out if not r.get("base") and not r.get("joke") and not r.get("hidden")]

    def gk(self, p):
        return self.SIG.gk(p["_sig"]) if "_sig" in p else self.VR.gimmick_key(p)

    def replace(self, out, old_rows, p_old, p_new, new_rows):
        """out with old_rows (of p_old) swapped for new_rows (of p_new); chosen kept in sync."""
        ch = self.R["chosen"]
        if p_old is not None:
            i = next(i for i, x in enumerate(ch) if x is p_old)
            if p_new is not None:
                ch[i] = p_new
            else:
                ch.pop(i)
                self.R["used"].discard(p_old["cls"])
        elif p_new is not None:
            ch.append(p_new)
            self.R["used"].add(p_new["cls"])
        ids = {id(r) for r in old_rows}
        res = [r for r in out if id(r) not in ids]
        # keep base attributes first and jokes last, like the roller emits them
        jokes = [r for r in res if r.get("joke")]
        res = [r for r in res if not r.get("joke")] + list(new_rows or ()) + jokes
        return res

    def rows_of(self, out, p):
        return [r for r in out if (r.get("base_def") or r.get("name")) == p["name"]]

    # -------------------------------------------------- candidates
    def candidates(self, want=None):
        """Pool rows (and signature / BAL_EXTRA rows) that may be ADDED now - the same gates as the
        roller - whose definition colour matches `want` ('down' negative, 'up' positive). Each gets
        c['_fresh'] = off cooldown (preferred, like the roller; never a dead end)."""
        R = self.R
        mine = {self.gk(p) for p in R["chosen"]}
        sign = {"down": "negative", "up": "positive"}.get(want)

        def colour(e):
            if e.get("pool"):
                return (self.ctx.pool_all.get(e["pool"]) or {}).get("effect")
            return e["effect"]
        out = []
        for p in R["pool"]:
            if R["free"](p["cls"]) and self.VR.gimmick_key(p) not in mine and (not sign or p.get("effect") == sign):
                out.append(dict(_row=p))
        for e in list(R["sig"]) + list(R["extra"]):
            if R["free"](e["cls"]) and self.SIG.gk(e) not in mine and all(R["free"](c) for c, _, _ in e["extra"]) \
                    and (not sign or colour(e) == sign):
                out.append(dict(_sig_entry=e))
        hist = R["hist"]
        for c in out:
            if hist is None:
                c["_fresh"] = True
                continue
            if "_sig_entry" in c:
                k, days = self.SIG.gk(c["_sig_entry"]), self.VR.COOLDOWN["gimmick"]
            else:
                k = self.VR.gimmick_key(c["_row"])
                days = self.VR.COOLDOWN["core"] if self.VR.group_of(c["_row"]) in self.VR.CORE_GROUPS \
                    else self.VR.COOLDOWN["gimmick"]
            c["_fresh"] = hist.age("gimmick", k) >= days
        return out

    def materialise(self, c):
        """candidate -> (pool row with a rolled value, rows) or None."""
        if "_sig_entry" in c:
            e = c["_sig_entry"]
            for _ in range(10):
                v, vi = self.SIG.roll(e, self.rng)
                if self.SIG.check(e, v):
                    break
            else:
                return None
            p = self.PL.sig_row(self.ctx, e, v, vi)
        else:
            p = c["_row"]
        rows = self.finish(p)
        return (p, rows) if rows else None

    # -------------------------------------------------- moves
    def best_of(self, trials, t):
        """trials: [(out', note)] -> the one in band (random among them) else the closest."""
        if not trials:
            return None
        scored = [(distance(self.score(o), t), o, n) for o, n in trials]
        zero = [x for x in scored if x[0] == 0]
        if zero:
            return zero[self.rng.randrange(len(zero))]
        return min(scored, key=lambda x: x[0])

    def move_redraw(self, out, t, which):
        """Re-draw the value of the biggest upside ('up') or worst downside ('down') stat."""
        sc = self.score(out)
        pm = self.pmap()
        parts = [(r, x) for r, _, x in sc["parts"] if (r.get("base_def") or r.get("name")) in pm]
        parts = [(r, x) for r, x in parts if (x > 0 if which in ("up", "up_any") else x < 0)]
        if which == "up" and t.get("need_up"):         # a glass cannon keeps its cannon: pay for it instead
                                                       # ("up_any", the last resort, may tame it too)
            parts = [(r, x) for r, x in parts if not (CORE_UP.search(r.get("cls") or "") and x >= L(t["need_up"]) - 1e-9)]
        if not parts:
            return None
        parts.sort(key=lambda rx: -abs(rx[1]))
        d0 = distance(sc, t)
        for r, _ in parts[:2]:
            p = pm[r.get("base_def") or r.get("name")]
            old = self.rows_of(out, p)
            trials = []
            for _ in range(self.bc["samples"]):
                got = self.redraw(p)
                if got:
                    for r in got[1]:
                        r["bal"] = "redrawn"
                    trials.append((self.replace(list(out), old, None, None, got[1]), got))
            # replace() above must not touch chosen: done for real below on the winner
            best = self.best_of([(o, g) for o, g in trials], t)
            if best and best[0] < d0 - 1e-9:
                p_new, rows = best[2]
                out = self.replace(out, old, p, p_new, rows)
                self.log.append("redraw %s %s" % (which, p["cls"]))
                return out
        return None

    def move_add(self, out, t, want="down"):
        """Add one real stat (a downside, or for 'up' an upside) whose value lands closest to the band."""
        if self.added >= self.bc.get("max_added", 3):
            return None
        sc = self.score(out)
        d0 = distance(sc, t)
        cands = self.candidates(want)
        if want == "up" and t.get("need_up"):
            cands = [c for c in cands if CORE_UP.search((c.get("_sig_entry") or c.get("_row"))["cls"])]
        self.rng.shuffle(cands)
        cands.sort(key=lambda c: not c["_fresh"])          # stable: fresh ones first, random within
        trials = []
        for c in cands[:40]:
            for _ in range(3):
                got = self.materialise(c)
                if not got:
                    break
                p, rows = got
                for r in rows:
                    r["bal"] = "added"
                o2 = list(out)
                jokes = [r for r in o2 if r.get("joke")]
                o2 = [r for r in o2 if not r.get("joke")] + rows + jokes
                s2 = self.score(o2)
                mine = [x for r, _, x in s2["parts"] if any(r is y for y in rows)]
                x = sum(mine)
                if (want == "down" and x > PW.DOWNSIDE) or (want == "up" and x <= 0.05):
                    continue
                w = 1.0
                if t.get("need_severe"):
                    w *= (3.0 if counter_use(self.W, p["cls"]) else 1.0) * (1.0 + 3.0 * (x <= PW.SEVERE))
                trials.append((distance(s2, t), w * (4.0 if c["_fresh"] else 1.0), p, rows))
        if not trials:
            return None
        good = [x for x in trials if x[0] < d0 - 1e-9]
        if not good:
            return None
        best = min(x[0] for x in good)
        pool = [x for x in good if x[0] <= best + 0.05]
        pick = self.rng.choices(pool, weights=[x[1] for x in pool])[0]
        _, _, p, rows = pick
        if len(self.working(out)) >= self.bc["max_stats"]:
            out = self.drop_minor(out) or out
            if len(self.working(out)) >= self.bc["max_stats"]:
                return None
        out = self.replace(out, [], None, p, rows)
        hist = self.R["hist"]
        if hist is not None:
            hist.add("gimmick", self.gk(p))
        self.added += 1
        self.log.append("add %s %s" % (want, p["cls"]))
        return out

    def drop_minor(self, out, side=None):
        """Drop the least significant non-signature stat (side 'down': the worst downside)."""
        if len(self.working(out)) <= self.R["floor"]:
            return None
        sc = self.score(out)
        pm = self.pmap()
        parts = [(r, x) for r, _, x in sc["parts"]
                 if (r.get("base_def") or r.get("name")) in pm and "_sig" not in pm[r.get("base_def") or r.get("name")]]
        if side == "down":
            parts = [(r, x) for r, x in parts if x < 0]
            parts.sort(key=lambda rx: rx[1])
        else:
            parts.sort(key=lambda rx: abs(rx[1]))
        if not parts:
            return None
        p = pm[parts[0][0].get("base_def") or parts[0][0].get("name")]
        self.log.append("drop %s" % p["cls"])
        return self.replace(out, self.rows_of(out, p), p, None, [])

    # -------------------------------------------------- main
    def run(self, out, tier):
        t = self.bc["tiers"][tier]
        if not t.get("band"):
            return out, True
        for _ in range(self.bc["max_steps"]):
            sc = self.score(out)
            if in_band(sc, t):
                return out, True
            lo, hi = L(t["band"][0]), L(t["band"][1])
            lacks = (t.get("need_down") and sc["n_real_down"] < t["need_down"]) or \
                (t.get("need_severe") and sc["worst"] > PW.SEVERE)
            if t.get("need_up") and _best_up(sc) < L(t["need_up"]):
                # glass cannon: its cannon first (a core damage / fire-rate / main-function stat >= x need_up)
                moves = [lambda: self._boost(out, t),
                         lambda: self.move_add(out, dict(band=[1e-3, 1e9], need_up=t["need_up"]), "up")]
            elif sc["total"] > hi:
                moves = [lambda: self.move_add(out, t, "down"), lambda: self.move_redraw(out, t, "up")]
                if not lacks and self.rng.random() < 0.5:
                    moves.reverse()                   # tame the upside or pay for it: both happen
                moves.append(lambda: self.move_redraw(out, t, "up_any"))
            elif sc["total"] < lo:
                moves = [lambda: self.move_redraw(out, t, "down"), lambda: self.move_redraw(out, t, "up"),
                         lambda: self.move_add(out, t, "up")]
                if not (t.get("need_down") or t.get("need_severe")):
                    moves.append(lambda: self.drop_minor(out, "down"))
            else:                                     # in range but missing its real / severe downside
                moves = [lambda: self.move_add(out, t, "down"), lambda: self.move_redraw(out, t, "down")]
            nxt = None
            for m in moves:
                nxt = m()
                if nxt is not None:
                    break
            if nxt is None:
                break
            out = nxt
        return out, in_band(self.score(out), t)

    def _boost(self, out, t):
        """Glass cannon: make the biggest upside >= need_up by re-drawing it (its own distribution)."""
        need = L(t["need_up"])
        sc = self.score(out)
        pm = self.pmap()
        ups = sorted([(r, x) for r, _, x in sc["parts"] if x > 0 and (r.get("base_def") or r.get("name")) in pm
                      and CORE_UP.search(r.get("cls") or "")],
                     key=lambda rx: -rx[1])
        for r, _ in ups[:3]:
            p = pm[r.get("base_def") or r.get("name")]
            old = self.rows_of(out, p)
            for _ in range(self.bc["samples"]):
                got = self.redraw(p)
                if not got:
                    break
                o2 = self.replace(list(out), old, None, None, got[1])
                s2 = self.score(o2)
                if any(x >= need for r2, _, x in s2["parts"] if any(r2 is y for y in got[1])):
                    for r in got[1]:
                        r["bal"] = "boosted"
                    self.log.append("boost %s" % p["cls"])
                    return self.replace(out, old, p, got[0], got[1])
        return None


def shape(ctx, rng, out, R, recipe):
    """Entry point from pipeline.roll_attributes. Returns the shaped rows; records the tier and the
    final power in recipe['_balance'] (summary.json 'recipe')."""
    bc = cfg(ctx.cfg)
    if not bc.get("enabled", True) or recipe.get("balance") is False or recipe.get("force"):
        return out
    tier = recipe.get("tier") or draw_tier(rng, bc, R["item_class"])
    sh = Shaper(ctx, rng, bc, R)
    before = sh.score(out)["P"]
    out, ok = sh.run(out, tier)
    after = sh.score(out)
    recipe["_balance"] = dict(tier=tier, in_band=ok, P_rolled=round(before, 2), P=round(after["P"], 2),
                              steps=sh.log)
    return out
