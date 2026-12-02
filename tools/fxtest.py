"""Test-server checks for the cosmetic effects (tools/effects.py), on the ISOLATED LAN copy of the TF2C test
server (enginetest/: same 5205 server.dll as live, 127.0.0.1, per-run RCON password, no client, no Steam, IDLE
priority, killed afterwards) - the sigtest.py pattern, own port.

Every effect value goes on a matching stock donor as a test item (a visuals effect as the item's visuals key).
With tf_forced_holiday 2 (Halloween, so the spell code paths run):
  probe  bots frozen (nb_stop): each item is handed out and its attribute read back (GetAttribute);
         flamethrower m_bHasHalloweenSpell with the holiday on / off; kills through TakeDamageCustom with
         the effect weapon -> player_death death_flags + the tf_ragdoll's m_bGoldRagdoll / m_bIceRagdoll /
         m_bBecomeAsh / m_iDamageCustom; rockets / pipes fired with every explosive item
  crash  bots fight while every item rotates through them (EX_Round) for --minutes
Pass per effect = held + attribute read back + no crash / script / schema / particle error lines; kill
effects also need their ragdoll / death flag evidence. Writes analysis/effects_test.json and
analysis/effects_verify.json (status per effect key, read by effects.status_of).

  python -I fxtest.py [--minutes 6]
"""
import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import sigtest as ST  # noqa: E402  (first: puts tf2cc's kv on the path)
import effects as FX  # noqa: E402
import kv  # noqa: E402

ST.PORT = 27987                     # own port (sigtest uses 27983)
BOGUS = "customslop_fx_no_such_particle"

FX_NUT = r'''
function L(s) { printl("FXPROBE " + s); }
function Bot(cls, team) {
    local p = null; local dead = null;
    while (p = Entities.FindByClassname(p, "player")) {
        if (p.GetPlayerClass() != cls || p.GetTeam() != team) continue;
        if (p.IsAlive()) return p;
        dead = p;
    }
    if (dead) { dead.ForceRespawn(); if (dead.IsAlive()) return dead; }
    return null;
}
function ByDef(p, di) {
    for (local i = 0; i < 48; i++) {
        local x = NetProps.GetPropEntityArray(p, "m_hMyWeapons", i);
        if (x && NetProps.GetPropInt(x, "m_AttributeManager.m_Item.m_iItemDefinitionIndex") == di) return x;
    }
    return null;
}
::FX_A <- null; ::FX_W <- null; ::FX_V <- null;
function FX_Give(tag, di, cls, team) {
    ::FX_A = Bot(cls, team);
    if (!FX_A) { L(tag + " nobot"); return null; }
    FX_A.GenerateAndWearItem("customslop_sigtest_" + di);
    ::FX_W = ByDef(FX_A, di);
    if (FX_W) FX_A.Weapon_Switch(FX_W);
    return FX_W;
}
function FX_Check(tag, di, cls, aname) {
    local w = FX_Give(tag, di, cls, 2);
    if (!w) { L(tag + " held -1"); return; }
    local v = (aname != "") ? w.GetAttribute(aname, -12345.0) : 0;
    L(tag + " held " + di + " class " + w.GetClassname() + " attr " + v);
}
function FX_Flame(tag, di) {
    local w = FX_Give(tag, di, 7, 2);
    if (!w) { L(tag + " flame noweapon"); return; }
    L(tag + " flame spell " + NetProps.GetPropBool(w, "m_bHasHalloweenSpell"));
}
function FX_ClearRags() { local e = null; while (e = Entities.FindByClassname(e, "tf_ragdoll")) e.Kill(); }
function FX_Kill(tag, di, cls, vcls, custom) {
    FX_ClearRags();
    local w = FX_Give(tag, di, cls, 2);
    ::FX_V = Bot(vcls, 3);
    if (!w || !FX_V) { L(tag + " kill setup failed"); return; }
    FX_V.SetAbsOrigin(FX_A.GetOrigin() + Vector(80, 0, 0));
    L(tag + " kill with " + w.GetClassname());
    // inflictor = the attacking player, as for a real melee hit (the backstab ice ragdoll needs it)
    FX_V.TakeDamageCustom(FX_A, FX_A, w, Vector(0, 0, 0), FX_V.GetOrigin(), 5000.0, 128, custom);
}
function FX_Rag(tag) {
    local e = null; local n = 0;
    while (e = Entities.FindByClassname(e, "tf_ragdoll")) {
        n++;
        L(tag + " ragdoll gold " + NetProps.GetPropBool(e, "m_bGoldRagdoll") + " ice " + NetProps.GetPropBool(e, "m_bIceRagdoll")
          + " ash " + NetProps.GetPropBool(e, "m_bBecomeAsh") + " dmgcustom " + NetProps.GetPropInt(e, "m_iDamageCustom"));
    }
    if (n == 0) L(tag + " ragdoll none");
}
function FX_Fire(tag, di, cls, pitch) {
    local w = FX_Give(tag, di, cls, 2);
    if (!w) { L(tag + " fire noweapon"); return; }
    FX_A.SnapEyeAngles(QAngle(pitch, 0, 0));
    w.PrimaryAttack();
    L(tag + " fired " + w.GetClassname());
}
function FX_Respawn() { local p = null; while (p = Entities.FindByClassname(p, "player")) p.ForceRespawn(); }
'''
# last: if this engine lacks the event helper, everything above is already defined
FX_EVENTS = r'''
::FXH <- {
    function OnGameEvent_player_death(params) {
        printl("FXPROBE death weapon_def " + params.weapon_def_index + " flags " + params.death_flags + " customkill " + params.customkill);
    }
};
__CollectGameEventCallbacks(FXH);
'''

KILL = {"gold_ragdoll", "ash_ragdoll", "plasma_ragdoll", "exorcism", "ice_backstab"}


def donors_for(PL, ctx, e, n=2):
    """Stock TF2C donors whose item class suits the effect, distinct item classes, preferring bot classes."""
    out, seen, fams = [], set(), set()
    ds = sorted(ctx.donors, key=lambda d: ({"tf2c": 0}.get(d["src"], 1), d["id"]))
    for spread in (True, False):                 # first one per weapon family (melee, hitscan, rocket, ...)
        for d in ds:
            ic = d["kv"].get("item_class") or ""
            if d["src"] != "tf2c" or ic in seen or not re.search(e["req"], ic) or (spread and d["fam"] in fams):
                continue
            if e.get("not_req") and re.search(e["not_req"], ic):
                continue
            cls = ST.class_for(PL, ctx, d)
            if cls is None:
                continue
            seen.add(ic)
            fams.add(d["fam"])
            out.append((d, cls))
            if len(out) >= n:
                return out
    return out


def build(PL, ctx):
    sch = ST.Schema(ctx)
    cases = []

    def add(e, d, cls, v, tag_extra=""):
        if e["kind"] == "attr":
            attrs = [(e["name"], FX.CLS[e["name"]], v)]
        else:
            attrs = []
        di = sch.item(d, cls, attrs, "%d" % (ST.ITEM0 + len(sch.items)))
        if e["kind"] == "visual":
            it = sch.items[-1][1]
            vis = kv.KV()
            vis.add(e["vkey"], str(v))
            it.add("visuals", vis)
        cases.append(dict(key=e["key"], value=v, defindex=di, cls=cls, slot=d["slot"], item_class=d["kv"].get("item_class"),
                          donor="%s:%s" % (d["src"], d["id"]), kind=e["kind"], attr=e.get("name", ""), extra=tag_extra))
    for e in FX.EFFECTS:
        ds = donors_for(PL, ctx, e, 3)
        for i in range(max(len(e["values"]), len(ds))):      # every value, every donor kind at least once
            d, cls = ds[i % len(ds)]
            add(e, d, cls, e["values"][i % len(e["values"])][0])
    # controls: stock weapons without any effect (kill evidence baseline) and a bogus particle name
    for e_key in ("gold_ragdoll", "ice_backstab"):
        d, cls = donors_for(PL, ctx, FX.BY_KEY[e_key], 1)[0]
        di = sch.item(d, cls, [], "%d" % (ST.ITEM0 + len(sch.items)))
        cases.append(dict(key="_control", value=None, defindex=di, cls=cls, slot=d["slot"], item_class=d["kv"].get("item_class"),
                          donor="%s:%s" % (d["src"], d["id"]), kind="attr", attr="", extra=e_key))
    d, cls = donors_for(PL, ctx, FX.BY_KEY["melee_hit_particle"], 1)[0]
    add(FX.BY_KEY["melee_hit_particle"], d, cls, BOGUS, "bogus")
    cases[-1]["key"] = "_bogus_particle"
    d, cls = donors_for(PL, ctx, FX.BY_KEY["explosion"], 1)[0]
    add(FX.BY_KEY["explosion"], d, cls, BOGUS, "bogus")
    cases[-1]["key"] = "_bogus_explosion"
    return sch, cases


def run(minutes):
    PL, ctx = ST.ctx_()
    sch, cases = build(PL, ctx)
    by = {}
    for c in cases:
        by.setdefault(ST.CLSIDX[c["cls"]], []).append("[%d, %d, %d]" % (c["defindex"], ST.SLOTN.get(c["slot"], 0), c["defindex"]))
    nut = FX_NUT + ST.CRASH_NUT + "::EX_ITEMS <- {\n" + ",\n".join(
        "[%d] = [%s]" % (k, ", ".join(v)) for k, v in sorted(by.items())) + "\n};\n" + FX_EVENTS
    p, r, cfgp, log = ST.start(sch.text(), nut, "customslop_sigtest.cfg", 24)
    resp, res = [], dict(items=len(cases), died=False, alive_checks=0, alive_failures=0)

    def S(c, wait=0.0):
        if p.poll() is not None:
            raise RuntimeError("server died before: %s" % c)
        try:
            resp.append(r.cmd(c) or "")
        except Exception as ex:
            resp.append("RCONFAIL %s %r" % (c, ex))
        if wait:
            time.sleep(wait)
    try:
        S("sv_cheats 1")
        S("tf_forced_holiday 2")
        S("script_execute customslop_sigtest")
        for team in ("red", "blue"):
            for c in ST.BOTCLASS.values():
                S("tf_bot_add 1 %s %s easy" % (c, team))
        time.sleep(15)
        S("nb_stop 1")
        S("script FX_Respawn()", 3)
        # a) every item handed out, attribute read back
        for c in cases:
            S('script FX_Check("c%d", %d, %d, "%s")' % (c["defindex"], c["defindex"], ST.CLSIDX[c["cls"]], c["attr"]), 0.15)
        S("script FX_Respawn()", 3)
        # b) flamethrower spell flag, holiday on / off
        for c in cases:
            if c["key"] == "halloween_fire" and "flamethrower" in c["item_class"]:
                S('script FX_Flame("f%d_h2", %d)' % (c["defindex"], c["defindex"]), 0.5)
                S("tf_forced_holiday 0")
                S("script FX_Respawn()", 2.5)
                S('script FX_Flame("f%d_h0", %d)' % (c["defindex"], c["defindex"]), 0.5)
                S("tf_forced_holiday 2")
                S("script FX_Respawn()", 2.5)
        # c) kills with the effect weapon -> death flags + ragdoll
        bs = "Constants.ETFDmgCustom.TF_DMG_CUSTOM_BACKSTAB"
        for c in cases:
            if c["key"] in KILL or c["key"] == "_control":
                knife = "knife" in (c["item_class"] or "")
                vcls = 6 if ST.CLSIDX[c["cls"]] != 6 else 3
                S('script FX_Kill("k%d", %d, %d, %d, %s)' % (c["defindex"], c["defindex"], ST.CLSIDX[c["cls"]], vcls,
                                                           bs if knife else "0"), 0.3)
                S('script FX_Rag("k%d")' % c["defindex"], 0.2)
                S("script FX_Respawn()", 2.5)
        # d) fire every explosive / trail / muzzle / tracer item once (looking down: explodes at the feet)
        for c in cases:
            if c["key"] in ("pumpkin_bombs", "explosion", "trail", "muzzle", "tracer", "always_tracer", "_bogus_explosion"):
                S('script FX_Fire("x%d", %d, %d, 60)' % (c["defindex"], c["defindex"], ST.CLSIDX[c["cls"]]), 0.6)
            if p.poll() is not None:
                break
        S("script FX_Respawn()", 3)
        # e) bots fight while items rotate
        S("nb_stop 0")
        end = time.time() + minutes * 60
        while time.time() < end:
            if p.poll() is not None:
                res["died"] = True
                break
            try:
                resp.append(r.cmd("script EX_Round()") or "")
                res["alive_checks"] += 1
            except Exception:
                res["alive_failures"] += 1
            time.sleep(3)
        res["exit_code_during_run"] = p.poll()
        try:
            res["final_status"] = (r.cmd("status") or "")[:200]
        except Exception as ex:
            res["final_status"] = "rcon failed: %r" % ex
    except RuntimeError as ex:
        res["died"] = str(ex)
    finally:
        ST.stop(p, cfgp, r)
    txt = open(log, encoding="utf-8", errors="replace").read() if os.path.exists(log) else ""
    allt = txt + "\n" + "\n".join(x for x in resp if isinstance(x, str))
    finish(res, cases, txt, allt)


def finish(res, cases, txt, allt):
    lines = []
    for l in allt.splitlines():
        if "FXPROBE " in l:
            s = l.split("FXPROBE ", 1)[1].strip()
            if s not in lines:
                lines.append(s)
    res["probe_lines"] = lines
    res["bad_lines"] = [l for l in txt.splitlines() if ST.BAD.search(l)][:60]
    res["particle_lines"] = [l for l in txt.splitlines() if re.search(r"particle", l, re.I)][:60]
    res["script_errors"] = [l for l in allt.splitlines() if "AN ERROR HAS OCCURRED" in l or "does not exist" in l
                            or "wrong number" in l][:20]
    gave = re.findall(r"SIGROUND gave (\d+) to \d+ held (-?\d+)", allt)
    rot_held = {int(g) for g, h in gave if g == h}
    deaths = [l for l in lines if l.startswith("death ")]
    for c in cases:
        di = c["defindex"]
        chk = next((l for l in lines if l.startswith("c%d held" % di)), "")
        m = re.search(r"held (-?\d+) class (\S+) attr (\S+)", chk)
        c["held"] = bool(m and int(m.group(1)) == di)
        c["held_in_fight"] = di in rot_held
        c["attr_read"] = m.group(3) if m else None
        c["probe"] = [l for l in lines if re.match(r"[kfx]%d(_h\d)? " % di, l)]
        if c["key"] in KILL or c["key"] == "_control":
            c["deaths"] = [l for l in deaths if " weapon_def %d " % di in l]
    ok_run = not res["died"] and not res["alive_failures"] and not res["bad_lines"] and res.get("exit_code_during_run") is None
    res["ok_run"] = ok_run
    status, why = {}, {}
    for e in FX.EFFECTS:
        cs = [c for c in cases if c["key"] == e["key"]]
        held = all(c["held"] for c in cs)
        read = all(c["attr_read"] not in (None, "-12345") for c in cs) if e["kind"] == "attr" and not e.get("string") else held
        ev = True
        notes = []
        if e["key"] in ("gold_ragdoll", "ash_ragdoll", "plasma_ragdoll", "ice_backstab"):
            prop = {"gold_ragdoll": "gold true", "ice_backstab": "ice true", "ash_ragdoll": "ash true"}.get(e["key"])
            for c in cs:
                rag = " ".join(c["probe"])
                if prop:
                    ev = ev and prop in rag
                else:
                    ev = ev and bool(re.search(r"dmgcustom (\d+)", rag))
                notes.append(rag[-160:])
            if e["key"] == "gold_ragdoll":
                fl = [int(re.search(r"flags (\d+)", l).group(1)) for c in cs for l in c.get("deaths", [])]
                ev = ev and any(f & 0x400 for f in fl)
                notes.append("death_flags %s" % fl)
        if e["key"] == "halloween_fire":
            fl = [l for c in cs for l in c["probe"] if "flame spell" in l]
            ev = any("_h2 flame spell true" in l for l in fl) and any("_h0 flame spell false" in l for l in fl)
            notes += fl
        ok = ok_run and held and read and ev
        st = ("verified" if e["side"] != "client" else "client_only") if ok else "needs_test"
        status[e["key"]] = st
        why[e["key"]] = dict(held=held, attr_read=read, evidence=ev, notes=notes[:6],
                             values=[(c["value"], c["held"], c["attr_read"], c["held_in_fight"]) for c in cs])
    res["cases"] = cases
    json.dump(res, open(os.path.join(ROOT, "analysis", "effects_test.json"), "w"), indent=1, default=str)
    json.dump(dict(date=time.strftime("%Y-%m-%d"), ok_run=ok_run, status=status, detail=why),
              open(FX.VERIFY_PATH, "w"), indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items() if k not in ("cases", "probe_lines")}, indent=1, default=str)[:4000])
    print("\n".join(lines[:300]))
    for k, s in status.items():
        print("%-20s %-12s %s" % (k, s, json.dumps(why[k], default=str)[:300]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=6)
    a = ap.parse_args()
    run(a.minutes)


if __name__ == "__main__":
    main()
