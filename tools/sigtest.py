"""Test-server checks for the signature stats (tools/signature.py), on the ISOLATED LAN copy of the TF2C
test server (enginetest/: same 5205 server.dll as live, 127.0.0.1, per-run RCON password, no client,
no Steam, IDLE priority, minimised console, killed afterwards) - the extremetest.py pattern.

  --mode crash   every signature entry at both ends of its range (each variant) on its kind's stock
                 donor, handed to bots of a class that can use it while the bots fight; pass = the
                 server stays up, every item handed out, no crash / overflow / schema / KeyValues error
  --mode probe   behaviour probes (VScript, bots frozen with nb_stop): ETFCond table, medigun
                 set_charge_type 0..6 (+ a medigun on a Soldier), sticky mine flags, rocket_lifetime on
                 the rocket launcher and flare gun, set_detonate_mode 2/3 on the grenade launcher,
                 mod_set_fire_arrows, umbrella boost variants + cooldown, lunchbox modes / addcond

Writes analysis/signature_crash.json / analysis/signature_probe.json (raw); tools/sigverify.py
turns them into analysis/signature_verify.json.

  python -I sigtest.py --mode crash [--minutes 10]
  python -I sigtest.py --mode probe
"""
import argparse
import copy
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import apply as A  # noqa: E402
import enginetest as ET  # noqa: E402
import kv  # noqa: E402
import signature as SIG  # noqa: E402

PORT = 27983
ITEM0 = 28100            # test-only item defindexes (isolated server only)
ATTR0 = 28000            # test-only attribute definition ids
BOTCLASS = {"Scout": "scout", "Soldier": "soldier", "Pyro": "pyro", "Demoman": "demoman", "Heavy": "heavyweapons",
            "Engineer": "engineer", "Medic": "medic", "Sniper": "sniper", "Spy": "spy"}
CLSIDX = {"Scout": 1, "Sniper": 2, "Soldier": 3, "Demoman": 4, "Medic": 5, "Heavy": 6, "Pyro": 7, "Spy": 8, "Engineer": 9}
SLOTN = {"primary": 0, "secondary": 1, "melee": 2}
BAD = re.compile(r"crash|Reliable buffer overflow|SZ_GetSpace|ED_Alloc|no free edicts|Item schema load failed|"
                 r"KeyValues Error|Host_Error|Segmentation|exception|overflowed|did not match any attribute|"
                 r"could not parse value", re.I)
# cond ids used in test values before the ETFCond dump confirms them (TF2 numbering)
GUESS_CONDS = {"TF_COND_SPEED_BOOST": 32, "TF_COND_OFFENSEBUFF": 16}
KEEP = ("item_class", "item_slot", "item_quality", "model_player", "model_world", "attach_to_hands", "anim_slot",
        "item_type_name", "item_name", "static_attrs")


def ctx_():
    import slopqueue as Q
    import pipeline as PL
    c = copy.deepcopy(Q.cfg())
    c["_attr_registry"], c["_used_hues"] = {}, []
    return PL, PL.Ctx(c)


def donor_for(PL, ctx, kind):
    ds = [d for d in ctx.donors if SIG.KIND_OF(d["kv"].get("item_class")) == kind]
    ds.sort(key=lambda d: ({"tf2c": 0, "aprilfools": 1}.get(d["src"], 2), d["id"]))
    return ds[0] if ds else None


def class_for(PL, ctx, d, e=None):
    el = [c for c, _ in PL.eligible(ctx, d) if c in BOTCLASS]
    if e and e.get("classes"):
        el = [c for c in el if c in e["classes"]]
    home = [c for c in d["classes"] if c in el]
    return (home or el or [None])[0]


def resolve_test(v, conds=None):
    if not isinstance(v, str) or "{" not in v:
        return v
    t = dict(GUESS_CONDS)
    t.update(conds or {})
    return re.sub(r"\{([A-Z0-9_]+)\}", lambda m: str(t.get(m.group(1), -1)), v)


class Schema:
    """Test schema: the live tf2cc base + test attribute definitions + test items."""

    def __init__(self, ctx):
        self.ctx, self.attrs, self.items, self.ids = ctx, {}, [], {}
        info, _ = ctx._attr_info()
        self.stock = info

    def attr_def(self, name, cls, fmt, effect, text, hidden, string):
        if name.lower() in self.stock or name in self.attrs:
            return name
        self.attrs[name] = dict(id=ATTR0 + len(self.attrs), cls=cls, fmt=fmt, effect=effect, text=text, hidden=hidden,
                                string=string)
        return name

    def sig_attrs(self, e, v, vi):
        """[(definition name, attribute_class, value)] for one entry at one value."""
        if e["pool"]:
            out = [(e["pool"], e["cls"], v)]
        else:
            out = [(self.attr_def(SIG.def_name(e, vi), e["cls"], e["fmt"], e["effect"], SIG.text_of(e, vi), False,
                                  e["string"]), e["cls"], v)]
        for c2, v2, s2 in e["extra"]:
            out.append((self.attr_def("customslop sigx %s" % c2, c2, "value_is_additive", "neutral", "", True, s2), c2, v2))
        return out

    def item(self, d, cls, attrs, tag):
        di = ITEM0 + len(self.items)
        it = kv.KV()
        it.add("name", "customslop_sigtest_%s" % tag)
        for key in KEEP:
            vv = d["kv"].get(key)
            if vv is not None:
                it.add(key, vv)
        ubc = kv.KV()
        ubc.add(cls, "1")
        it.add("used_by_classes", ubc)
        at = kv.KV()
        own = d["kv"].get("attributes")
        names = set()
        for an, av in (own.pairs if isinstance(own, kv.KV) else ()):
            if an.lower() in self.stock and isinstance(av, kv.KV):
                at.add(an, av)
                names.add(an.lower())
        for an, ac, v in attrs:
            if an.lower() in names:
                at.pairs = [(k, x) for k, x in at.pairs if k.lower() != an.lower()]
            b = kv.KV()
            b.add("attribute_class", ac)
            b.add("value", str(v))
            at.add(an, b)
        it.add("attributes", at)
        self.items.append((di, it))
        self.ids[tag] = di
        return di

    def text(self):
        base_rel, text = A.base_schema(ET.LIVE)
        text = text.decode("utf-8", errors="replace")
        NL = chr(10)
        frag_i = "".join('"%d"%s{%s%s}%s' % (di, NL, NL, kv.dump(it, 1), NL) for di, it in self.items)
        rows = []
        for n, r in sorted(self.attrs.items(), key=lambda x: x[1]["id"]):
            b = ['"%d"' % r["id"], "{", '\t"name"\t"%s"' % n, '\t"attribute_class"\t"%s"' % r["cls"],
                 '\t"description_string"\t"%s"' % r["text"], '\t"description_format"\t"%s"' % r["fmt"],
                 '\t"effect_type"\t"%s"' % r["effect"], '\t"hidden"\t"%d"' % (1 if r["hidden"] else 0),
                 '\t"stored_as_integer"\t"0"']
            if r["string"]:
                b.append('\t"attribute_type"\t"string"')
            b.append("}")
            rows.append(NL.join(b))
        frag_a = NL.join(rows) + NL
        secs, _ = A._blocks(text)
        for sec, frag in sorted((("items", frag_i), ("attributes", frag_a)), key=lambda x: -secs[x[0]][1]):
            at_ = secs[sec][1] - 1
            text = text[:at_] + frag + text[at_:]
        return text.encode("utf-8")


# ---------------------------------------------------------------- server
def start(schema_bytes, nut, cfgname, maxplayers=24):
    cdir = os.path.join(ET.GAME, "custom", "customslop_test")
    shutil.rmtree(cdir, ignore_errors=True)
    os.makedirs(os.path.join(cdir, "scripts", "items"))
    open(os.path.join(cdir, "scripts", "items", "custom_items_game.txt"), "wb").write(schema_bytes)
    os.makedirs(os.path.join(ET.GAME, "scripts", "vscripts"), exist_ok=True)
    open(os.path.join(ET.GAME, "scripts", "vscripts", "customslop_sigtest.nut"), "w").write(nut)
    pw = secrets.token_hex(12)
    cfgp = os.path.join(ET.GAME, "cfg", cfgname)
    open(cfgp, "w").write("\n".join(["sv_lan 1", "sv_cheats 1", "tf_allow_server_hibernation 0", "tf_bot_quota 0",
                                     "tf_bot_join_after_player 0", "mp_timelimit 0", "mp_winlimit 0",
                                     "mp_waitingforplayers_cancel 1", "mp_teams_unbalance_limit 0",
                                     "mp_autoteambalance 0", "mp_respawnwavetime 0", 'rcon_password "%s"' % pw,
                                     "script_execute customslop_sigtest", ""]))
    log = os.path.join(ET.GAME, "console.log")
    if os.path.exists(log):
        os.remove(log)
    cmd = [os.path.join(ET.ET, "srcds_win64.exe"), "-game", ET.GAME, "-console", "-insecure", "-nomaster", "-nocrashdialog",
           "-condebug", "-usercon", "-nohltv", "+sv_lan", "1", "+ip", "127.0.0.1", "+hostport", str(PORT), "+clientport",
           str(PORT - 1), "+tv_enable", "0", "+maxplayers", str(maxplayers), "+servercfgfile", cfgname, "+map", "ctf_2fort"]
    p = subprocess.Popen(cmd, cwd=ET.ET, creationflags=subprocess.CREATE_NEW_CONSOLE | 0x40,   # IDLE priority
                         startupinfo=ET.quiet_console())                                  # minimised, no focus
    t0 = time.time()
    while not (os.path.exists(log) and "SV_ActivateServer" in open(log, encoding="utf-8", errors="replace").read()):
        if p.poll() is not None or time.time() - t0 > 180:
            stop(p, cfgp)
            raise RuntimeError("server did not start")
        time.sleep(2)
    time.sleep(4)
    return p, ET.Rcon(PORT, pw), cfgp, log


def stop(p, cfgp, r=None):
    try:
        if r is not None:
            r.cmd("quit")
            p.wait(timeout=30)
    except Exception:
        pass
    if p.poll() is None:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=ET.NO_WINDOW)
    open(cfgp, "w").write("// rcon password removed after the run\n")
    shutil.rmtree(os.path.join(ET.GAME, "custom", "customslop_test"), ignore_errors=True)


# ---------------------------------------------------------------- crash mode
CRASH_NUT = r'''
function EX_Log(s) { printl("SIGROUND " + s); }
function EX_Slot(p, s) {
    for (local i = 0; i < 48; i++) {
        local w = NetProps.GetPropEntityArray(p, "m_hMyWeapons", i);
        if (w && w.GetSlot() == s) return w;
    }
    return null;
}
::EX_I <- {};
function EX_Round() {
    local p = null;
    while (p = Entities.FindByClassname(p, "player")) {
        if (!p.IsAlive()) continue;
        local c = p.GetPlayerClass();
        if (!(c in EX_ITEMS)) continue;
        local L = EX_ITEMS[c];
        local k = p.entindex();
        if (!(k in EX_I)) EX_I[k] <- 0;
        local e = L[EX_I[k] % L.len()];
        EX_I[k] = EX_I[k] + 1;
        p.GenerateAndWearItem("customslop_sigtest_" + e[0]);
        local w = null;                       // by item definition (a Spy's slot 1 is the sapper)
        for (local i = 0; i < 48; i++) {
            local x = NetProps.GetPropEntityArray(p, "m_hMyWeapons", i);
            if (x && NetProps.GetPropInt(x, "m_AttributeManager.m_Item.m_iItemDefinitionIndex") == e[2]) w = x;
        }
        if (!w) w = EX_Slot(p, e[1]);
        if (w) p.Weapon_Switch(w);
        local got = w ? NetProps.GetPropInt(w, "m_AttributeManager.m_Item.m_iItemDefinitionIndex") : -1;
        EX_Log("gave " + e[2] + " to " + c + " held " + got);
    }
}
'''


def crash(minutes, keys=None):
    PL, ctx = ctx_()
    sch = Schema(ctx)
    cases = []
    for kind, e in SIG.all_entries():
        if keys and e["key"] not in keys:
            continue
        d = donor_for(PL, ctx, kind)
        if d is None:
            continue
        cls = class_for(PL, ctx, d, e)
        if keys and cls == "Spy":       # a Spy's slot-1 weapon is the sapper: the switch never reached the item
            cls = next((c for c, _ in PL.eligible(ctx, d) if c in BOTCLASS and c != "Spy"), cls)
        if cls is None:
            cases.append(dict(key=e["key"], skipped="no bot class can use the %s donor" % kind))
            continue
        if e["variants"]:
            vals = [(resolve_test(v), i) for i, (v, _) in enumerate(e["variants"])]
        else:
            vals = [(x, None) for x in sorted({e["v"][0], e["v"][1]})]
        for v, vi in vals:
            tag = "%d" % (ITEM0 + len(sch.items))
            di = sch.item(d, cls, sch.sig_attrs(e, v, vi), tag)
            cases.append(dict(key=e["key"], kind=kind, cls=cls, value=v, defindex=di, donor="%s:%s" % (d["src"], d["id"]),
                              slot=d["slot"], status=SIG.status_of(e)))
    by = {}
    for c in cases:
        if "defindex" in c:
            by.setdefault(CLSIDX[c["cls"]], []).append("[%d, %d, %d]" % (c["defindex"], SLOTN.get(c["slot"], 0), c["defindex"]))
    nut = CRASH_NUT + "::EX_ITEMS <- {\n" + ",\n".join("[%d] = [%s]" % (k, ", ".join(v)) for k, v in sorted(by.items())) + "\n};\n"
    p, r, cfgp, log = start(sch.text(), nut, "customslop_sigtest.cfg", 24)
    res = dict(items=sum(1 for c in cases if "defindex" in c), cases=cases, alive_checks=0, alive_failures=0, died=False)
    resp = []
    try:
        r.cmd("sv_cheats 1")
        resp.append(r.cmd("script_execute customslop_sigtest") or "")
        for team in ("red", "blue"):
            for c in BOTCLASS.values():
                r.cmd("tf_bot_add 1 %s %s" % (c, team))
        time.sleep(15)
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
            res["final_status"] = (r.cmd("status") or "")[:300]
        except Exception as ex:
            res["final_status"] = "rcon failed: %r" % ex
    finally:
        stop(p, cfgp, r)
    txt = open(log, encoding="utf-8", errors="replace").read() if os.path.exists(log) else ""
    txt += chr(10) + chr(10).join(x for x in resp if isinstance(x, str))
    gave = re.findall(r"SIGROUND gave (\d+) to \d+ held (-?\d+)", txt)
    held = {int(g) for g, h in gave if g == h}
    for c in cases:
        if "defindex" in c:
            c["held"] = c["defindex"] in held
    res["handed_out"] = len({g for g, _ in gave})
    res["held_ok"] = len(held)
    res["never_held"] = sorted({c["defindex"] for c in cases if "defindex" in c} - held)
    res["script_errors"] = [l for l in txt.splitlines() if "AN ERROR HAS OCCURRED" in l or "wrong number" in l][:10]
    res["bad_lines"] = [l for l in txt.splitlines() if BAD.search(l)][:60]
    res["ok"] = not res["died"] and not res["alive_failures"] and not res["bad_lines"] and res["exit_code_during_run"] is None
    json.dump(res, open(os.path.join(ROOT, "analysis", "signature_crash%s.json" % ("_rerun" if keys else "")), "w"),
              indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items() if k != "cases"}, indent=1, default=str))


# ---------------------------------------------------------------- probe mode
PROBE_NUT = r'''
function L(s) { printl("SIGPROBE " + s); }
function Bot(cls, team) {
    local p = null;
    while (p = Entities.FindByClassname(p, "player"))
        if (p.IsAlive() && p.GetPlayerClass() == cls && p.GetTeam() == team) return p;
    return null;
}
function Slot(p, s) {
    for (local i = 0; i < 48; i++) {
        local w = NetProps.GetPropEntityArray(p, "m_hMyWeapons", i);
        if (w && w.GetSlot() == s) return w;
    }
    return null;
}
function Conds(p) { local s = ""; for (local i = 0; i < 160; i++) if (p.InCond(i)) s += i + ","; return s; }
function Give(p, n, s) {
    p.GenerateAndWearItem("customslop_sigtest_" + n);
    local w = Slot(p, s);
    if (w) p.Weapon_Switch(w);
    local got = w ? NetProps.GetPropInt(w, "m_AttributeManager.m_Item.m_iItemDefinitionIndex") : -1;
    return w;
}
function Dir(y) { local r = y * PI / 180.0; return Vector(cos(r), sin(r), 0); }
function Free(p) {
    local eye = p.EyePosition(); local best = 0; local by = 0;
    for (local y = 0; y < 360; y += 15) {
        local f = TraceLine(eye, eye + Dir(y) * 3000, p) * 3000;
        if (f > best) { best = f; by = y; }
    }
    return [by, best];
}
::P_Y <- 0;
function GoOpen(p) {
    local r = Free(p);
    for (local i = 0; i < 6 && r[1] < 1400; i++) {
        p.SetAbsOrigin(p.GetOrigin() + Dir(r[0]) * (r[1] - 100));
        r = Free(p);
    }
    ::P_Y = r[0];
    L("open " + p.GetOrigin() + " yaw " + r[0] + " free " + r[1]);
}
function Place(a, b, dist, side) {
    local d = Dir(P_Y); local s = Dir(P_Y + 90);
    b.SetAbsOrigin(a.GetOrigin() + d * dist + s * side);
    b.SetAbsVelocity(Vector(0, 0, 0));
}
function Face(a, pitch) { a.SnapEyeAngles(QAngle(pitch, P_Y, 0)); }
function FaceAt(a, b) {
    local v = (b.GetOrigin() + Vector(0, 0, 40)) - a.EyePosition();
    local yaw = atan2(v.y, v.x) * 180 / PI;
    local pitch = -atan2(v.z, sqrt(v.x * v.x + v.y * v.y)) * 180 / PI;
    a.SnapEyeAngles(QAngle(pitch, yaw, 0));
}
::P_W <- null; ::P_A <- null; ::P_B <- null; ::P_PROJ <- null;
function Projs(cls, owner) {
    local s = 0; local e = null; local first = null;
    while (e = Entities.FindByClassname(e, cls)) {
        local o = NetProps.HasProp(e, "m_hThrower") ? NetProps.GetPropEntity(e, "m_hThrower") : e.GetOwner();
        if (o == owner || owner == null) { s++; if (!first) first = e; }
    }
    ::P_PROJ = first;
    return s;
}
// ---- conds
function P_Conds() {
    local s = ""; local n = 0;
    foreach (k, v in Constants.ETFCond) { s += k + "=" + v + ";"; n++; if (n % 12 == 0) { L("conds " + s); s = ""; } }
    L("conds " + s);
}
// ---- medigun
function P_Med(tag, cls, team) {
    ::P_A = Bot(cls, team); ::P_W = Give(P_A, tag, 1);
    L(tag + " give " + (P_W ? P_W.GetClassname() : "none") + " conds " + Conds(P_A));
}
function P_MedPop(tag) {
    NetProps.SetPropFloat(P_W, "m_flChargeLevel", 1.0);
    P_W.SecondaryAttack();
    L(tag + " popped release " + NetProps.GetPropBool(P_W, "m_bChargeRelease"));
}
function P_MedCheck(tag) {
    L(tag + " check conds " + Conds(P_A) + " charge " + NetProps.GetPropFloat(P_W, "m_flChargeLevel") + " release " + NetProps.GetPropBool(P_W, "m_bChargeRelease") + " alive " + P_A.IsAlive());
}
// ---- generic projectile fire
function P_Arm(tag, cls, team, slot) {
    ::P_A = Bot(cls, team); GoOpen(P_A); ::P_W = Give(P_A, tag, slot);
    L(tag + " give " + (P_W ? P_W.GetClassname() : "none"));
}
function P_Target(cls, team, dist, side) {
    ::P_B = Bot(cls, team); Place(P_A, P_B, dist, side); P_B.SetHealth(P_B.GetMaxHealth());
    for (local i = 0; i < 160; i++) if (P_B.InCond(i) && i != 3) P_B.RemoveCond(i);
}
function P_Fire(tag, pitch) { Face(P_A, pitch); P_W.PrimaryAttack(); L(tag + " fired"); }
function P_Look(tag, pcls) {
    local n = Projs(pcls, P_A);
    local s = tag + " t " + Time() + " " + pcls + " n " + n;
    if (P_PROJ) {
        s += " model " + P_PROJ.GetModelName();
        foreach (pr in ["m_bTouched", "m_iType", "m_bArrowAlight", "m_bCritical", "m_iDeflected"])
            if (NetProps.HasProp(P_PROJ, pr)) s += " " + pr + " " + NetProps.GetPropInt(P_PROJ, pr);
        s += " pos " + P_PROJ.GetOrigin();
    }
    if (P_B) s += " | target hp " + P_B.GetHealth() + " conds " + Conds(P_B) + " alive " + P_B.IsAlive();
    s += " | self hp " + P_A.GetHealth();
    L(s);
}
function P_Alt(tag) { P_W.SecondaryAttack(); L(tag + " alt"); }
function P_Step(tag) { if (P_PROJ && P_B) { P_B.SetAbsOrigin(P_PROJ.GetOrigin() + Vector(0, 0, 4)); L(tag + " stepped"); } }
// ---- umbrella
function P_Umb(tag, team_b) {
    ::P_A = Bot(3, 2); GoOpen(P_A); ::P_W = Give(P_A, tag, 2);
    ::P_B = Bot(6, team_b); Place(P_A, P_B, 160, 0); P_B.SetHealth(P_B.GetMaxHealth());
    L(tag + " give " + (P_W ? P_W.GetClassname() : "none"));
}
function P_UmbGo(tag) {
    FaceAt(P_A, P_B);
    // the boost cooldown survives a respawn / new umbrella (probe run 1): clear it so every case fires
    NetProps.SetPropFloat(P_W, "m_flNextBoostAttack", Time() - 1);
    local nb0 = NetProps.GetPropFloat(P_W, "m_flNextBoostAttack");
    P_W.SecondaryAttack();
    L(tag + " boost next " + (NetProps.GetPropFloat(P_W, "m_flNextBoostAttack") - Time()) + " before " + (nb0 - Time()));
}
function P_UmbCheck(tag) {
    L(tag + " check target conds " + Conds(P_B) + " self conds " + Conds(P_A) + " next " + (NetProps.GetPropFloat(P_W, "m_flNextBoostAttack") - Time()) + " target hp " + P_B.GetHealth());
}
// ---- lunchbox
function P_Lunch(tag, cls) {
    ::P_A = Bot(cls, 2); ::P_W = Give(P_A, tag, 1); P_A.SetHealth(100);
    local ws = ""; for (local i = 0; i < 48; i++) { local w = NetProps.GetPropEntityArray(P_A, "m_hMyWeapons", i); if (w) ws += w.GetClassname() + "/" + w.GetSlot() + "/" + NetProps.GetPropInt(w, "m_AttributeManager.m_Item.m_iItemDefinitionIndex") + " "; }
    L(tag + " weapons " + ws);
    L(tag + " give " + (P_W ? P_W.GetClassname() : "none") + " hp " + P_A.GetHealth() + " max " + P_A.GetMaxHealth());
}
function P_Eat(tag) { P_A.SetHealth(100); P_W.PrimaryAttack(); L(tag + " eat taunting " + P_A.IsTaunting()); }
function P_LunchCheck(tag) {
    L(tag + " check hp " + P_A.GetHealth() + " max " + P_A.GetMaxHealth() + " conds " + Conds(P_A) + " taunting " + P_A.IsTaunting());
}
function P_Respawn() {
    local p = null;
    while (p = Entities.FindByClassname(p, "player")) p.ForceRespawn();
}
'''


def probe_items(PL, ctx, sch):
    """(tag, kind donor, class, [(definition, attribute class, value)])"""
    T = []

    def add(tag, kind, cls, attrs):
        d = donor_for(PL, ctx, kind)
        sch.item(d, cls, attrs, tag)
        T.append(tag)
    for n in range(0, 7):
        add("med_ct%d" % n, "medigun", "Medic", [("medigun charge is crit boost", "set_charge_type", n)] if n else [])
    add("med_soldier", "medigun", "Soldier", [])
    sticky = {e["key"]: e for _, e in SIG.all_entries()}
    add("sticky_ctl", "sticky", "Demoman", [])
    for k in ("sticky_proxy", "sticky_landmine", "sticky_tripwire", "sticky_nodet", "sticky_nostick"):
        add(k, "sticky", "Demoman", sch.sig_attrs(sticky[k], 1, None))
    add("flare_ctl", "flaregun", "Pyro", [])
    add("flare_life", "flaregun", "Pyro", sch.sig_attrs(sticky["flare_lifetime"], 0.3, None))
    add("rocket_ctl", "rocket", "Soldier", [])
    add("rocket_life", "rocket", "Soldier", sch.sig_attrs(sticky["rocket_lifetime"], 0.3, None))
    add("gl_ctl", "grenadelauncher", "Demoman", [])
    add("gl_mode3", "grenadelauncher", "Demoman", sch.sig_attrs(sticky["gl_impact"], 3, None))
    add("gl_mode2", "grenadelauncher", "Demoman", sch.sig_attrs(sticky["gl_shatter"], 2, None))
    add("bow_ctl", "bow", "Sniper", [])
    add("bow_fire", "bow", "Sniper", sch.sig_attrs(sticky["bow_firearrows"], 1, None))
    add("umb_ctl", "umbrella", "Soldier", [])
    add("umb_rate05", "umbrella", "Soldier", sch.sig_attrs(sticky["umbrella_cooldown-"], 0.5, None))
    add("umb_rate2", "umbrella", "Soldier", sch.sig_attrs(sticky["umbrella_cooldown+"], 2.0, None))
    add("umb_speed", "umbrella", "Soldier", sch.sig_attrs(sticky["umbrella_boost_speed"], "TF2C_COND_CIV_SPEED 1", 0))
    add("umb_heal", "umbrella", "Soldier", sch.sig_attrs(sticky["umbrella_boost_heal"], "TF2C_COND_CIV_HEAL 1", 0))
    add("umb_dmg2", "umbrella", "Soldier", sch.sig_attrs(sticky["umbrella_boost_damage_dur"], "TF2C_COND_CIV_DAMAGE 2", 0))
    add("umb_enemy", "umbrella", "Soldier", sch.sig_attrs(sticky["umbrella_boost_enemy_tranq"], "TF2C_COND_TRANQUILIZED 1", 0))
    add("umb_self", "umbrella", "Soldier", sch.sig_attrs(sticky["umbrella_boost_self"], 1, None))
    add("lunch_ctl", "lunchbox", "Heavy", [])
    for k, v in (("lunchbox_mode_choc", 1), ("lunchbox_mode_steak", 2), ("lunchbox_mode_ammo", 5)):
        add("lunch_m%d" % v, "lunchbox", "Heavy", sch.sig_attrs(sticky[k], v, None))
    add("lunch_addcond", "lunchbox", "Heavy", sch.sig_attrs(sticky["lunchbox_addcond_speed"],
                                                           resolve_test("{TF_COND_SPEED_BOOST} 4"), 0))
    add("lunch_heal4", "lunchbox", "Heavy", sch.sig_attrs(sticky["lunchbox_heal+"], 4.0, None))
    add("lunch_eng", "lunchbox", "Engineer", [])            # TF2C: every class eats (randomizer support)
    add("lunch_sol", "lunchbox", "Soldier", [])
    return T


def probe():
    PL, ctx = ctx_()
    sch = Schema(ctx)
    probe_items(PL, ctx, sch)
    p, r, cfgp, log = start(sch.text(), PROBE_NUT, "customslop_sigtest.cfg", 24)
    resp = []

    def S(c, wait=0.0):
        if p.poll() is not None:
            raise RuntimeError("server died before: %s" % c)
        print("STEP", c, flush=True)
        try:
            out = r.cmd(c) or ""
            resp.append(out)
            for l in out.splitlines():
                if "SIGPROBE" in l or "ERROR" in l:
                    print("   ", l, flush=True)
        except Exception as ex:
            resp.append("RCONFAIL %s %r" % (c, ex))
            print("RCONFAIL", c, ex, flush=True)
        if wait:
            time.sleep(wait)

    res = {}
    try:
        _probe_steps(S, p, res)
    except RuntimeError as ex:
        res["died"] = str(ex)
        print("DIED", ex, flush=True)
    finally:
        stop(p, cfgp, r)
    _probe_finish(res, resp, log, sch)


ONLY = None


def _probe_steps(S, p, res):
    want = lambda k: ONLY is None or k in ONLY          # noqa: E731
    if True:
        S("sv_cheats 1")
        S("script_execute customslop_sigtest")
        for team in ("red", "blue"):
            for c in ("medic", "soldier", "demoman", "pyro", "heavyweapons", "sniper", "engineer"):
                S("tf_bot_add 1 %s %s easy" % (c, team))
        time.sleep(12)
        S("nb_stop 1")
        S("script P_Respawn()", 3)
        S("script P_Conds()", 0.5)
        _sec = want('med')
        # medigun charge types (Medic) + a medigun on a Soldier
        for tag, cls in ([("med_ct%d" % n, 5) for n in range(6)] + [("med_soldier", 3)]) * _sec:
            S('script P_Med("%s", %d, 2)' % (tag, cls), 1.5)
            S('script P_MedPop("%s")' % tag, 0.6)
            S('script P_MedCheck("%s")' % tag, 1.5)
            S('script P_MedCheck("%s")' % tag)
            S("script P_Respawn()", 2.5)
            if p.poll() is not None:
                res["died_at"] = tag
                break
        _sec = want('sticky')
        # stickies: fire at the ground ahead, step an enemy onto the bomb, then Alt-Fire
        for tag in ("sticky_ctl", "sticky_proxy", "sticky_landmine", "sticky_tripwire", "sticky_nodet", "sticky_nostick") * _sec:
            S('script P_Arm("%s", 4, 2, 1)' % tag, 1.5)
            S("script P_Target(6, 3, 400, 0)")
            S('script P_Fire("%s", 50)' % tag, 0.4)
            S('script P_Look("%s", "tf_projectile_pipe_remote")' % tag, 1.5)
            S('script P_Look("%s", "tf_projectile_pipe_remote")' % tag)
            S('script P_Step("%s")' % tag, 1.5)
            S('script P_Look("%s", "tf_projectile_pipe_remote")' % tag)
            S('script P_Alt("%s")' % tag, 0.6)
            S('script P_Look("%s", "tf_projectile_pipe_remote")' % tag)
            S("script P_Respawn()", 2.5)
        _sec = want('rocket')
        # rocket_lifetime: rocket (1100 u/s) and flare (2000 u/s), target beside the 0.3 s burst point
        for tag, cls, slot, pcls, dist in (("rocket_ctl", 3, 0, "tf_projectile_rocket", 330),
                                           ("rocket_life", 3, 0, "tf_projectile_rocket", 330),
                                           ("flare_ctl", 7, 1, "tf_projectile_flare", 600),
                                           ("flare_life", 7, 1, "tf_projectile_flare", 600)) * _sec:
            S('script P_Arm("%s", %d, 2, %d)' % (tag, cls, slot), 1.5)
            S("script P_Target(6, 3, %d, 110)" % dist, 0.2)
            S('script P_Fire("%s", 0)' % tag, 0.15)
            for _ in range(5):
                S('script P_Look("%s", "%s")' % (tag, pcls), 0.12)
            time.sleep(0.6)
            S('script P_Look("%s", "%s")' % (tag, pcls))
            S("script P_Respawn()", 2.5)
        _sec = want('gl')
        # grenade launcher detonate modes: straight down, enemy right beside
        for tag in ("gl_ctl", "gl_mode3", "gl_mode2") * _sec:
            S('script P_Arm("%s", 4, 2, 0)' % tag, 1.5)
            S("script P_Target(6, 3, 70, 0)", 0.2)
            S('script P_Fire("%s", 80)' % tag, 0.25)
            S('script P_Look("%s", "tf_projectile_pipe")' % tag, 0.5)
            S('script P_Look("%s", "tf_projectile_pipe")' % tag, 2.0)
            S('script P_Look("%s", "tf_projectile_pipe")' % tag)
            S("script P_Respawn()", 2.5)
        _sec = want('bow')
        # bow: arrow netprops, target 500 u ahead
        for tag in ("bow_ctl", "bow_fire") * _sec:
            S('script P_Arm("%s", 2, 2, 0)' % tag, 1.5)
            S("script P_Target(6, 3, 500, 0)", 0.2)
            S('script P_Fire("%s", 0)' % tag, 0.25)
            for pc in ("tf2c_projectile_arrow", "tf_projectile_arrow"):
                S('script P_Look("%s", "%s")' % (tag, pc))
            time.sleep(0.8)
            S('script P_Look("%s", "tf2c_projectile_arrow")' % tag)
            S("script P_Respawn()", 2.5)
        _sec = want('umb')
        # umbrella boost (Soldier holding it; target a red / blue Heavy 160 u ahead)
        for tag, tb in (("umb_ctl", 2), ("umb_rate05", 2), ("umb_rate2", 2), ("umb_speed", 2), ("umb_heal", 2),
                        ("umb_dmg2", 2), ("umb_enemy", 3), ("umb_self", 2)) * _sec:
            S('script P_Umb("%s", %d)' % (tag, tb), 1.5)
            S('script P_UmbGo("%s")' % tag, 0.5)
            S('script P_UmbCheck("%s")' % tag, 3.0)
            S('script P_UmbCheck("%s")' % tag)
            S("script P_Respawn()", 2.5)
        _sec = want('lunch')
        # lunchbox (Heavy): eat at 100 HP
        for tag, lc in (("lunch_ctl", 6), ("lunch_m1", 6), ("lunch_m2", 6), ("lunch_m5", 6), ("lunch_addcond", 6),
                        ("lunch_heal4", 6), ("lunch_eng", 9), ("lunch_sol", 3)) * _sec:
            S('script P_Lunch("%s", %d)' % (tag, lc), 1.5)
            S('script P_Eat("%s")' % tag, 2.0)
            S('script P_LunchCheck("%s")' % tag, 2.5)
            S('script P_LunchCheck("%s")' % tag, 2.0)
            S('script P_LunchCheck("%s")' % tag)
            S("script P_Respawn()", 2.5)
        res["exit_code_during_run"] = p.poll()
        S("status")


def _probe_finish(res, resp, log, sch):
    txt = open(log, encoding="utf-8", errors="replace").read() if os.path.exists(log) else ""
    alltxt = txt + chr(10) + chr(10).join(x for x in resp if isinstance(x, str))
    seen, lines = set(), []
    for l in alltxt.splitlines():
        if "SIGPROBE " in l:
            s = l.split("SIGPROBE ", 1)[1].strip()
            if s not in seen:
                seen.add(s)
                lines.append(s)
    res["lines"] = lines
    res["script_errors"] = [l for l in alltxt.splitlines() if "AN ERROR HAS OCCURRED" in l or "the index" in l
                            or "wrong number" in l or "does not exist" in l][:30]
    res["bad_lines"] = [l for l in txt.splitlines() if BAD.search(l)][:40]
    res["items"] = sch.ids
    out = "signature_probe.json" if ONLY is None else "signature_probe_%s.json" % "_".join(sorted(ONLY))
    json.dump(res, open(os.path.join(ROOT, "analysis", out), "w"), indent=1)
    print("\n".join(lines[:400]))
    print("errors", res["script_errors"][:10], "bad", res["bad_lines"][:10])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("crash", "probe"), required=True)
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--keys", help="crash mode: only these signature entry keys")
    ap.add_argument("--only", help="probe sections, comma separated: med,sticky,rocket,gl,bow,umb,lunch")
    a = ap.parse_args()
    global ONLY
    ONLY = set(a.only.split(",")) if a.only else None
    if a.mode == "crash":
        crash(a.minutes, set(a.keys.split(",")) if a.keys else None)
    else:
        probe()


if __name__ == "__main__":
    main()
