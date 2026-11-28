"""Taunts for weapons a class has no taunt rule for (user 2026-11-28: "if there's a vscript or
sourcemod way to workaround just making a non-merc class taunt ... allow the filtered-out weapons
like jarate to be eligible").

How TF2C picks a weapon taunt: the server's response rules (scripts/talker/*.txt) match the
TLK_PLAYER_TAUNT concept on "playerclass" and "playerweapon" (the active weapon's entity class),
or on "item_name" (the item's schema name, e.g. TF2C's own `WeaponIsCoilgun "item_name" "Coilgun"`).
No rule = no taunt. Response rules are SERVER-side only: clients need nothing.

CustomSlop's fix (proven on the test server 2026-11-28: a Heavy holding the stock Coilgun could
not taunt; with one item_name rule he taunts with it active):
  - one rule per live CustomSlop weapon and class that lacks a native rule, matched on THAT item's
    schema name (customslop_<defindex>), so no stock, tf2cc, Merc or April Fools item is affected;
  - the response is the class's own stock taunt for the weapon's activity role (primary /
    secondary / melee pose), e.g. a Heavy with a CustomSlop jar plays his secondary taunt. Taunt
    KILLS come from code keyed on the weapon, not from the scene, so a borrowed scene never kills;
  - loaded through CustomSlop's own copy of response_rules.txt (the installed stock file + one
    #include line) in custom/00customslop/scripts/talker/, rebuilt from the installed game files
    on every apply so TF2C updates to the stock file carry over.
"""
import os
import re

import vfs

CLASS_CRIT = {"Scout": "IsScout", "Soldier": "IsSoldier", "Pyro": "IsPyro", "Demoman": "IsDemoman",
              "Heavy": "IsHeavy", "Engineer": "IsEngineer", "Medic": "IsMedic", "Sniper": "IsSniper",
              "Spy": "IsSpy", "Civilian": "IsCivilian"}
INCLUDE = '#include "talker/customslop_taunts.txt"'
RULES_FILE = "scripts/talker/customslop_taunts.txt"
ROOT_FILE = "scripts/talker/response_rules.txt"
# role -> roles whose stock taunt pose fits, best first
FALLBACK = {"PRIMARY": ["PRIMARY", "SECONDARY", "MELEE"], "SECONDARY": ["SECONDARY", "ITEM1", "PRIMARY", "MELEE"],
            "MELEE": ["MELEE", "MELEE_ALLCLASS", "SECONDARY"], "MELEE_ALLCLASS": ["MELEE", "MELEE_ALLCLASS"],
            "ITEM1": ["ITEM1", "SECONDARY", "MELEE"], "ITEM2": ["ITEM2", "ITEM1", "SECONDARY", "MELEE"]}
_STOCK = None


def stock_texts():
    """{path: text} of the talker files in the installed game VPKs (never a loose override)."""
    global _STOCK
    if _STOCK is None:
        _STOCK = {}
        for kind, path in vfs.DEFAULT_ORDER:
            if kind == "vpk" and os.path.exists(path):
                v = vfs.VPK(path)
                for n in v.ents:
                    if n.startswith("scripts/talker/") and n not in _STOCK:
                        b = v.read(n)
                        if b:
                            _STOCK[n] = b
    return _STOCK


_RESP = None


def responses(fs):
    """{(class, role): [response names]} from the stock taunt rules (Halloween ones skipped)."""
    global _RESP
    if _RESP is not None:
        return _RESP
    import varietyrules as VR
    texts = {n: b.decode("latin-1") for n, b in stock_texts().items()}
    crit = {}
    for t in texts.values():
        for m in re.finditer(r'(?im)^\s*criterion\s+"([^"]+)"\s+"([^"]+)"\s+"([^"]*)"', t):
            crit.setdefault(m.group(1).lower(), (m.group(2).lower(), m.group(3)))
    out = {}
    for t in texts.values():
        for m in re.finditer(r'(?is)rule\s+(\S+)\s*\{(.*?)\}', t):
            cr = re.search(r'criteria\s+([^\n]+)', m.group(2))
            rs = re.search(r'response\s+(\S+)', m.group(2))
            if not cr or not rs:
                continue
            names = [c.lower() for c in cr.group(1).split()]
            if "conceptplayertaunt" not in names or "ishalloweentaunt" in names:
                continue
            cs = [crit.get(c, ("?", c)) for c in names]
            cl = [v for k, v in cs if k == "playerclass"]
            pw = [v.lower() for k, v in cs if k == "playerweapon"]
            if not cl or not pw:
                continue
            cls = next((c for c in CLASS_CRIT if c.lower() == cl[0].lower()), None)
            if not cls:
                continue
            role = VR.weapon_role(fs, pw[0])
            out.setdefault((cls, role), [])
            if rs.group(1) not in out[(cls, role)]:
                out[(cls, role)].append(rs.group(1))
    _RESP = out
    return out


def response_for(fs, cls, role, entity=None):
    """The class's stock taunt response to borrow for a weapon with this activity role, or None."""
    r = responses(fs)
    for x in FALLBACK.get(role, [role, "SECONDARY", "MELEE"]):
        # eating scenes only for lunchboxes (a Sniper miming a sandvich with Jarate looks wrong)
        ok = [n for n in r.get((cls, x), []) if entity == "tf_weapon_lunchbox" or "sandvich" not in n.lower()]
        if ok:
            return ok[0]
    return None


def stock_rule_keys():
    """({(class lower, entity)}, {(class lower, item name lower)}) that have a stock taunt rule."""
    texts = {n: b.decode("latin-1") for n, b in stock_texts().items()}
    crit = {}
    for t in texts.values():
        for m in re.finditer(r'(?im)^\s*criterion\s+"([^"]+)"\s+"([^"]+)"\s+"([^"]*)"', t):
            crit.setdefault(m.group(1).lower(), (m.group(2).lower(), m.group(3)))
    byent, byname = set(), set()
    for t in texts.values():
        for m in re.finditer(r'(?is)rule\s+(\S+)\s*\{(.*?)\}', t):
            cr = re.search(r'criteria\s+([^\n]+)', m.group(2))
            if not cr:
                continue
            ns = [c.lower() for c in cr.group(1).split()]
            if "conceptplayertaunt" not in ns or "ishalloweentaunt" in ns:
                continue
            cs = [crit.get(c, ("?", c)) for c in ns]
            cl = [v.lower() for k, v in cs if k == "playerclass"]
            if not cl:
                continue
            byent |= {(cl[0], v.lower()) for k, v in cs if k == "playerweapon"}
            byname |= {(cl[0], v.lower()) for k, v in cs if k == "item_name"}
    return byent, byname


def server_item_entries(fs, schemas, own_range=(26000, 29999)):
    """User 2026-11-28 ("rescue ranger -> engie primary shotgun taunt"): weapons on the server that
    can't taunt even for their OWN classes (tf2cc's old-class Rescue Ranger / Stens / SMG / Medic
    shotgun, April Fools Jarate / Holy Bible / Medic Shotgun). -> [(schema name, class, response)].
    Only held weapons in primary/secondary/melee, never CustomSlop's own items, never the Merc
    (tf2cc handles Merc taunts), never wearables."""
    import taunts
    import varietyrules as VR
    import labels
    import kv
    byent, byname = stock_rule_keys()
    out, seen = [], set()
    for sch in schemas:
        pf = {k.lower(): b for k, b in sch.get("prefabs").blocks()} if sch.get("prefabs") else {}
        for k, it in sch.get("items").blocks():
            if not k.isdigit() or own_range[0] <= int(k) <= own_range[1]:
                continue
            nm = it.get("name")
            ic = labels._eff(it, "item_class", pf)
            slot = labels._eff(it, "item_slot", pf)
            ubc = labels._eff(it, "used_by_classes", pf)
            if not nm or not ic or ic.startswith("tf_wearable") or slot not in ("primary", "secondary", "melee") \
                    or not isinstance(ubc, kv.KV) or nm.lower() in seen:
                continue
            seen.add(nm.lower())
            anim_slot = labels._eff(it, "anim_slot", pf)
            for c, _ in ubc.pairs:
                cls = c.capitalize()
                if cls not in CLASS_CRIT:
                    continue
                ent = taunts.entity(ic, cls)
                if (cls.lower(), ent) in byent or (cls.lower(), nm.lower()) in byname:
                    continue
                resp = response_for(fs, cls, VR.weapon_role(fs, ent, anim_slot), ent)
                if resp:
                    out.append((nm, cls, resp))
    return out


def _ident(name):
    return re.sub(r"[^A-Za-z0-9]", "_", name)


def rules_text(entries, server_entries=()):
    """entries: [(defindex, class, response)] for CustomSlop weapons; server_entries: [(schema name,
    class, response)] for other server weapons that can't taunt for their own classes.
    -> customslop_taunts.txt (CRLF, like the stock files)."""
    out = ["// CustomSlop taunts (generated on every apply; do not edit).",
           "// Rules for weapons whose class has no stock taunt rule for them, each matched on ONE item's",
           "// schema name (item_name) and borrowing the class's own stock taunt for the weapon's role.", ""]
    rows = [("customslop_%d" % di, "CustomSlopItem%d" % di, cls, resp) for di, cls, resp in entries]
    rows += [(nm, "CustomSlopSrv_%s" % _ident(nm), cls, resp) for nm, cls, resp in server_entries]
    seen = set()
    for nm, cn, cls, resp in sorted(rows, key=lambda r: (r[1], r[2])):
        if cn not in seen:
            out.append('criterion "%s" "item_name" "%s" "required" weight 10' % (cn, nm.replace('"', "")))
            seen.add(cn)
    out.append("")
    for nm, cn, cls, resp in sorted(rows, key=lambda r: (r[1], r[2])):
        out += ["rule %sTaunt%s" % (cn, cls), "{",
                "\tcriteria ConceptPlayerTaunt %s %s" % (CLASS_CRIT[cls], cn),
                "\tresponse %s" % resp, "}", ""]
    return ("\r\n".join(out) + "\r\n").encode("latin-1")


def root_text():
    """The installed stock response_rules.txt + CustomSlop's #include (bytes), or None."""
    base = stock_texts().get(ROOT_FILE)
    if base is None:
        return None
    if INCLUDE.encode() in base:
        return base
    return base.rstrip() + b"\r\n\r\n// CustomSlop taunts (CustomSlop's own override of this file)\r\n" + INCLUDE.encode() + b"\r\n"


def check(text):
    """Self-check of a generated rules file: every rule names a criterion defined here or in stock."""
    t = text.decode("latin-1")
    defined = set(re.findall(r'(?im)^\s*criterion\s+"([^"]+)"', t))
    stock = "\n".join(b.decode("latin-1") for b in stock_texts().values())
    defined |= set(re.findall(r'(?im)^\s*criterion\s+"([^"]+)"', stock))
    resp = set(re.findall(r'(?im)^\s*response\s+"?([^"\s{]+)"?\s*$', stock))
    errs = []
    for m in re.finditer(r'(?is)rule\s+(\S+)\s*\{(.*?)\}', t):
        crit = re.search(r'criteria\s+([^\r\n]+)', m.group(2)).group(1).split()
        for c in crit:
            if c not in defined:
                errs.append("%s: criterion %s undefined" % (m.group(1), c))
        r = re.search(r'response\s+(\S+)', m.group(2)).group(1)
        if r not in resp:
            errs.append("%s: response %s not in stock" % (m.group(1), r))
    return errs
