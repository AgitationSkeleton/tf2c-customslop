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


def response_for(fs, cls, role):
    """The class's stock taunt response to borrow for a weapon with this activity role, or None."""
    r = responses(fs)
    for x in FALLBACK.get(role, [role, "SECONDARY", "MELEE"]):
        # eating scenes only for item-type weapons (a Civilian miming a sandvich with a gun looks wrong)
        ok = [n for n in r.get((cls, x), []) if role.startswith("ITEM") or "sandvich" not in n.lower()]
        if ok:
            return ok[0]
    return None


def rules_text(entries):
    """entries: [(defindex, class, response)] -> customslop_taunts.txt (CRLF, like the stock files)."""
    out = ["// CustomSlop taunts (generated on every apply; do not edit).",
           "// One rule per live CustomSlop weapon and class without a stock taunt rule for it,",
           "// matched on the item's own schema name and borrowing the class's stock taunt.", ""]
    seen = set()
    for di, cls, resp in sorted(entries):
        if di not in seen:
            out.append('criterion "CustomSlopItem%d" "item_name" "customslop_%d" "required" weight 10' % (di, di))
            seen.add(di)
    out.append("")
    for di, cls, resp in sorted(entries):
        out += ["rule CustomSlopTaunt%d%s" % (di, cls), "{",
                "\tcriteria ConceptPlayerTaunt %s CustomSlopItem%d" % (CLASS_CRIT[cls], di),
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
