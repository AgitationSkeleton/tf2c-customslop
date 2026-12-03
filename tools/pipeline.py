"""CustomSlop per-weapon pipeline (offline): roll -> mutate -> recolour -> gate -> icon -> card.

make_weapon(defindex, rng, cfg, recipe) builds one complete weapon into <out_dir>:
  item.txt        schema item fragment (KeyValues), defindex = catalogue reservation
  summary.json    class(es), slot, base/donor, every attribute (name, class, value, disposition,
                  rendered TF2 line), mutation + recolour params, gate results, asset manifest
  files/...       game-path tree of every asset to ship (models/, materials/)
  icon.png        rendered icon (also files/materials/backpack/customslop/cs<id>_large.vtf/.vmt)
  render.png      model render (world model, same camera as the stock model)
  render_orig.png stock donor render for comparison
  card.png        TF2-style item card (fonts from the user's TF2 install)
Automatic safety (both modes): crash-safety clamps/whitelists (attrpool GUARDS), structural model
validation, a render-based quality gate; a failing weapon is re-rolled, never shipped.
"""
import collections
import json
import math
import os
import re
import shutil
import sys
import tempfile

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cspaths as P  # noqa: E402
import attrdesc  # noqa: E402
import attrpool  # noqa: E402
import card  # noqa: E402
import kv  # noqa: E402
import loc as LOC  # noqa: E402
import mutate as MU  # noqa: E402
import names  # noqa: E402
import recolor as RC  # noqa: E402
import render as RD  # noqa: E402
import srcmodel as S  # noqa: E402
import vfs as VFS  # noqa: E402
import vtf  # noqa: E402
import palette  # noqa: E402
import regions as REG  # noqa: E402
import sounds as sounds_mod  # noqa: E402
import validate_model as VM  # noqa: E402
import vmrender as VMR  # noqa: E402
import worldmodel as WMOD  # noqa: E402
import iconfit as IF  # noqa: E402
import labels  # noqa: E402
import relevance  # noqa: E402
import varietyrules as VR  # noqa: E402
import tauntrules as TR  # noqa: E402
import attrscope  # noqa: E402
import attreffect  # noqa: E402
import balance as BAL  # noqa: E402
import taunts  # noqa: E402
import slotrule  # noqa: E402
import signature as SIG  # noqa: E402
import effects as FX  # noqa: E402
from generate import (CLASSES, CLASS_SLOTS, FAMILY, CLIPLESS, BASE_SCHEMA, AF_SCHEMA, load_schema)  # noqa: E402

POOL = os.path.join(ROOT, "analysis", "attribute_pool_5205.json")
OLDMERC = P.opt("oldmerc_dir")
B4 = P.opt("tf2classic_b4_dir")
CREDITS = {
    "tf2c": "TF2 Classified (TF2C team)",
    "aprilfools": "TF2 Classified April Fools 2026 pack (TF2C team)",
    "of_merc": "Open Fortress (Open Fortress team), staged by tf2cc",
    "marxvee": "MarxVee custom classes pack, staged by tf2cc",
    "presplit": "TF2C Presplit / TDC team (4dm/4rdm map paks)",
    "tf2classic_beta": "TF2 Classic team (2.0.0 betas)",
    "tf2cc": "tf2cc (old-class / Merc weapons, sources credited in the tf2cc repo)",
}
DEFINDEX_OWN = (26000, 29999)            # CustomSlop's own items: never donors
# item classes whose behaviour lives in a tf2cc plugin keyed on the item itself: a copy would not work
PLUGIN_ONLY_CLASSES = {"tf_weapon_laser_pointer"}
# item classes the engine-load test showed unusable as donors on build 5205
ENGINE_TEST_EXCLUDED = {"tf2c_weapon_nailgun": "server keeps the stock v_nailgun model (schema model_player "
                                               "not used) - engine-load test 2026-11-16"}
# individual donors excluded after review
DONOR_EXCLUDED = {"tf2classic_b4:90001": "translucent glass material + overlapping UV tiles: region recolour produces "
                                         "stripes and the look can't be verified offline (first-batch review 2026-11-16)",
                 "tf2classic_beta:30206": "tf2cc removed the 4rdm lead pipe (user decision 2026-11-16; OF has one)",
                 "tf2classic_beta:30223": "tf2cc removed the 4rdm Merc Twin Barrel copy (user decision 2026-11-16)"}
ITEM_CLASS_MAP = {"tf_weapon_smg_primary": "tf_weapon_smg", "tf_weapon_revolver_secondary": "tf_weapon_revolver",
                  "tf_weapon_heavyartillery": "tf_weapon_smg", "tf_weapon_hunterrifle": "tf_weapon_sniperrifle",
                  "tf_weapon_umbrella": "tf2c_weapon_umbrella", "tf_weapon_shotgun_soldier": "tf_weapon_shotgun",
                  "tf_weapon_shotgun_primary": "tf_weapon_shotgun"}
DEFAULT_CLASS = {"tf_weapon_scattergun": "Scout", "tf_weapon_bat": "Scout", "tf_weapon_pistol": "Engineer",
                 "tf_weapon_shotgun": "Engineer", "tf_weapon_rocketlauncher": "Soldier", "tf_weapon_shovel": "Soldier",
                 "tf_weapon_flamethrower": "Pyro", "tf_weapon_fireaxe": "Pyro", "tf_weapon_flaregun": "Pyro",
                 "tf_weapon_grenadelauncher": "Demoman", "tf_weapon_pipebomblauncher": "Demoman", "tf_weapon_bottle": "Demoman",
                 "tf_weapon_minigun": "Heavy", "tf_weapon_fists": "Heavy", "tf_weapon_wrench": "Engineer",
                 "tf_weapon_syringegun_medic": "Medic", "tf_weapon_bonesaw": "Medic", "tf_weapon_sniperrifle": "Sniper",
                 "tf_weapon_smg": "Sniper", "tf_weapon_club": "Sniper", "tf_weapon_revolver": "Spy", "tf_weapon_knife": "Spy",
                 "tf2c_weapon_umbrella": "Civilian", "tf2c_weapon_nailgun": "Scout", "tf_weapon_compound_bow": "Sniper"}
PROJ_MODELS = os.path.join(ROOT, "analysis", "projectile_model_candidates.json")
TEX_MAX = 256          # user decision 2026-11-16: CustomSlop weapons are temporary - small textures
SIZE_CAP_BZ2 = 1024 * 1024   # user decision: <= 1 MB bz2 per weapon (models + textures + icon)
TYPE_NAMES = {"tf_weapon_pipebomblauncher": "Stickybomb Launcher", "tf_weapon_grenadelauncher": "Grenade Launcher",
              "tf_weapon_rocketlauncher": "Rocket Launcher", "tf_weapon_syringegun_medic": "Syringe Gun",
              "tf_weapon_flamethrower": "Flame Thrower", "tf_weapon_sniperrifle": "Sniper Rifle"}
ICON_SIZE = 512        # loadout/HUD icon texture: 512 like every stock / tf2cc icon (user 2026-11-20:
                       # 256 px icons looked too small in the inventory/loadout panels)
ICON_VTF_FMT = 15      # DXT5 like the stock icons (512 BGRA8888 would be ~1.4 MB per icon)


def known_killicons(fs, server_root):
    """Kill-icon names the 5205 client can draw: deathnotice SVGs in the game VPKs, in the server's
    resource/ folder, and those a server plugin downloads (addons/sourcemod/configs/*/downloads*.txt)."""
    import glob
    names = set()
    for kind, path in VFS.DEFAULT_ORDER:
        if kind == "vpk" and os.path.exists(path):
            names |= {os.path.basename(n)[:-4].lower() for n in VFS.VPK(path).ents
                      if n.startswith("resource/svgs/deathnotice/") and n.endswith(".svg")}
    if server_root:
        for dp, _, fs_ in os.walk(os.path.join(server_root, "resource", "svgs", "deathnotice")):
            names |= {f[:-4].lower() for f in fs_ if f.endswith(".svg")}
        for p in glob.glob(os.path.join(server_root, "addons", "sourcemod", "configs", "*", "downloads*.txt")):
            names |= {m.lower() for m in re.findall(r"resource/svgs/deathnotice/([^/\s]+)\.svg",
                                                   open(p, encoding="utf-8", errors="replace").read())}
    return names


class Ctx:
    """Shared, loaded once: VFS, localisation, attribute pool, schema defs, donors, fonts."""

    def __init__(self, cfg, audit=True):
        self.cfg = cfg
        self.fs = VFS.VFS()
        self.L = LOC.Loc()
        self.pool = [p for p in json.load(open(POOL)) if p["disposition"] != "excluded"]
        base = load_schema(BASE_SCHEMA)
        self.defs = attrdesc.defs_from_schema(base)
        for p in json.load(open(POOL)):
            if p.get("vscript"):
                self.defs[p["name"].lower()] = dict(name=p["name"], desc_text=p["desc_text"], fmt=p["fmt"],
                                                    effect=p["effect"], hidden=False)
        self.fonts = card.find_fonts(cfg.get("fonts_dir"))
        self.proj_models = [m for m in json.load(open(PROJ_MODELS)) if "skybox" not in m and "/effects/" not in m]
        self.donors = self._donors()
        # kill icons: keep a donor's item_iconname only if the client can draw it (TF2C 5205 death
        # notices are resource/svgs/deathnotice/<name>.svg: stock ones + those tf2cc downloads)
        self.killicons = known_killicons(self.fs, cfg.get("server_root"))
        for d in self.donors:
            ic = d["kv"].get("item_iconname")
            if ic and ic.lower() not in self.killicons:
                d["kv"] = kv.KV([(k, v) for k, v in d["kv"].pairs if k.lower() != "item_iconname"])
        self.audit = {}
        ap = os.path.join(ROOT, "cache", "donor_audit.json")
        if audit and os.path.exists(ap):
            self.audit = json.load(open(ap))
            # arms are NOT a reason to drop a donor (user 2026-11-28: TF2C's c_model arms are
            # L4D2-style, every class can hold any weapon); only engine/model failures are
            def _engine_ok(r):
                return not any(not x.startswith("no class arms") for x in r.get("reasons", []))
            self.donors = [d for d in self.donors if _engine_ok(self.audit.get("%s:%s" % (d["src"], d["id"]), {}))]
        self.sounds = sounds_mod.Picker(cfg)
        try:
            self.attr_scope, self.attr_links = attrscope.load()
        except Exception:                # no scope analysis: no gate (tools/attrscope.py builds it)
            self.attr_scope, self.attr_links = None, {}
        cat_p = os.path.join(os.path.dirname(POOL), "attributes_5205.json")
        self.attr_cat = {r["id"]: r for r in json.load(open(cat_p))} if os.path.exists(cat_p) else {}
        # item_type_name tokens must resolve in TF2C's OWN localisation (not TF2's): labels.py
        self.tf2c_tokens = labels.tf2c_tokens(cfg.get("server_root") or P.server_root())
        self.stock_types = labels.stock_types(load_schema(BASE_SCHEMA), self.tf2c_tokens)
        # what build 5205's schema loader accepts (see validate_model.schema_check)
        ig = load_schema(BASE_SCHEMA)
        self.schema_defs = {a.get("name").lower(): dict(integer=a.get("stored_as_integer") == "1",
                                                        set_bonus=a.get("is_set_bonus") == "1",
                                                        string=a.get("attribute_type") == "string")
                            for _, a in ig.get("attributes").blocks() if a.get("name")}
        self.item_classes = {it.get("item_class") for path in (BASE_SCHEMA, AF_SCHEMA)
                             for _, it in load_schema(path).get("items").blocks() if it.get("item_class")}
        # + classes reached through prefabs: any weapon entity class name compiled into 5205's server.dll
        sv = set(open(P.data("server_strings.txt"),
                      encoding="latin-1", errors="replace").read().split("\n"))
        self.item_classes |= {c for fam in FAMILY.values() for c in fam if c in sv}
        self.avoid_hues = [h for _, h in cfg.get("_used_hues", [])[-12:]]
        self.donor_hues = cfg.get("_donor_hues") or {}       # "src:id" -> main hues of its past recolours
        # CustomSlop-owned attribute definitions (ids 25900+, persisted in the catalogue): the
        # VScript effects plus "display fixes" - an existing attribute_class re-declared with the
        # description format that makes the TF2/TF2C text read true for the rolled value
        self.attr_registry = cfg.get("_attr_registry", {})       # name -> {id, cls, fmt, effect, desc}
        # every pool row by definition name, "excluded" ones too: signature.py reviews its own
        # entries (a stock definition such as "lunchbox adds maxhealth bonus" is excluded from the
        # generic roll but is the right text for one signature value)
        self.pool_all = {p["name"]: p for p in json.load(open(POOL))}

    def _attr_info(self):
        """name.lower() -> dict(cls, integer, string, fmt, effect) for the stock 5205 schema and the live
        merged schema (tf2cc's definitions); plus the set of attribute classes 5205's own items use."""
        if getattr(self, "_ainfo", None) is None:
            info, engine = {}, set()
            for path in (BASE_SCHEMA, AF_SCHEMA):
                for _, a in load_schema(path).get("attributes").blocks():
                    nm, cl = a.get("name"), a.get("attribute_class")
                    if not nm or not cl:
                        continue
                    info.setdefault(nm.lower(), dict(cls=cl, integer=a.get("stored_as_integer") == "1",
                                                     string=a.get("attribute_type") == "string",
                                                     fmt=a.get("description_format") or "value_is_percentage",
                                                     effect=a.get("effect_type") or "neutral"))
                    if path == BASE_SCHEMA:
                        engine.add(cl)
            self._ainfo, self._engine_cls = info, engine
        return self._ainfo, self._engine_cls

    def base_def(self, cls, integer):
        """A HIDDEN CustomSlop definition for attribute class `cls`: carries a donor's own behaviour
        (tf2cc's Super Shotgun pellets, clip override, ...) without a line on the item card."""
        name = "customslop base %s" % cls
        if name not in self.attr_registry:
            used = {d["id"] for d in self.attr_registry.values()} | {25900}
            self.attr_registry[name] = dict(id=max(used) + 1, cls=cls, fmt="value_is_additive", effect="neutral",
                                            desc="", desc_text="", hidden=True, integer=bool(integer))
        self.defs[name] = dict(name=name, desc_text="", fmt="value_is_additive", effect="neutral", hidden=True)
        return name

    def fixed_def(self, p):
        name = "customslop " + p["name"].lower()
        if name not in self.attr_registry:
            used = {d["id"] for d in self.attr_registry.values()} | {25900}
            nid = max(used) + 1
            flip = {"value_is_percentage": "value_is_inverted_percentage",
                    "value_is_inverted_percentage": "value_is_percentage"}[p["fmt"]]
            self.attr_registry[name] = dict(id=nid, cls=p["cls"], fmt=flip, effect=p["effect"], desc=p["desc_token"],
                                            desc_text=p["desc_text"])
        d = self.attr_registry[name]
        self.defs[name] = dict(name=name, desc_text=d["desc_text"], fmt=d["fmt"], effect=d["effect"], hidden=False)
        return name

    def _new_def(self, name, **row):
        if name not in self.attr_registry:
            used = {d["id"] for d in self.attr_registry.values()} | {25900}
            self.attr_registry[name] = dict(row, id=max(used) + 1)
        d = self.attr_registry[name]
        self.defs[name] = dict(name=name, desc_text=d.get("desc_text", ""), fmt=d["fmt"], effect=d["effect"],
                               hidden=bool(d.get("hidden")))
        return name

    def sig_def(self, e, vi=None):
        """A VISIBLE CustomSlop definition for a signature stat (signature.py): an existing attribute
        class with CustomSlop's own reviewed text and the description_format that applies the value
        the way the entry means it (additive vs multiplier). Text is literal (like 25900)."""
        text = SIG.text_of(e, vi)
        return self._new_def(SIG.def_name(e, vi), cls=e["cls"], fmt=e["fmt"], effect=e["effect"], desc=text,
                             desc_text=text, hidden=False, integer=False, string=bool(e["string"]))

    def sig_extra_def(self, cls, string=False):
        """A HIDDEN companion definition (e.g. add_civ_boost_enemies next to a boost override)."""
        return self._new_def("customslop sigx %s" % cls, cls=cls, fmt="value_is_additive", effect="neutral", desc="",
                             desc_text="", hidden=True, integer=False, string=bool(string))

    def _donors(self):
        """Every donor source (read-only; CustomSlop ships its own mutated copies under its own paths):
        TF2C stock, April Fools 2026, tf2cc's Open Fortress Merc + MarxVee items, the old TF2 Classic
        Merc / presplit (4dm/4rdm) / beta weapons staged by tf2cc's oldmerc research, and the TF2
        Classic 2.0.0 beta 4 items. Each donor records its source credit."""
        out = []

        def add(src, did, it, ic, slot, classes, mp, mw, fs, credit, kvsrc=None):
            ic = ITEM_CLASS_MAP.get(ic, ic)
            if "%s:%s" % (src, did) in skip_keys:
                self.donor_skips.append((src, did, ic, DONOR_EXCLUDED["%s:%s" % (src, did)]))
                return
            if ic in ENGINE_TEST_EXCLUDED:
                self.donor_skips.append((src, did, ic, ENGINE_TEST_EXCLUDED[ic]))
                return
            fam = next((f for f, s_ in FAMILY.items() if ic in s_), None)
            if not fam or not mp or fs.read(mp) is None:
                self.donor_skips.append((src, did, ic, "no family" if not fam else "model missing"))
                return
            if not classes:
                classes = [DEFAULT_CLASS.get(ic, "Soldier")]
            classes = [c.capitalize() for c in classes if c.capitalize() in CLASSES] or [DEFAULT_CLASS.get(ic, "Soldier")]
            if it is None:
                it = kv.KV()
            # the emitted item must use a 5205 item class (b4/oldmerc names are mapped), so the
            # donor's KV is copied with item_class replaced - the donor's own data is never edited
            it = kv.KV([(k_, v_) for k_, v_ in it.pairs if k_.lower() != "item_class"] + [("item_class", ic)])
            out.append(dict(src=src, id=did, kv=it, fam=fam, slot=slot, classes=classes, mp=mp,
                            mw=mw if mw and fs.read(mw) is not None else None, fs=fs, credit=credit))
        self.donor_skips = []
        skip_keys = set(DONOR_EXCLUDED)
        for src, path, credit in (("tf2c", BASE_SCHEMA, CREDITS["tf2c"]), ("aprilfools", AF_SCHEMA, CREDITS["aprilfools"])):
            sch = load_schema(path)
            pf = {k_.lower(): b_ for k_, b_ in sch.get("prefabs").blocks()} if sch.get("prefabs") else {}
            for k, it in sch.get("items").blocks():
                if not k.isdigit() or (src == "aprilfools" and not 17500 <= int(k) <= 17519):
                    continue  # only the April Fools items from the live merged file, never tf2cc's
                ubc = labels._eff(it, "used_by_classes", pf)
                # stock items take item_class / slot / models from their prefabs (2026-11-28: the
                # per-class shotguns and pistols were skipped as "no family" before)
                if src == "tf2c" and pf:
                    it = kv.KV(list(it.pairs) + [(key, labels._eff(it, key, pf)) for key in (
                        "item_class", "item_slot", "model_player", "model_world", "anim_slot", "attach_to_hands")
                        if it.get(key) is None and labels._eff(it, key, pf) is not None])
                add(src, int(k), it, it.get("item_class") or "", it.get("item_slot"),
                    [c for c, _ in ubc.pairs] if isinstance(ubc, kv.KV) else [], it.get("model_player"),
                    it.get("model_world"), self.fs, credit)
        tc = load_schema(AF_SCHEMA).get("items")          # the live merged file also holds tf2cc's items
        for k, it in tc.blocks():
            if k.isdigit() and 30100 <= int(k) <= 30151:
                src = "marxvee" if int(k) >= 30150 else "of_merc"
                add(src, int(k), it, it.get("item_class") or "", it.get("item_slot"), [], it.get("model_player"),
                    it.get("model_world"), self.fs, CREDITS[src])
        tc_icons = {(it.get("model_player") or "").lower(): it.get("item_iconname") for k, it in tc.blocks()
                    if k.isdigit() and it.get("item_iconname")}
        tc_names = {(it.get("model_player") or "").lower(): it.get("item_name") for k, it in tc.blocks()
                    if k.isdigit() and it.get("item_name")}
        om = os.path.join(OLDMERC or "", "oldmerc_items.json")
        if os.path.exists(om):
            ofs = VFS.VFS([("dir", os.path.join(OLDMERC, "staging", "tf2classified"))] + VFS.DEFAULT_ORDER)
            for x in json.load(open(om))["items"]:
                s_ = x.get("source", "")
                src = "tf2classic_beta" if re.search(r"\bb[24]\b|_b[24]|beta", s_ + x["model_player"]) else "presplit"
                # tf2cc's oldmerc research: L4D-style viewmodels (attach_to_hands 2) except the old
                # chainsaw (hands baked in, 0). Without this key 5205 keeps the base weapon's model
                # (caught by the engine-load test).
                okv = kv.KV([("attach_to_hands", "0" if "chainsaw" in x["model_player"] else "2")])
                # kill icon: the one the CURRENT tf2cc base gives the item with this model (user: kill
                # icons must match the donor model's own, e.g. tf2cc_merc_stengun_v1)
                nm_ = x.get("item_name") or tc_names.get(x["model_player"].lower())
                if nm_:
                    okv.add("item_name", nm_)        # display name (item_type_name subtext)
                ic_ = tc_icons.get(x["model_player"].lower())
                if ic_:
                    okv.add("item_iconname", ic_)
                add(src, x["id"], okv, x.get("base") or "", x.get("slot"), [], x["model_player"], x.get("model_world"),
                    ofs, CREDITS[src])
        # every other non-CustomSlop weapon in the live merged schema (user 2026-11-28: "every weapon
        # that has a model on the server that isn't from customslop is eligible"): tf2cc's old-class,
        # akimbo, Merc copies, ... - one donor per view model (the first source above wins)
        have = {(d["mp"] or "").lower() for d in out}
        for k, it in tc.blocks():
            if not k.isdigit() or DEFINDEX_OWN[0] <= int(k) <= DEFINDEX_OWN[1]:
                continue
            mp = it.get("model_player")
            if not mp or mp.lower() in have or (it.get("item_class") or "") in PLUGIN_ONLY_CLASSES:
                continue
            if it.get("item_slot") not in ("primary", "secondary", "melee"):
                continue
            src = "tf2cc" if int(k) >= 30000 else "aprilfools" if 17500 <= int(k) <= 17519 else "tf2c"
            ubc = it.get("used_by_classes")
            fs_ = self.fs
            if src == "tf2cc" and not self.fs.read(mp) and OLDMERC and os.path.exists(os.path.join(OLDMERC, "oldmerc_items.json")):
                fs_ = VFS.VFS([("dir", os.path.join(OLDMERC, "staging", "tf2classified"))] + VFS.DEFAULT_ORDER)
            add(src, int(k), it, it.get("item_class") or "", it.get("item_slot"),
                [c for c, _ in ubc.pairs if c.capitalize() in CLASSES] if isinstance(ubc, kv.KV) else [], mp,
                it.get("model_world"), fs_, CREDITS[src])
            have.add(mp.lower())
        if B4 and os.path.isdir(B4):
            bfs = VFS.VFS([("dir", B4)] + VFS.DEFAULT_ORDER)
            for k, it in kv.load(os.path.join(B4, "scripts", "items", "items_game.txt"))[0].get("items_game").get("items").blocks():
                mp = it.get("model_player")
                if not k.isdigit() or not mp or not os.path.exists(os.path.join(B4, mp)):
                    continue                             # only models that differ from TF2C's (present in b4)
                ubc = it.get("used_by_classes")
                ic = it.get("item_class") or ("tf_weapon_shotgun" if "shotgun" in mp else "")
                add("tf2classic_b4", 90000 + int(k), it, ic, it.get("item_slot"),
                    [c for c, _ in ubc.pairs] if isinstance(ubc, kv.KV) else [], mp, it.get("model_world"), bfs,
                    CREDITS["tf2classic_beta"])
        return out


# ---------------------------------------------------------------- attribute rolling
HIGHER_IS_WORSE = re.compile(r"^(mult_postfiredelay|mult_reload_time|mult_deploy_time|mult_switch_from_wep_deploy_time|"
                             r"mult_spread_scale|mult_dmgtaken|mult_minigun_spinup_time|mult_flame_ammopersec|"
                             r"mult_cloak_meter_consume|mult_gesture_time_penalty|mult_dmg_falloff_unused|mult_single_wep_deploy_time|"
                             r"mult_airblast_cost|rocket_jump_dmg_reduction|stickybomb_charge_rate|mult_postfiredelay_scoped)")
HIGHER_IS_BETTER = re.compile(r"^(mult_dmg$|mult_dmg_vs|mult_clipsize|mult_maxammo|mult_projectile_speed|mult_explosion_radius|"
                              r"mult_bullets_per_shot|mult_player_movespeed|mult_health|mult_heal|mult_medigun|"
                              r"mult_cloak_meter_regen|mult_sniper_charge|mult_engy|mult_sentry|mult_projectile_range|"
                              r"mult_wpn_burn|mult_charge|mult_flame_size|mult_player_aiming_movespeed|mult_construction_value|"
                              r"mult_repair_value|effectbar_recharge_rate)")


def semantic_side(p):
    """'up'/'down' = side of 1.0 the value must be on for this definition's effect_type, when the
    mechanics of the attribute class are known; None otherwise."""
    c, eff = p["cls"] or "", p["effect"]
    if eff not in ("positive", "negative"):
        return None
    if HIGHER_IS_WORSE.search(c):
        return "down" if eff == "positive" else "up"
    if HIGHER_IS_BETTER.search(c):
        return "up" if eff == "positive" else "down"
    return None


def safety_range(p):
    """(lo, hi) multiplier bounds for a multiplicative class: engine/crash safety only
    (attrpool.GUARDS clamps), else DEFAULT_MULT_RANGE."""
    for rx, kind, par in attrpool.GUARDS:
        if kind == "clamp" and re.search(rx, p["cls"] or ""):
            return par[0], par[1]
    return DEFAULT_MULT_RANGE


def guard(p, v):
    """Crash-safety clamps (attrpool.GUARDS) - applied to every rolled value, whatever rolled it."""
    for rx, kind, par in attrpool.GUARDS:
        if kind == "clamp" and re.search(rx, p["cls"] or "") and isinstance(v, (int, float)):
            v = min(max(v, par[0]), par[1])
    return v


DEFAULT_MULT_RANGE = (0.05, 10.0)   # multipliers no guard covers: float scales, nothing divides by them
MIN_EFFECT = 0.15                   # (was 0.05) user 2026-11-28 + audit: +6% is a stat nobody notices


def roll_value(p, rng, extreme=False, mild=False):
    """Uniform over the definition's whole working range on the side its text requires
    (standing rule, user 2026-11-20: "truly random" so long as the item works and does what it
    says; extreme/mild are ignored - kept only for old callers). Multipliers: side of 1.0 from the
    mechanics when known (semantic_side), else from the displayed sign; range = the class's
    crash-safety bounds, starting MIN_EFFECT away from 1.0."""
    fmt, dirn = p["fmt"], p["direction"]
    s = (p.get("desc_text") or "")
    if dirn == "flag":
        v = 1
    else:
        sign = 1 if dirn == "pos" else -1
        sem = semantic_side(p)
        if fmt in ("value_is_percentage", "value_is_inverted_percentage"):
            if sem:
                up = sem == "up"
            else:
                up = (sign > 0) == (fmt == "value_is_percentage")
            lo, hi = safety_range(p)
            # log-uniform STRENGTH (user 2026-11-28: low values too, not almost always high ones):
            # x1.2-x2 is as likely per doubling as x5-x10, on both sides of 1.0
            if up:
                v = round(VR.log_uniform(rng, 1.0 + MIN_EFFECT, max(hi, 1.0 + 2 * MIN_EFFECT)), 2)
            else:
                v = round(1.0 / VR.log_uniform(rng, 1.0 / (1.0 - MIN_EFFECT), 1.0 / max(lo, 0.01)), 2)
        elif fmt == "value_is_additive_percentage":
            v = sign * round(VR.log_uniform(rng, 0.05, 1.0), 2)
        else:
            if re.search(r"second", s, re.I):
                m = round(VR.log_uniform(rng, 0.5, 30), 1)
            elif re.search(r"health|hp\b", s, re.I):
                m = max(1, int(round(VR.log_uniform(rng, 1, 300))))
            elif "%" in s:
                m = max(1, int(round(VR.log_uniform(rng, 1, 100))))
            else:
                m = max(1, int(round(VR.log_uniform(rng, 1, 10))))
            # a template that carries its own sign ("Per Shot: -%s1 ammo") takes the magnitude
            v = m if re.search(r"[-+]%s1", s) else sign * m
    if p.get("integer"):
        v = int(round(v))
    return guard(p, v)


def roll_attributes_v1(ctx, rng, fam, slot, recipe, item_class=None, classes=()):
    """The original roller (uniform over ~840 attributes): kept only as the report baseline."""
    want = recipe.get("n_attr") or rng.randint(3, 7)
    chosen, classes = [], set()
    cands = [p for p in ctx.pool if not p["cls"].startswith(("override_projectile_type", "custom_projectile_model"))]
    if fam not in ("rocket", "grenade", "projectile"):
        cands = [p for p in cands if not re.search(r"projectile|explosion|blast|sticky|pipe", p["cls"])]
    if fam == "melee":
        cands = [p for p in cands if not re.search(r"clip|reload|ammo|spread|bullets", p["cls"])]

    def weight(p):
        w = p["weight"].get(fam, 0.25)
        if p["hidden"]:
            w *= 0.35
        if not p.get("desc_text"):
            w *= 0.6
        return w

    def take(p):
        chosen.append(p)
        classes.add(p["cls"])

    for _ in range(recipe.get("mvm", 0)):
        m = [p for p in cands if p["mvm"] and p["cls"] not in classes]
        if m:
            take(m[rng.randrange(len(m))])
    for c in recipe.get("force", []):
        m = [p for p in cands if p["cls"] == c and p["cls"] not in classes]
        if m:
            take(m[0])
    while len(chosen) < want:
        rest = [p for p in cands if p["cls"] not in classes]
        ws = np.array([weight(p) for p in rest])
        take(rest[int(rng.choices(range(len(rest)), weights=ws)[0])])
    return finish_attributes(ctx, rng, chosen, fam, recipe)


def finish_attributes(ctx, rng, chosen, fam, recipe, mild=False, big=()):
    out = []
    for p in chosen:
        if "_sig" in p:                                # reviewed signature stat (signature.py): value preset
            e, v = p["_sig"], p["_sig_value"]
            if not isinstance(v, str):
                v = guard(p, v)
                if not SIG.check(e, v):
                    continue
            out.append(dict(name=p["name"], cls=p["cls"], value=v, disposition="signature", mvm=False, hidden=False,
                            read=True, base_def=p["name"], signature=e["key"], sig_status=SIG.status_of(e),
                            group="signature", gimmick=SIG.gk(e), needs="signature", relevant=True, joke=False))
            for c2, v2, s2 in e["extra"]:
                out.append(dict(name=ctx.sig_extra_def(c2, s2), cls=c2, value=v2, disposition="signature", mvm=False,
                                hidden=True, read=True, base_def=c2, signature=e["key"], sig_status=SIG.status_of(e),
                                group="signature", gimmick=SIG.gk(e), needs="signature", relevant=True, joke=False))
            continue
        v = attreffect.roll(p, rng)
        v = roll_value(p, rng) if v is None else guard(p, v)
        v = attreffect.clamp_for(p, getattr(ctx, "_item_class", None), v)
        props = getattr(ctx, "_weapon_props", None)
        if props is not None and not attreffect.observable(p, v, props):
            for _ in range(40):                        # clip / pellets / ammo per shot must work here
                v = guard(p, attreffect.roll(p, rng))
                if attreffect.observable(p, v, props):
                    break
            else:
                continue
        name = p["name"]
        # values with known mechanics follow the mechanics; TF2's own format then shows them as the
        # game would. Only a negative number in front of magnitude wording ("-50% slower") reads
        # wrong - then use a CustomSlop re-declaration of the same class with the flipped format.
        if p["fmt"] in ("value_is_percentage", "value_is_inverted_percentage") and semantic_side(p) \
                and not p["hidden"] and p.get("desc_text"):
            n = attrdesc.value_for(p["fmt"], v)
            if n < 0 and attrpool.MAGNITUDE_WORDS.search(p["desc_text"]):
                name = ctx.fixed_def(p)          # same attribute_class, flipped format: text reads true
        out.append(dict(name=name, cls=p["cls"], value=v, disposition=p["disposition"], mvm=p["mvm"],
                        hidden=p["hidden"], read=p["read_2024"] or p["in_5205"], base_def=p["name"]))
    if recipe.get("proj_model") and fam in ("rocket", "grenade"):
        out.append(dict(name="custom projectile model", cls="custom_projectile_model",
                        value=rng.choice(ctx.proj_models), disposition="guarded", mvm=False, hidden=True, read=True))
    return out


# roller (v2). Standing rule (user 2026-11-20): "truly random" so long as the item works and does
# what it says. The only constraints are ones an item needs to WORK: the stat is read for this item
# class (attrscope source gate), it is on the reviewed whitelist (attreffect: visible, right sign,
# an effect at the rolled value, applies to this item class), its mechanic exists for the wielding
# class (relevance needs/provides: e.g. cloak only does something for a Spy), one definition per
# attribute class (two would stack into one number), no conflicting/cancelling pair
# (attreffect.CONFLICTS), at most JOKE_MAX deliberate jokes. No weights, no forced upside/downside -
# superseded 2026-12-02 (user): the finished roll is shaped into a power TIER by balance.py (see there).
N_ATTR = (3, 6)          # stats per weapon, uniform (unchanged range)
# never a joke (user bug 2026-12-01, air dash on 26114 / 26160): a stat that promises the WIELDER a
# class ability another class has reads like a real perk that silently doesn't work - extra air
# jumps (Scout), cloak / disguise (Spy), heal / uber build (Medic's medigun). A joke must be an
# obvious mismatch about a mechanic the weapon/class visibly lacks ("+30% sentry damage" on a rocket)
JOKE_NEVER_TAGS = {"scout", "spy", "medigun"}
JOKE_NEVER_RX = re.compile(r"air_dash|doublejump|scattergun_has_knockback|cloak|disguise|feign|decloak|uber|medigun|"
                           r"healrate|overheal|maxammo|"
                           # inert downsides that read real on any weapon (balance audit 2026-12-02 gates them
                           # off as working stats there): not an obvious joke
                           r"self_mark_for_death|ammo_per_shot|blast_dmg_to_self|dmgself_push_force", re.I)
# stats customslop_mechanics.smx emulates on CustomSlop weapons (user 2026-12-01; cfg mechanics_plugin, default
# on): extra air jumps for ANY class while active, scattergun knockback on ANY damage-dealing weapon
PLUGIN_STATS = {"air_dash_count": "any", "set_scattergun_has_knockback": "damage"}
# a missing weapon mechanic / class system makes a stat provably inert (no clip -> clip stats do
# nothing, not a Spy -> no cloak); generic tags ("any", "fire", "unknown") don't, so never jokes
JOKE_INERT_TAGS = {"spy", "scout", "engineer", "medigun", "minigun", "sniperrifle", "scout_or_scattergun", "flame", "airblast",
                   "grenade_or_sticky", "rocket", "melee", "clip", "bullets", "projectile", "explosive", "headshot",
                   "backstab", "ammo", "syringe"}


def roll_attributes(ctx, rng, fam, slot, recipe, item_class=None, classes=()):
    """Attributes for one weapon (v3, user 2026-11-28 "the weapons are supposed to be crazy and varied"):
      - the candidates are what v2 allowed: read for this item class, on the reviewed whitelist, the
        mechanic exists for the wielding class, no conflicting pair (with the donor's base
        behaviour too)
      - a MECHANIC GROUP is drawn first (varietyrules.GROUPS: crit, damage, rate, ammo, shot, special,
        sustain, defence, mobility, on_hit), uniformly, then a stat in it: one stat per group, so
        nine crit variants no longer crowd out everything else
      - at least one core group (damage / rate / ammo / shot) when this weapon has any
      - cooldowns: a stat whose gimmick key (varietyrules.GIMMICK_KEYS: every "crit while airborne"
        variant is one key) was rolled in the last COOLDOWN['gimmick'] days is skipped while fresher
        ones exist (core numbers: COOLDOWN['core'] days); history = recipe["_history"]
      - 3..6 WORKING stats; 0..JOKE_MAX deliberate jokes come on top, never instead
    Values: varietyrules log-uniform rolls (finish_attributes / roll_value)."""
    if recipe.get("algo") == "v1":
        return roll_attributes_v1(ctx, rng, fam, slot, recipe, item_class, classes)
    classes = list(classes)
    hist = recipe.get("_history")
    base = list(recipe.get("_base_attrs") or ())
    base_cls = {x["cls"] for x in base}
    prov = relevance.provides(item_class or "", fam, classes, slot)
    if any(x["cls"] == "mod_max_primary_clip_override" and x["value"] <= 0 for x in base):
        prov = prov - {"clip"}                            # the donor fires straight from reserve ammo
    want = recipe.get("n_attr") or rng.randint(*N_ATTR)
    comedy = recipe.get("comedy")
    if comedy is None:
        comedy = rng.randint(0, attreffect.JOKE_MAX)
    comedy = min(int(comedy), attreffect.JOKE_MAX)
    ctx._weapon_props = weapon_props(ctx, item_class, classes, base)
    ctx._item_class = item_class
    every = [p for p in ctx.pool if not p["cls"].startswith(("override_projectile_type", "custom_projectile_model"))]
    vs = lambda p: bool(p.get("vscript") and ctx.cfg.get("vscript_installed"))          # noqa: E731
    cands = every
    if ctx.attr_scope is not None:      # read on this weapon / the active weapon, for this item class
        cands = [p for p in cands if vs(p) or attrscope.works_on(ctx.attr_scope.get(p["cls"]), item_class, ctx.attr_links)]
    plugin = ctx.cfg.get("mechanics_plugin", True)
    dmg_weapon = (item_class or "").lower() not in VR.NO_DAMAGE
    plug = lambda p: bool(plugin and p["cls"] in PLUGIN_STATS and (PLUGIN_STATS[p["cls"]] == "any" or dmg_weapon))  # noqa: E731
    if plugin and ctx.attr_scope is not None:         # the plugin makes them work on any item class
        cands += [p for p in every if plug(p) and p not in cands]
    cands = [p for p in cands if vs(p) or attreffect.allowed(p, item_class) or
             (plug(p) and attreffect.SPEC.get(p["name"]) and not p["hidden"] and p.get("desc_text"))]  # reviewed whitelist
    if plugin and not dmg_weapon:                     # no damage, no knockback to deal
        cands = [p for p in cands if p["cls"] != "set_scattergun_has_knockback"]
    # never a stat the live (SDK-based) code reads on the PLAYER on an item of another weapon type:
    # flame_* / flame size on a non-flamethrower, owner-read medigun stats on a non-healing weapon
    cands = [p for p in cands if not SIG.leaks(p["cls"], item_class)]
    nd = {id(p): ("any" if plug(p) else relevance.needs(p, ctx.attr_cat)) for p in cands}
    rel = [p for p in cands if nd[id(p)] in prov]                                        # mechanic exists
    # an override / flag the donor already sets is its identity: don't roll a second one of it
    rel = [p for p in rel if not (p["cls"] in base_cls and p["cls"].startswith(("mod_", "set_", "override")))]
    groups = {}
    for p in rel:
        groups.setdefault(VR.group_of(p), {}).setdefault(p["cls"], []).append(p)
    if (item_class or "").lower() in VR.NO_DAMAGE:
        # mediguns, lunchboxes, banners, jars never deal damage: damage / crit / on-hit / firing
        # stats would be silent no-ops on them (the jokes stay the only deliberate no-ops)
        groups = {g: {c: ds for c, ds in v.items() if not VR.ON_HIT_RX.search("%s %s" % (c, ds[0]["name"]))}
                  for g, v in groups.items() if g in VR.NO_DAMAGE_GROUPS}
        groups = {g: v for g, v in groups.items() if v}
    chosen, used = [], set()
    allused = lambda: used | base_cls                                                   # noqa: E731

    def free(c):
        return c not in used and not attreffect.conflicts(c, allused())

    def take(p):
        chosen.append(p)
        used.add(p["cls"])
        if hist is not None:
            hist.add("gimmick", VR.gimmick_key(p))

    for c in recipe.get("force", []):                    # explicit recipe (first-deploy / tests only)
        m = [p for p in cands if p["cls"] == c and free(c)]
        if m:
            take(m[0])
    for _ in range(recipe.get("mvm", 0)):
        m = [p for p in rel if p["mvm"] and free(p["cls"])]
        if m:
            take(m[rng.randrange(len(m))])
    # SIGNATURE stats first (user 2026-12-01: stats tailored to the weapon TYPE): reviewed per entry
    # in signature.py, so the scope / relevance gates don't apply; values still pass guard() +
    # signature.check() in finish_attributes. Only "verified" entries unless cfg
    # signature_allow_untested. Damage-dealing kinds: 1..min(3, want-1); no-damage kinds: most of it.
    if recipe.get("signature", True) and not recipe.get("algo") == "v1":
        dmg = (item_class or "").lower() not in VR.NO_DAMAGE
        for e, v, vi in SIG.pick(ctx, rng, item_class, classes, want - len(chosen), base, hist, free, dmg):
            p = sig_row(ctx, e, v, vi)
            chosen.append(p)
            used.add(p["cls"])
            used.update(c2 for c2, _, _ in e["extra"])
            if hist is not None:
                hist.add("gimmick", SIG.gk(e))
    # AMMO pass (user 2026-12-02: "surprised how conservative customslop has been with clip and
    # reserve ammo sizes"): clip size had to win the shared "ammo" group against ammo-per-shot,
    # and reserve ammo (read on the player) never passed the scope gate. Now a gun in a primary /
    # secondary slot gets, with cfg ammo_stat_chance, a clip and/or reserve stat over their full
    # working ranges; the reserve stat for ITS OWN slot only, so it only changes its own reserve.
    if (recipe.get("ammo_pass", True) and slot in ("primary", "secondary") and dmg_weapon
            and not recipe.get("algo") == "v1" and rng.random() < ctx.cfg.get("ammo_stat_chance", 0.45)):
        props = ctx._weapon_props or {}
        names = ["maxammo %s increased" % slot, "maxammo %s reduced" % slot]
        if props.get("clip"):
            names += ["clip size bonus", "clip size penalty"]
        rng.shuffle(names)
        n_ammo = 2 if rng.random() < ctx.cfg.get("ammo_stat_second", 0.3) else 1
        by_name = {p["name"]: p for p in ctx.pool}
        for nm in names:
            p = by_name.get(nm)
            if n_ammo <= 0 or len(chosen) >= want or p is None or not free(p["cls"]):
                continue
            if attreffect.SPEC.get(nm) is None:
                continue
            take(p)
            n_ammo -= 1

    def open_classes(g):
        return sorted(c for c in groups.get(g, {}) if free(c))

    avail = [g for g in sorted(groups) if open_classes(g)]
    order = rng.sample(avail, len(avail))
    core = [g for g in order if g in VR.CORE_GROUPS]
    if core and not any(g in VR.CORE_GROUPS for g in order[:max(1, want - len(chosen))]):
        g = core[0]                                      # guarantee one core group among the picks
        order.remove(g)
        order.insert(rng.randrange(max(1, want - len(chosen))), g)
    def age_of(g, c):
        return hist.age("gimmick", VR.gimmick_key(groups[g][c][0])) if hist is not None else 10 ** 6

    def days_of(g):
        return VR.COOLDOWN["core"] if g in VR.CORE_GROUPS else VR.COOLDOWN["gimmick"]

    def mine():
        return {VR.gimmick_key(p) for p in chosen}     # one stat per gimmick key on a weapon

    def pick_in(g, cl):
        defs = groups[g][cl[rng.randrange(len(cl))]]
        take(defs[rng.randrange(len(defs))])             # that class's definitions (bonus / penalty)

    # pass 1: only groups that still have a stat off cooldown (a group whose every stat is cooling
    # down is skipped, so the draw moves to fresh mechanics instead of repeating the least-stale one)
    stale = []
    for g in order:
        if len(chosen) >= want:
            break
        cl = open_classes(g)
        if not cl:
            continue
        fresh = [c for c in cl if age_of(g, c) >= days_of(g)]
        if fresh:
            pick_in(g, fresh)
        else:
            stale.append(g)
    # core guarantee even when every core stat is cooling down (core cooldowns are short anyway)
    if core and not any(VR.group_of(p) in VR.CORE_GROUPS for p in chosen):
        g = next((g for g in stale if g in VR.CORE_GROUPS and open_classes(g)), None)
        if g:
            stale.remove(g)
            pick_in(g, VR.cooldown_filter(open_classes(g), lambda c: age_of(g, c), days_of(g)))
    # pass 2: out of fresh gimmicks -> more core NUMBERS (a second fire-rate / clip / spread / ...
    # stat; their values vary wildly anyway) rather than a gimmick seen in the last days
    core_open = [g for g in order if g in VR.CORE_GROUPS]
    while len(chosen) < want:
        opts = [(g, c) for g in core_open for c in open_classes(g)
                if age_of(g, c) >= days_of(g) and VR.gimmick_key(groups[g][c][0]) not in mine()]
        if not opts:
            break
        g, c = opts[rng.randrange(len(opts))]
        pick_in(g, [c])
    # pass 3 (only below the 3-stat minimum): another core NUMBER first (even one rolled earlier
    # tonight - its value differs), and a stale gimmick only when the weapon has no core stats at
    # all (lunchbox, medigun): then the one used LEAST in the gimmick window
    floor = min(want, N_ATTR[0])

    def staleness(g, c, window=None):
        k = VR.gimmick_key(groups[g][c][0])
        return (hist.count("gimmick", k, window or VR.COOLDOWN["gimmick"]) if hist is not None else 0, -age_of(g, c))
    while len(chosen) < floor:
        opts = [(g, c) for g in core_open for c in open_classes(g) if VR.gimmick_key(groups[g][c][0]) not in mine()]
        if not opts:
            break
        best = min(staleness(g, c, 7) for g, c in opts)
        g, c = rng.choice([x for x in opts if staleness(x[0], x[1], 7) == best])
        pick_in(g, [c])
    while len(chosen) < floor:
        opts = [(g, c) for g in stale for c in open_classes(g) if VR.gimmick_key(groups[g][c][0]) not in mine()]
        if not opts:
            break
        best = min(staleness(g, c) for g, c in opts)
        g, c = rng.choice([x for x in opts if staleness(*x) == best])
        pick_in(g, [c])
    jokes = []
    if comedy:
        # deliberate jokes: a reviewed, visible stat that is provably INERT here - weapon-scoped (never
        # read on the player, so it cannot leak onto other weapons) and either not read for this item
        # class at all, or for a mechanic this weapon/class doesn't have ("+30% sentry damage" on a
        # rocket launcher). Marked joke=True in the summary. Added ON TOP of the working stats.
        jp = []
        sig_cls = SIG.kind_classes(item_class)
        for p in every:
            if p.get("vscript") or not attreffect.SPEC.get(p["name"]) or p["hidden"] or not p.get("desc_text"):
                continue
            info = ctx.attr_scope.get(p["cls"]) if ctx.attr_scope is not None else None
            if not info or info["verdict"] != "safe":
                continue
            works = attrscope.works_on(info, item_class, ctx.attr_links) and attreffect.allowed(p, item_class)
            need = relevance.needs(p, ctx.attr_cat)
            if SIG.leaks(p["cls"], item_class):
                continue                                 # read on the player live: not inert
            if relevance.needs(p, ctx.attr_cat) in JOKE_NEVER_TAGS or JOKE_NEVER_RX.search(p["cls"] or ""):
                continue                                 # reads like a real class perk
            if p["cls"] in sig_cls:
                continue                                 # signature.py: this stat works on this weapon type
            if not works or (need not in prov and need in JOKE_INERT_TAGS):
                jp.append(p)
        for _ in range(comedy):
            q = [p for p in jp if free(p["cls"])]
            if not q:
                break
            j = q[rng.randrange(len(q))]
            chosen.append(j)
            used.add(j["cls"])
            jokes.append(j)
    out = finish_attributes(ctx, rng, chosen, fam, recipe)
    # POWER BUDGET (user 2026-12-02, balance.py): draw a tier, then re-draw values / add real
    # compensating downsides until the weapon's power lands in the tier's band ('wild' = untouched)
    joke_names = {p["name"] for p in jokes}
    for a in out:
        if not a.get("signature") and (a.get("base_def") or a["name"]) in joke_names:
            a["joke"] = True
    if recipe.get("signature", True):
        sig_c = SIG.candidates(item_class, classes, bool(ctx.cfg.get("signature_allow_untested")), base)
    else:
        sig_c = []
    out = BAL.shape(ctx, rng, out, dict(
        chosen=chosen, used=used, free=free, hist=hist, fam=fam, item_class=item_class, classes=classes, base=base,
        floor=floor, pool=[p for g in groups.values() for ds in g.values() for p in ds], sig=sig_c,
        extra=BAL.extra_entries()), recipe)
    by_name = {}
    for p in chosen:
        by_name.setdefault(p["name"], p)
    joke_ids = {id(p) for p in jokes}
    for a in out:
        if a.get("signature"):
            continue                                     # annotated in finish_attributes
        p = by_name.get(a.get("base_def") or a["name"])
        if p is None:
            continue
        a["needs"] = nd.get(id(p)) or relevance.needs(p, ctx.attr_cat)
        a["relevant"] = a["needs"] in prov
        a["joke"] = id(p) in joke_ids
        a["group"] = VR.group_of(p)
        a["gimmick"] = VR.gimmick_key(p)
    return base + out


def sig_row(ctx, e, v, vi):
    """A pool-row-shaped dict for a signature entry (finish_attributes emits it)."""
    if e["pool"]:
        p = dict(ctx.pool_all[e["pool"]])
    else:
        name = ctx.sig_def(e, vi)
        d = ctx.attr_registry[name]
        p = dict(name=name, cls=e["cls"], fmt=d["fmt"], effect=d["effect"], hidden=False, desc_text=d["desc_text"],
                 mvm=False, read_2024=True, in_5205=True, direction="flag", integer=False, weight={})
    p.update(_sig=e, _sig_value=v, _sig_vi=vi, disposition="signature")
    return p


# display-only / Merc-only / tf2cc-plugin attributes never carried over from a donor
BASE_SKIP = re.compile(r"separator|custom hand viewmodel|custom_hand_viewmodel|item style|killstreak|"
                       r"min_viewmodel_offset|^customslop", re.I)


def base_attributes(ctx, donor):
    """The donor's OWN attributes (user 2026-11-28: a weapon "fires in a similar way" to its origin
    "before they are tweaked"): every donor attribute whose class 5205 itself reads, re-declared as a
    hidden CustomSlop definition of the same class. Attributes only a tf2cc plugin implements (burst
    fire, custom ammo type, ...) can't work on a new item and are skipped."""
    info, engine = ctx._attr_info()
    vals, order, integer, src_name = {}, [], {}, {}

    def put(cls, v, is_int, an):
        if cls in vals and cls.startswith("mult_"):
            vals[cls] = vals[cls] * v                     # two scales of one class multiply in game
        else:
            if cls not in vals:
                order.append(cls)
            vals[cls] = v
        integer[cls], src_name[cls] = is_int, an
    if donor.get("_carrier"):
        for cls, v in emulate_on_carrier(ctx, donor["kv"].get("item_class"), donor["_carrier"]):
            put(cls, v, cls.startswith(("mod_", "set_")), "emulate %s" % donor["kv"].get("item_class"))
    at = donor["kv"].get("attributes")
    for an, av in (at.pairs if isinstance(at, kv.KV) else ()):
        val = av.get("value") if isinstance(av, kv.KV) else av
        d = info.get(an.lower())
        if d is None or d["string"] or BASE_SKIP.search(an) or BASE_SKIP.search(d["cls"]):
            continue
        if d["cls"] not in engine:
            continue
        try:
            v = float(val)
        except (TypeError, ValueError):
            continue
        put(d["cls"], v, d["integer"], an)
    out = []
    for cls in order:
        v = int(round(vals[cls])) if integer[cls] else round(vals[cls], 4)
        out.append(dict(name=ctx.base_def(cls, integer[cls]), cls=cls, value=v, disposition="base", mvm=False,
                        hidden=True, read=True, base_def=src_name[cls], base=True))
    return out


def emulate_on_carrier(ctx, own_ic, carrier):
    """Base attributes that make `carrier` fire like `own_ic` (ratios of their 5205 weapon scripts:
    damage, pellets, fire delay, spread, clip, whole-clip reload time)."""
    def stats(ent):
        t = (ctx.fs.read("scripts/%s.txt" % ent) or b"").decode("latin-1")
        g = lambda k: (lambda m: float(m.group(1)) if m else None)(re.search(r'"?%s"?\s+"?(-?[0-9.]+)' % k, t, re.I))  # noqa: E731
        return dict(dmg=g("Damage"), pel=g("BulletsPerShot"), delay=g("TimeFireDelay"), spread=g("Spread"),
                    clip=g("clip_size"), reload=g("TimeReload"))
    a = stats(taunts.entity(own_ic, "Engineer") or own_ic)
    b = stats(taunts.entity(carrier, "Engineer") or carrier)
    out = []
    for cls, k in (("mult_dmg", "dmg"), ("mult_bullets_per_shot", "pel"), ("mult_postfiredelay", "delay"),
                   ("mult_spread_scale", "spread")):
        if a.get(k) and b.get(k) and abs(a[k] / b[k] - 1) > 0.01:
            out.append((cls, a[k] / b[k]))
    if a.get("clip") and a["clip"] > 0:
        out.append(("mod_max_primary_clip_override", int(a["clip"])))
    if a.get("reload") and b.get("reload"):
        out.append(("set_scattergun_no_reload_single", 1))   # the whole clip at once, like the donor
        out.append(("mult_reload_time", a["reload"] / b["reload"]))
    return out


def weapon_props(ctx, item_class, classes, base=()):
    """clip / bullets per shot from the 5205 weapon script of the entity the item really is."""
    ent = item_class or ""
    try:
        if classes:
            ent = taunts.entity(item_class, sorted(classes)[0]) or ent
    except Exception:
        pass
    out = {}
    for nm in (ent, item_class or ""):
        d = ctx.fs.read("scripts/%s.txt" % nm) if nm else None
        if d is None:
            continue
        t = d.decode("latin-1")
        m = re.search(r'"?clip_size"?\s+"?(-?\d+)', t, re.I)
        b = re.search(r'"?BulletsPerShot"?\s+"?(\d+)', t, re.I)
        out = dict(clip=int(m.group(1)) if m else None, bullets=int(b.group(1)) if b else 1)
        break
    for a in base or ():                       # the donor's own behaviour changes the base numbers
        if a["cls"] == "mod_max_primary_clip_override":
            out["clip"] = int(a["value"]) if a["value"] > 0 else None     # -1: no clip at all
        elif a["cls"] == "mult_clipsize" and out.get("clip"):
            out["clip"] = max(1, int(out["clip"] * a["value"] + 0.5))
        elif a["cls"] == "mult_bullets_per_shot":
            out["bullets"] = max(1, int((out.get("bullets") or 1) * a["value"] + 0.5))
    return out


# ---------------------------------------------------------------- assets
def resolve_vmt(ctx, model, tex):
    for cd in model.cdmaterials:
        rel = "materials/" + re.sub("/+", "/", (cd + tex).replace(chr(92), "/")).lstrip("/").lower() + ".vmt"
        d = ctx.fs.read(rel)
        if d is not None:
            t = d.decode("latin-1")
            if re.match(r'\s*"?patch"?', t, re.I):          # Patch: take the included material's body
                inc = re.search(r'"?include"?\s+"([^"]+)"', t, re.I)
                if inc:
                    base = ctx.fs.read(inc.group(1).replace("\\", "/"))
                    if base is not None:
                        b = base.decode("latin-1")
                        for k, v in re.findall(r'"(\$[^"]+)"\s+"([^"]*)"', t):
                            b = re.sub(r'("%s"\s+)"[^"]*"' % re.escape(k), lambda mm: mm.group(1) + '"%s"' % v, b, flags=re.I) \
                                if re.search(re.escape(k), b, re.I) else b.replace("{", '{\n\t"%s" "%s"' % (k, v), 1)
                        t = b
            return rel, t
    return None, None


def set_basetexture(vmt_text, new):
    """VMT text with $basetexture pointed at new (key/value quoted or not, as TF2C's own VMTs vary:
    the old '"$basetexture" "x"'-only pattern left unquoted ones on the ORIGINAL texture, so those
    weapons failed the recolour_complete gate)."""
    return re.sub(r'^(\s*"?\$basetexture"?\s+)"?[^"\s]+"?', lambda m_: m_.group(1) + '"%s"' % new, vmt_text,
                  count=1, flags=re.I | re.M)


def recolour_model_textures(ctx, model, out_files, matdir, op, done):
    """For every texture the model names: copy its VMT into matdir with a recoloured basetexture."""
    for tex in model.textures:
        rel, t = resolve_vmt(ctx, model, tex)
        if not t:
            continue
        bt = VMR.basetexture(t)               # quoted or not, with or without .vtf
        if not bt:
            continue
        if bt not in done:
            raw = ctx.fs.read("materials/" + bt + ".vtf")
            if raw is None:
                continue
            w, h, img, info = vtf.decode(raw)
            if max(w, h) > TEX_MAX:
                k = TEX_MAX / max(w, h)
                img = np.asarray(Image.fromarray(img, "RGBA").resize((int(w * k), int(h * k)), Image.LANCZOS))
            rgb = img[..., :3].astype(np.float32) / 255
            out = RC.hsv_transform(rgb, **op["global"])
            if op.get("mask") is not None and op["mask"].shape[:2] == img.shape[:2]:
                m = op["mask"][..., None]
                out = out * (1 - m) + RC.hsv_transform(out, **op["section"]) * m
            res = np.dstack([(out * 255 + .5).astype(np.uint8), img[..., 3]])
            name = "%s_%d" % (os.path.basename(bt), len(done))
            dst = os.path.join(out_files, "materials", matdir, name + ".vtf")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            fmt = 13 if res[..., 3].min() >= 250 else 15      # DXT1 unless the alpha channel is used
            open(dst, "wb").write(vtf.encode(res, fmt=fmt, mips=info["mips"] > 1, flags=info["flags"] & ~0x4000))
            done[bt] = matdir + "/" + name
        t2 = set_basetexture(t, done[bt])
        vp = os.path.join(out_files, "materials", matdir, tex.lower() + ".vmt")
        os.makedirs(os.path.dirname(vp), exist_ok=True)
        open(vp, "w", encoding="latin-1", newline="").write(t2)


def extract_model(ctx, rel, dst_dir):
    base = rel[:-4]
    got = []
    for ext in (".mdl", ".vvd", ".dx90.vtx", ".phy"):
        d = ctx.fs.read(base + ext)
        if d is not None:
            p = os.path.join(dst_dir, base.replace("/", os.sep) + ext)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(d)
            got.append(p)
    return os.path.join(dst_dir, rel.replace("/", os.sep))


def quality_gate(orig_img, new_img):
    """Render-based gate: silhouette area within x0.4..x3 of the stock model's, no large new
    near-black regions (faceting / exposed interiors), something visible at all."""
    a0 = np.asarray(orig_img)[..., 3] > 128
    a1 = np.asarray(new_img)[..., 3] > 128
    if a1.sum() < 500:
        return False, "empty render"
    ratio = a1.sum() / max(1, a0.sum())
    lum0 = np.asarray(orig_img)[..., :3].mean(-1)
    lum1 = np.asarray(new_img)[..., :3].mean(-1)
    dark0 = (lum0[a0] < 12).mean() if a0.any() else 0
    dark1 = (lum1[a1] < 12).mean()
    # fragmentation: a mutation must not split the weapon into floating shards / spikes
    c0, c1 = blobs(a0), blobs(a1)
    spiky = thinness(a1) - thinness(a0)
    ok = 0.4 <= ratio <= 3.0 and dark1 - dark0 < 0.05 and c1 <= c0 + 1 and spiky < 0.02
    return bool(ok), "area x%.2f, near-black %.3f -> %.3f, pieces %d -> %d, thin-edge %+.3f" % (
        ratio, dark0, dark1, c0, c1, spiky)


def blobs(mask, min_px=40):
    """Connected silhouette pieces (4-connected) larger than min_px, at 128 px."""
    from PIL import Image as _I
    m = np.asarray(_I.fromarray((mask * 255).astype(np.uint8)).resize((128, 128), _I.NEAREST)) > 127
    lab = np.zeros(m.shape, int)
    n = 0
    for y0, x0 in zip(*np.nonzero(m)):
        if lab[y0, x0]:
            continue
        n += 1
        stack, size = [(y0, x0)], 0
        lab[y0, x0] = n
        while stack:
            y, x = stack.pop()
            size += 1
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                yy, xx = y + dy, x + dx
                if 0 <= yy < 128 and 0 <= xx < 128 and m[yy, xx] and not lab[yy, xx]:
                    lab[yy, xx] = n
                    stack.append((yy, xx))
        if size < min_px:
            n -= 0          # tiny specks are counted below
            lab[lab == n] = -1
    return len([k for k in np.unique(lab) if k > 0])


def thinness(mask):
    """Share of silhouette pixels that vanish after a 2-px erosion (slivers, spikes)."""
    from PIL import Image as _I, ImageFilter as _F
    im = _I.fromarray((mask * 255).astype(np.uint8))
    er = np.asarray(im.filter(_F.MinFilter(5))) > 127
    return float(1 - er.sum() / max(1, mask.sum()))


WHACKY = {   # effect -> (mild, extreme) strength range; applied past the pivot, grip always protected
    "droop": (0.08, 0.45), "twist": (25, 160), "bend": (10, 45), "flare": (0.5, 2.6),
    "distend": (0.35, 1.4), "squash": (1.25, 2.4), "wobble": (0.01, 0.05), "stretch": (1.15, 2.1),
}
AFFINE_SAFE = ("stretch", "squash", "droop", "distend")   # what coarse meshes get (piecewise-affine)


def mesh_params(rng, recipe, attempt, coarse=False):
    extreme = recipe.get("extreme")
    pool = list(AFFINE_SAFE if coarse else WHACKY)
    k = rng.choice([1, 2, 2, 3]) if attempt == 0 else 1
    p = dict(pivot=round(rng.uniform(0.3, 0.55), 2),
             parts=dict(seed=rng.randrange(1 << 30), scale=[0.55, 1.9] if extreme else [0.7, 1.5],
                        fraction=round(rng.uniform(0.3, 0.8), 2)), effects=[])
    for eff in rng.sample(pool, k):
        lo, hi = WHACKY[eff]
        x = rng.uniform(lo, hi) if extreme or rng.random() < 0.5 else rng.uniform(lo, (lo + hi) / 2)
        x = x * (0.6 if attempt == 1 else 1.0)          # second attempt: tone it down
        sign = rng.choice([-1, 1])
        if eff == "droop":
            p["droop"] = round(x, 3)
        elif eff == "twist":
            p["twist"] = round(sign * x, 1)
        elif eff == "bend":
            p.update(bend=round(sign * x, 1), bend_plane=rng.choice([0, 90, 45]))
        elif eff == "flare":
            p["flare"] = round(x, 2)
        elif eff == "distend":
            p.update(bulge=round(x, 2), bulge_at=round(rng.uniform(0.55, 0.9), 2), bulge_width=round(rng.uniform(0.06, 0.14), 2))
        elif eff == "squash":
            p["squash"] = round(x if rng.random() < 0.5 else 1 / x, 2)
        elif eff == "wobble":
            p.update(wobble=round(x, 3), wobble_freq=round(rng.uniform(1.5, 4.5), 1))
        elif eff == "stretch":
            p["stretch"] = round(x if rng.random() < 0.7 else rng.uniform(0.65, 0.9), 2)
        p["effects"].append(eff)
    if attempt >= 2:
        p = dict(stretch=round(rng.uniform(1.1, 1.5), 2), pivot=p["pivot"], effects=["stretch"])
    return p


# ---------------------------------------------------------------- the weapon
def weapon_type(item_class):
    """A weapon TYPE for variety rules: the item class (shovel/crowbar/lead pipe are all shovels)."""
    return (item_class or "").lower()


def pick_donor(rng, pool, recipe):
    """Donor choice with variety (user: no same weapon type two nights in a row). Hard: no type from
    the previous night's batch or already made tonight (recipe avoid_types). Soft: types used in the
    last nights weigh less (recipe recent_types {type: weight factor}), and a slot already used
    tonight weighs less (recipe taken_slots)."""
    avoid = set(recipe.get("avoid_types") or ())
    cand = [d for d in pool if weapon_type(d["kv"].get("item_class")) not in avoid] or list(pool)
    recent = recipe.get("recent_types") or {}
    slots = set(recipe.get("taken_slots") or ())
    wts = [recent.get(weapon_type(d["kv"].get("item_class")), 1.0) * (0.35 if d["slot"] in slots else 1.0) for d in cand]
    return cand[int(rng.choices(range(len(cand)), weights=wts)[0])]


REVOLVERS = {"tf_weapon_revolver", "tf_weapon_revolver_secondary"}
# mechanics the live 5205 code gates on the wielding CLASS - only on test-server / in-game evidence.
# The TF2 SDK gates lunchbox eating to Heavy (Scout drinks), but live TF2C lets EVERY class eat
# (user 2026-12-01: an Engineer ate a CustomSlop lunchbox in game; TF2C added it for randomizer),
# so nothing is gated today.
CLASS_GATED = {}


def taunt_plan(ctx, cls, ic, anim_slot=None):
    """True = a stock taunt rule exists; a response name = CustomSlop will add an item rule borrowing
    the class's stock taunt for the weapon's role (tauntrules.py, cfg taunt_rules, default on);
    None = the class can't taunt with it."""
    if taunts.ok(ctx.fs, cls, ic):
        return True
    if not ctx.cfg.get("taunt_rules", True):
        return None
    ent = taunts.entity(ic, cls) or ic
    return TR.response_for(ctx.fs, cls, VR.weapon_role(ctx.fs, ent, anim_slot), ent)


def fits(ctx, donor, slot, ics, own_slot=True):
    """[(class, item_class, schema keys)] for giving `donor` to a class in loadout `slot` as one of
    `ics` (its own item class / behaviour twins), checked per class:
      - slot rule: the weapon's bucket = the class's stock weapon bucket in that slot (slot keys work)
      - taunt rule: the class can taunt with it
      - third-person rule: the class's player model has the weapon's activity set (no T-pose)
    Revolvers (user 2026-11-28: "revolvers cause issues unless handled like merc's six-shooter"):
    their script bucket is Spy's; for every other class they get tf2cc's Six-Shooter keys,
    "bucket" "1" + "anim_slot" "SECONDARY", and are checked against those."""
    # in another slot the donor's own anim_slot would be wrong (a primary shotgun held as a secondary
    # would keep the primary pose): cross-slot weapons use the entity's own WeaponType role
    anim_slot = donor["kv"].get("anim_slot") if own_slot else None
    res = []
    for c in CLASSES:
        if slot not in CLASS_SLOTS[c]:
            continue
        for ic in ics:
            if ic in CLASS_GATED and c not in CLASS_GATED[ic]:
                continue
            if ic in REVOLVERS and c != "Spy":
                keys = {"bucket": "1", "anim_slot": "SECONDARY"}
                ok = (slot == "secondary" and 1 in slotrule.stock_buckets(c, "secondary")
                      and taunt_plan(ctx, c, ic, "SECONDARY") and VR.anim_ok(ctx.fs, c, ic, "SECONDARY"))
            else:
                keys = {"anim_slot": anim_slot} if anim_slot else {}
                ok = (slotrule.ok(c, ic, slot) and taunt_plan(ctx, c, ic, anim_slot)
                      and VR.anim_ok(ctx.fs, c, ic, anim_slot))
            if ok:
                res.append((c, ic, keys))
                break
    return res


def eligible(ctx, donor):
    """[(class, item_class)] this donor can be given to in its OWN slot (user 2026-11-28: "own slot
    always", off-class often): its own item class or a behaviour twin (varietyrules.twins), else a
    slot-native carrier that emulates it (tf2cc's method), passing fits(). Arms are not a limit:
    TF2C's c_model arms fit every class. Cached per donor; schema keys in donor["_keys"]."""
    if "_elig" in donor:
        return donor["_elig"]
    slot, ic0 = donor["slot"], donor["kv"].get("item_class")
    out = fits(ctx, donor, slot, VR.twins(ic0))
    carrier = VR.CARRIERS.get((donor["fam"], slot))
    if not out and carrier and carrier != ic0:
        # a gun whose own item class no class accepts in this slot rides on a slot-native carrier
        # (the generic shotgun); base_attributes() makes it fire like the donor's own weapon script
        out = fits(ctx, donor, slot, VR.twins(carrier))
        if out:
            donor["_carrier"] = carrier
    donor["_keys"] = {(c, slot): k for c, _, k in out}
    donor["_elig"] = [(c, ic) for c, ic, _ in out]
    return donor["_elig"]


def cross_fits(ctx, donor, slot):
    """[(class, item_class)] for the semi-rare CROSS-SLOT roll (user 2026-11-28: "cross-slot option
    fairly semirare"): the donor in another loadout slot the class has, with its OWN item class or
    a behaviour twin only (no carrier: it must work natively there - e.g. an Engineer's primary
    shotgun as a Soldier / Pyro / Heavy secondary), passing the same fits() rules."""
    if slot == donor["slot"]:
        return eligible(ctx, donor)
    cache = donor.setdefault("_cross", {})
    if slot not in cache:
        out = fits(ctx, donor, slot, VR.twins(donor["kv"].get("item_class")), own_slot=False)
        donor.setdefault("_keys", {}).update({(c, slot): k for c, _, k in out})
        cache[slot] = [(c, ic) for c, ic, _ in out]
    return cache[slot]


def is_home(donor, cls):
    """The donor is one of this class's own stock weapons (Merc/tf2cc items have no stock class)."""
    return donor["src"] not in labels.TF2CC_SRCS and cls.lower() in {c.lower() for c in donor["classes"]}


def plan_weapon(ctx, rng, slot, hist, avoid_classes=(), avoid_models=(), cross=False):
    """Tonight's (donor, class) for one slot with the long cooldowns (user 2026-11-28):
    class = the eligible class used least in the last COOLDOWN['class_window'] days (not one already
    used tonight when possible; ties: longest unused, then random); donor = one whose model is
    unused for >= COOLDOWN['model'] days (else the longest unused) and whose item class is unused
    for >= COOLDOWN['item_class'] days (else the longest unused), then uniformly random.
    Home vs off-class (user 2026-12-01: off-class "less common, maybe 35%"): with cfg off_class the
    donor is another class's weapon (or a Merc/tf2cc item, which has no stock class), otherwise one
    of the class's own; the other side only when that side has no donor fresh off its model cooldown."""
    cd = VR.COOLDOWN
    # cross=True: donors from ANOTHER slot that work natively in this one (cross_fits)
    el = (lambda d: cross_fits(ctx, d, slot)) if cross else (lambda d: eligible(ctx, d))     # noqa: E731
    pool = [d for d in ctx.donors if (d["slot"] != slot if cross else d["slot"] == slot) and el(d)
            and VR.model_key(d["mp"]) not in set(avoid_models)]
    if not pool:
        raise RuntimeError("no %seligible donor for slot %s" % ("cross-slot " if cross else "", slot))
    by_class = {}
    for d in pool:
        for c, _ in el(d):
            by_class.setdefault(c, []).append(d)
    cls = [c for c in by_class if c not in set(avoid_classes)] or list(by_class)
    rank = lambda c: (hist.count("class", c, cd["class_window"]), -min(hist.age("class", c), 10 ** 5))  # noqa: E731
    best = min(rank(c) for c in cls)
    cl = rng.choice(sorted(c for c in cls if rank(c) == best))
    ds = by_class[cl]
    home = [d for d in ds if is_home(d, cl)]
    away = [d for d in ds if not is_home(d, cl)]
    # user 2026-12-02: a class's OWN weapons first - each own model at most home_weekly_max times in
    # any 7 days (least used first) - then the class's own weapons from its other slots that work
    # in this slot, and only then another class's weapon; plus the rare deliberate off-class roll
    cap = ctx.cfg.get("home_weekly_max", 3)
    uses = lambda d: hist.count("model", VR.model_key(d["mp"]), 7)                                  # noqa: E731
    open_home = [d for d in home if uses(d) < cap]
    want_home = rng.random() >= ctx.cfg.get("off_class", 0.06)
    if want_home and open_home:
        least = min(uses(d) for d in open_home)
        ds = [d for d in open_home if uses(d) == least]
    elif want_home and cross:
        # a cross-slot roll that should be home but has no open home donor becomes a normal roll
        # (the caller catches this) instead of an off-class weapon
        raise RuntimeError("cross-slot: no home donor for %s" % cl)
    elif want_home and own_other_slots(ctx, slot, cl, hist, cap, avoid_models):
        # own slot used up this week: the class's own weapon from another slot (the caller sees
        # donor["slot"] != slot and makes it a cross-slot weapon)
        xs = own_other_slots(ctx, slot, cl, hist, cap, avoid_models)
        least = min(uses(d) for d in xs)
        xs = [d for d in xs if uses(d) == least]
        xs = VR.cooldown_filter(xs, lambda d: hist.age("item_class", VR.type_key(dict(cross_fits(ctx, d, slot))[cl])),
                                cd["item_class"])
        return xs[rng.randrange(len(xs))], cl
    else:
        ds = VR.cooldown_filter(away or home, lambda d: hist.age("model", VR.model_key(d["mp"])), cd["model"])
    ic_of = lambda d: dict(el(d))[cl]                                                                   # noqa: E731
    ds = VR.cooldown_filter(ds, lambda d: hist.age("item_class", VR.type_key(ic_of(d))), cd["item_class"])
    return ds[rng.randrange(len(ds))], cl


def own_other_slots(ctx, slot, cls, hist, cap, avoid_models=()):
    """The class's OWN weapons from its other slots that work natively in `slot` (cross_fits),
    each used fewer than `cap` times in the last 7 days."""
    out = []
    for d in ctx.donors:
        if d["slot"] == slot or not is_home(d, cls) or VR.model_key(d["mp"]) in set(avoid_models):
            continue
        if hist.count("model", VR.model_key(d["mp"]), 7) >= cap:
            continue
        if cls in dict(cross_fits(ctx, d, slot)):
            out.append(d)
    return out


def choose_classes(ctx, rng, donor, recipe):
    """Classes + item_class for a donor (origin slot, behaviour twin, slot/taunt/anim rules);
    raises when no class fits. recipe "class" forces the (eligible) class the planner chose."""
    cfg = ctx.cfg
    fam, slot = donor["fam"], donor["slot"]
    if recipe.get("cross_slot") and recipe["cross_slot"] != slot:
        slot = recipe["cross_slot"]
        el = cross_fits(ctx, donor, slot)
    else:
        el = eligible(ctx, donor)
    if not el:
        raise RuntimeError("no class can use %s:%s (%s) in its %s slot" % (donor["src"], donor["id"],
                                                                         donor["kv"].get("item_class"), slot))
    eld = dict(el)
    c = recipe.get("class")
    if c not in eld:
        avoid = set(recipe.get("avoid_classes", []))
        cands = [x for x in eld if x not in avoid] or list(eld)
        c = cands[rng.randrange(len(cands))]
    item_class = eld[c]
    classes = {c: "1"}
    keys = donor.get("_keys", {})
    if recipe.get("multi") or rng.random() < cfg.get("multi", 0.10):
        # a second class only with the same item class AND the same schema keys (a Spy revolver and
        # a Six-Shooter-style revolver can't share one item)
        extra = [x for x, ic in el if x != c and ic == item_class and keys.get((x, slot)) == keys.get((c, slot))]
        for c2 in rng.sample(extra, min(len(extra), recipe.get("multi_n", 1))):
            classes[c2] = "1"
    home = [x for x in donor["classes"] if x in CLASSES]
    # "wrong class" flavour text only for a stock class weapon given to another class (tf2cc's Merc
    # items have no stock class of their own)
    wrong = c if home and c not in home and donor["src"] not in labels.TF2CC_SRCS else None
    arms_ok = {x: True for x in CLASSES}
    recipe["_item_keys"] = dict(keys.get((c, slot), {}))
    slot_ok = {x: slotrule.ok(x, item_class, slot) or "bucket" in recipe["_item_keys"] for x in classes}
    return fam, slot, arms_ok, classes, wrong, item_class, slot_ok


def make_weapon(ctx, defindex, rng, out_dir, recipe=None, used_names=None):
    recipe = recipe or {}
    used_names = used_names if used_names is not None else set()
    cfg = ctx.cfg
    pool = ctx.donors
    if recipe.get("families"):
        pool = [d for d in pool if d["fam"] in recipe["families"]] or pool
    if recipe.get("slot"):
        pool = [d for d in pool if d["slot"] == recipe["slot"]] or pool
    if recipe.get("need_world"):
        pool = [d for d in pool if d["mw"]] or pool
    donor = recipe.get("donor") or pick_donor(rng, pool, recipe)
    fam, slot, arms_ok, classes, wrong, item_class, slot_ok = choose_classes(ctx, rng, donor, recipe)
    _ik = recipe.get("_item_keys") or {}
    taunt_ok = {c: taunts.ok(ctx.fs, c, item_class) for c in classes}
    # classes without a stock taunt rule get one at apply time (tauntrules.py): which stock taunt
    taunt_rule = {c: taunt_plan(ctx, c, item_class, _ik.get("anim_slot")) for c in classes if not taunt_ok[c]}
    taunt_rule = {c: r for c, r in taunt_rule.items() if isinstance(r, str)}
    recipe = dict(recipe, _base_attrs=base_attributes(ctx, donor))
    attrs = roll_attributes(ctx, rng, fam, slot, recipe, item_class, list(classes))
    ninfo = dict(item_class=donor["kv"].get("item_class"), fam=fam, slot=slot, classes=list(classes), attrs=attrs, wrong=wrong)
    name = names.make_name(rng, used_names, ninfo)
    traits = [t for t, cond in (("self_ignite", any(a["cls"] == "customslop_ignite_self" for a in attrs)),
                                ("odd_projectile", any(a["cls"] == "custom_projectile_model" for a in attrs)),
                                ("wrong_class", bool(wrong))) if cond]
    projn = next((a["value"].split("/")[-1][:-4].replace("_", " ") for a in attrs if a["cls"] == "custom_projectile_model"), "")
    desc = names.make_description(rng, traits, dict(proj=projn or "something", cls=wrong or "anyone"),
                                  used_names, ninfo, name)
    # cosmetic effects on top of the stats (tools/effects.py): never counted as stats, no balance
    fx = FX.roll(cfg, rng, item_class or donor["kv"].get("item_class"), recipe.get("_history"),
                 [a["name"] for a in attrs] + [a["cls"] for a in attrs])
    attrs = attrs + fx["attrs"]
    files = os.path.join(out_dir, "files")
    if os.path.exists(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(files)
    tag = "cs%d" % defindex
    mdir = "models/customslop/" + tag
    matdir = "models/customslop/" + tag
    saved_fs, ctx.fs = ctx.fs, donor["fs"]                 # donor-specific search path (beta/oldmerc files first)
    # ---- colour scheme (region-based, hue-repeat avoidance) and sounds
    # variety: away from recent hues, and well away from earlier recolours of this same donor model
    assign, hues = palette.scheme(rng, list(ctx.avoid_hues), ctx.donor_hues.get("%s:%s" % (donor["src"], donor["id"]), []))
    ctx.avoid_hues.extend(hues)
    roles = (["melee_miss", "melee_hit", "melee_hit_world", "deploy"] if fam == "melee" else
             ["deploy", "empty"] if fam == "flame" else ["single_shot", "burst", "reload", "empty", "deploy"])
    snd = {}
    for role in roles:
        pk = ctx.sounds.pick(rng, role)
        if pk:
            snd[role] = pk
    arms_class = next(iter(classes))
    arms_rel = "models/weapons/c_models/c_%s_arms.mdl" % {"Demoman": "demo"}.get(arms_class, arms_class.lower())
    gate, outs = None, {}
    work = tempfile.mkdtemp(prefix="cs_", dir=os.path.join(ROOT, "tmp") if os.path.isdir(os.path.join(ROOT, "tmp")) else None)
    try:
        src_v = extract_model(ctx, donor["mp"], work)
        src_w = extract_model(ctx, donor["mw"], work) if donor["mw"] else None
        orig_img = render_with_fs(ctx, S.load(src_w or src_v), None)
        coarse = MU.is_coarse(S.load(src_w or src_v))
        for attempt in range(3):
            mp = mesh_params(rng, recipe, attempt, coarse=coarse)
            shutil.rmtree(os.path.join(files, "models"), ignore_errors=True)
            shutil.rmtree(os.path.join(files, "materials"), ignore_errors=True)
            outs, reps = {}, {}
            for kind, src in (("v", src_v), ("w", src_w)):
                if src:
                    rel = "%s/%s_%s.mdl" % (mdir, kind, tag)
                    reps[kind] = MU.mutate(src, files, rel, matdir, mp)
                    outs[kind] = os.path.join(files, rel.replace("/", os.sep))
            done = {}
            for kind in ("w", "v"):
                if kind in outs:
                    recolour_regions(ctx, {"v": src_v, "w": src_w}[kind], S.load(outs[kind]), files, matdir, assign, done)
            new_img = render_with_fs(ctx, S.load(outs.get("w") or outs["v"]), files)
            g = dict(attempt=attempt, mesh=mp, coarse=coarse)
            g["structural"] = all(structural_ok(src, outs[k]) for k, src in (("v", src_v), ("w", src_w)) if k in outs)
            g["engine"] = {k: VM.engine_checks(outs[k], files, ctx.fs, src) for k, src in (("v", src_v), ("w", src_w)) if k in outs}
            g["hands"] = {k: VM.hand_checks(src, outs[k]) for k, src in (("v", src_v), ("w", src_w)) if k in outs}
            g["render_gate"], g["detail"] = quality_gate(orig_img, new_img)
            # every texture the shipped models name must have a CustomSlop VMT (else the recolour
            # silently missed it and the weapon would look stock)
            # (textures whose stock material does not exist anywhere - e.g. TF2's unused "black" slot -
            # render identically for everyone and are not counted)
            missing = []
            for k_ in outs:
                mk = S.load(outs[k_])
                for t_ in mk.textures:
                    if os.path.exists(os.path.join(files, "materials", matdir, t_.lower() + ".vmt")):
                        continue
                    if resolve_vmt(ctx, _Cds(mk.cdmaterials[1:]), t_)[1] is not None:
                        missing.append(t_.lower())
            missing = sorted(set(missing))
            g["recolour_complete"] = not missing
            if missing:
                g["recolour_missing"] = missing
            eng_ok = all(ok for k in g["engine"] for ok, _ in g["engine"][k].values())
            hand_ok = all(ok for k in g["hands"] for ok, _ in g["hands"][k].values())
            vm_img, bm = None, None
            if "v" in outs and int(donor["kv"].get("attach_to_hands") or 2) == 2:
                vm_img, bm = VMR.render_viewmodel(ctx, outs["v"], arms_rel, files, size=(640, 360),
                                                  v2=ctx.cfg.get("renderer") == "v2")
                g["arms_bonemerge"] = bm
            bm_ok = bm is None or bm["ok"]
            g["engine_ok"], g["hands_ok"], g["arms_ok"] = eng_ok, hand_ok, bm_ok
            gate = g
            # arms bonemerge is recorded, not gated (user 2026-11-28: TF2C's c_model arms are L4D2-style
            # and hold any weapon; missing helper bones only touch twist/wrist helpers)
            if g["structural"] and eng_ok and hand_ok and g["render_gate"] and g["recolour_complete"]:
                break
        else:
            info_ = {k: gate.get(k) for k in ("structural", "engine_ok", "hands_ok", "arms_ok", "render_gate",
                                               "recolour_complete", "recolour_missing", "detail")}
            info_["engine_fail"] = sorted({"%s.%s" % (k, n) for k in gate.get("engine", {})
                                           for n, (ok, _) in gate["engine"][k].items() if not ok})
            info_["donor"] = "%s:%s %s" % (donor["src"], donor["id"], donor["kv"].get("item_class"))
            raise RuntimeError("gates failed after 3 attempts: %s" % info_)
        if ctx.cfg.get("renderer") == "v2":
            # the gates compared v1 renders; the saved previews use the v2 (Source-like) renderer
            orig_img = render_with_fs(ctx, S.load(src_w or src_v), None, v2=True)
            new_img = render_with_fs(ctx, S.load(outs.get("w") or outs["v"]), files, v2=True)
        orig_img.save(os.path.join(out_dir, "render_orig.png"))
        new_img.save(os.path.join(out_dir, "render.png"))
        if vm_img is not None:
            vm_img.save(os.path.join(out_dir, "viewmodel.png"))
        # region debug image for this donor (flat colour per region)
        dbg = region_debug_render(ctx, src_w or src_v)
        if dbg is not None:
            dbg.save(os.path.join(out_dir, "regions_debug.png"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
        ctx.fs = saved_fs
    # icon in the donor's own stock-icon style (fitted camera + lighting, cached per donor)
    icon, gate["icon_style"] = styled_icon(ctx, donor, fam, outs, files, new_img)
    icon.save(os.path.join(out_dir, "icon.png"))
    ip = os.path.join(files, "materials", "backpack", "customslop", tag + "_large.vtf")
    os.makedirs(os.path.dirname(ip), exist_ok=True)
    if ctx.cfg.get("renderer") == "v2":
        # crisp edges in game: premultiplied area resize, edge colour bled into transparent texels
        # (no black fringe under bilinear filtering), premultiplied mips, uncompressed BGRA8888
        import srcshade as SS_
        rs = lambda im_, sz: SS_.bleed_edges(SS_.resize_premul(im_, sz))       # noqa: E731
        small = rs(np.asarray(icon.convert("RGBA")), (ICON_SIZE, ICON_SIZE))
        open(ip, "wb").write(vtf.encode(small, fmt=ICON_VTF_FMT, mips=True, resample=rs))
    else:
        small = icon.convert("RGBA").resize((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
        open(ip, "wb").write(vtf.encode(np.asarray(small), fmt=15, mips=True))
    open(ip[:-4] + ".vmt", "w").write('"UnlitGeneric"\n{\n\t"$baseTexture" "backpack/customslop/%s_large"\n'
                                      '\t"$translucent" 1\n\t"$vertexcolor" 1\n\t"$ignorez" 1\n}\n' % tag)
    ok_icon, why_icon = VM.vtf_check(open(ip, "rb").read())
    gate["icon_vtf"] = (ok_icon, why_icon)
    # ---- world model for donors without one (b4 Battle Knife / per-class shotguns): without it 5205
    # uses the view model in third person and for drops (no .phy -> the drop hangs frozen in the air;
    # the knife's weapon_bone frame is not the knife world-model frame). tools/worldmodel.py. Made
    # after the icon, so icons are unchanged.
    # (L4D-style view models only, attach_to_hands 2, with a weapon_bone mesh: fists etc. are skipped)
    if "v" in outs and "w" not in outs and int(donor["kv"].get("attach_to_hands") or 2) == 2             and WMOD.weapon_frame(S.load(outs["v"])) is not None:
        rel_w = "%s/w_%s.mdl" % (mdir, tag)
        ref = world_reference(ctx, item_class) or world_reference(ctx, donor["kv"].get("item_class"))
        gate["world_synth"] = WMOD.synthesize(outs["v"], files, rel_w, ref)
        outs["w"] = os.path.join(files, rel_w.replace("/", os.sep))
        gate["engine"]["w"] = VM.engine_checks(outs["w"], files, ctx.fs, None)
        gate["world_check"] = WMOD.check(outs["w"], ref)
        bad = [n for n, (ok, _) in list(gate["engine"]["w"].items()) + list(gate["world_check"].items()) if not ok]
        if bad:
            raise RuntimeError("synthesised world model failed: %s" % bad)
    # ---- size cap (everything a client downloads for this weapon, bz2 as FastDL serves it)
    import bz2
    import hashlib
    for shrink in range(3):
        manifest = []
        for dp, _, fs_ in os.walk(files):
            for f in fs_:
                p_ = os.path.join(dp, f)
                raw_ = open(p_, "rb").read()
                manifest.append(dict(path=os.path.relpath(p_, files).replace("\\", "/"), bytes=len(raw_),
                                     bz2=len(bz2.compress(raw_, 9)), sha1=hashlib.sha1(raw_).hexdigest()))
        bz_total = sum(x["bz2"] for x in manifest)
        if bz_total <= SIZE_CAP_BZ2 or shrink == 2:
            break
        # over the cap (guns with v + w models and several textures were the usual victims, which
        # skewed the catalogue to melee): halve this weapon's recoloured textures and measure again
        gate["texture_shrink"] = shrink + 1
        shrink_textures(os.path.join(files, "materials", matdir))
    gate["size"] = dict(raw=sum(x["bytes"] for x in manifest), bz2=bz_total, cap=SIZE_CAP_BZ2, ok=bz_total <= SIZE_CAP_BZ2)
    if not gate["size"]["ok"] or not ok_icon:
        raise RuntimeError("size cap / icon gate failed: %s %s" % (gate["size"], why_icon))
    # ---- sounds (customslop.<id>.<role> soundscripts; waves are stock content clients already have)
    sscript = "".join(sounds_mod.soundscript("customslop.%d.%s" % (defindex, r_), pk, r_) for r_, pk in snd.items())
    open(os.path.join(out_dir, "sounds.txt"), "w", encoding="utf-8").write(sscript)
    # ---- card
    lines = attrdesc.sort_lines(attrdesc.item_lines([(a["name"], a["value"]) for a in attrs if not a.get("effect")],
                                                    ctx.defs, ctx.L))
    lines.extend(fx["lines"])
    lines.append((desc, "neutral"))
    # item_type_name: a token TF2C itself localises for this item class (labels.py), else a literal
    ic_ = donor["kv"].get("item_class", "")
    # the DONOR's own weapon name (user: "Hammerfists", "Assault Rifle", "Lead Pipe"), else the class token
    itn = labels.donor_type_name(donor["src"], donor["kv"], ctx.tf2c_tokens) or         labels.type_token(ic_, slot, donor["src"], donor["kv"].get("item_type_name"), ctx.tf2c_tokens, ctx.stock_types)
    if itn and not itn.startswith("#"):
        typ = itn
    elif itn:
        typ = ctx.tf2c_tokens[itn[1:].lower()]
    else:
        typ = TYPE_NAMES.get(ic_, re.sub(r"^tf2?c?_weapon_", "", ic_).replace("_", " ").title())
        itn = typ
    level = rng.randint(1, 100)
    type_line = ctx.L.get("#ItemTypeDesc").replace("%s1", str(level)).replace("%s2", typ)
    cimg = card.render_card(name, type_line, lines, icon, fonts=ctx.fonts, crisp=ctx.cfg.get("renderer") == "v2")
    cimg.save(os.path.join(out_dir, "card.png"))
    # ---- schema fragment
    it = emit(defindex, name, desc, donor, slot, classes, attrs, mdir, tag, outs, snd, itn=itn, item_class=item_class,
              item_keys=recipe.get("_item_keys"), fx_visuals=fx["visuals"])
    frag = '"%d"\n{\n%s}\n' % (defindex, kv.dump(it, 1))
    own = {n.lower(): dict(integer=False, string=bool(d.get("string"))) for n, d in ctx.attr_registry.items()}
    own["customslop ignite self on attack"] = dict(integer=False)
    serrs = VM.schema_check(frag, ctx.schema_defs, own, ctx.item_classes)
    gate["schema"] = serrs or "ok"
    if serrs:
        raise RuntimeError("schema gate failed (5205 would reject the whole schema): %s" % serrs[:3])
    lerrs = labels.label_check(frag, ctx.tf2c_tokens)
    gate["labels"] = lerrs or "ok"
    if lerrs:
        raise RuntimeError("label gate failed: %s" % lerrs[:3])
    open(os.path.join(out_dir, "item.txt"), "w", encoding="utf-8").write(frag)
    summary = dict(defindex=defindex, name=name, description=desc, classes=classes, wrong_class=wrong, slot=slot,
                   item_class=item_class, taunt=taunt_ok, taunt_rule=taunt_rule, slot_native=slot_ok,
                   family=fam, level=level, type_line=type_line,
                   base=dict(src=donor["src"], id=donor["id"], item_class=donor["kv"].get("item_class"),
                             model_player=donor["mp"], model_world=donor["mw"], credit=donor["credit"]),
                   attributes=[dict(a, line=a.get("fx_text") if a.get("effect") else
                                    (attrdesc.line(ctx.defs.get(a["name"].lower(), {}), a["value"], ctx.L) or [None])[0])
                               for a in attrs],
                   effects=fx["effects"],
                   card_lines=lines, colours=dict(assign=assign, hues=[round(h) for h in hues]),
                   sounds=snd, gate=gate, assets=manifest,
                   recipe={k: v for k, v in recipe.items() if k not in ("donor", "_history", "_base_attrs")},
                   asset_bytes=sum(m_["bytes"] for m_ in manifest), asset_bz2=bz_total)
    json.dump(summary, open(os.path.join(out_dir, "summary.json"), "w"), indent=1, default=str)
    return summary


def world_reference(ctx, item_class):
    """Stock TF2C world model of an item class (tools/worldmodel.py), cached on the context."""
    cache = ctx.__dict__.setdefault("_world_refs", {})
    if item_class not in cache:
        sch = load_schema(BASE_SCHEMA)
        pf = {k_.lower(): b_ for k_, b_ in sch.get("prefabs").blocks()} if sch.get("prefabs") else {}
        cache[item_class] = WMOD.reference_for(ctx.fs, sch.get("items").blocks(), pf, item_class, labels._eff)
    return cache[item_class]


def styled_icon(ctx, donor, fam, outs, files, fallback_img):
    """Render the mutated world model (else view model) with the camera + lighting fitted to the
    donor's stock icon (iconfit.py; fitted on first use and cached). Donors without a stock icon:
    default camera with the family's mean fitted lighting; nothing fitted at all: the plain render."""
    import random as _r
    import fit_icons
    key = "%s:%s" % (donor["src"], donor["id"])
    v2 = ctx.cfg.get("renderer") == "v2"
    fver = int(ctx.cfg.get("icon_fit_version", 2)) if v2 else 1      # camera fit cache version (v3: audited)
    cp = IF.cache_path(key, fver)
    f = json.load(open(cp)) if os.path.exists(cp) else None
    saved, ctx.fs = ctx.fs, donor["fs"]
    try:
        if f is None:
            if v2:
                try:
                    _, f, _ = fit_icons.fit_donor_v2(ctx, donor, _r.Random(7), version=fver)
                except Exception:              # a failed camera fit must never fail the weapon
                    f = None
            elif fit_icons.stock_icon(ctx, donor) is not None:
                _, f, _ = fit_icons.fit_donor(ctx, donor, _r.Random(7))
        use_v = v2 and (f or {}).get("model_kind") == "v" and outs.get("v")
        m = S.load(outs["v"] if use_v else (outs.get("w") or outs["v"]))
        if v2 and (use_v or not outs.get("w")):
            m = IF.posed(m)                     # a v_ model is only assembled in its idle pose
        tex = VMR.textures_for(ctx, m, files)
        mats = VMR.materials_for(ctx, m, files) if v2 else None
    finally:
        ctx.fs = saved
    if f and v2 and f["scores"].get("iou_canvas", 1) < (0.6 if fver < 3 else 0.4):
        # the icon could not be matched (e.g. a nearest same-weapon icon of a different model):
        # a clean side-on default camera beats a forced, odd pose
        return IF.render_icon(m, tex, IF.default_style(m), mats=mats), dict(
            style="default side-on camera (best icon fit IoU %.2f < 0.6: %s)" % (f["scores"]["iou_canvas"], f.get("icon_src")),
            renderer="v2")
    if f:
        return IF.render_icon(m, tex, f, mats=mats, legacy=not v2), dict(
            style="fitted to the donor's own icon (%s)" % (f.get("icon_src") or "stock"), renderer="v2" if v2 else "v1",
            scores=f["scores"])
    fs_ = IF.family_style(fam)
    st_ = IF.default_style(m, fs_["light"] if fs_ else None)
    return IF.render_icon(m, tex, st_, mats=mats, legacy=not v2), dict(style="default camera + %s" % (
        "mean fitted lighting of the %s family" % fam if fs_ else "default lighting"), renderer="v2" if v2 else "v1")


def recolour_regions(ctx, src_path, model, files, matdir, assign, done):
    """Recolour every base texture the model uses, region by region (regions.py), into matdir."""
    src_model = S.load(src_path)
    sizes, metas = {}, {}
    for k, tex in enumerate(model.textures):
        rel, t = resolve_vmt(ctx, model, tex)
        if not t:
            continue
        bt = VMR.basetexture(t)               # quoted or not, with or without .vtf
        if not bt:
            # no base texture (a flat-colour VMT such as TF2C's "black": $color2 [0 0 0]): paint it
            # through $color2 so it is part of the scheme (it used to fail recolour_complete)
            write_flat_vmt(t, os.path.join(files, "materials", matdir, tex.lower() + ".vmt"),
                           palette.textureless_colour(assign))
            continue
        raw = ctx.fs.read("materials/" + bt + ".vtf")
        if raw is None:
            continue
        w, h, img, info = vtf.decode(raw)
        if max(w, h) > TEX_MAX:
            kk = TEX_MAX / max(w, h)
            img = np.asarray(Image.fromarray(img, "RGBA").resize((max(4, int(w * kk)), max(4, int(h * kk))), Image.LANCZOS))
        sizes[k] = (img.shape[1], img.shape[0])
        metas[k] = (tex, t, bt, img, info)
    v4 = assign.get("_v") == 4
    if v4:
        painted = paint_islands(src_path, src_model, sizes, metas, assign, done)
    else:
        maps, _ = REG.region_map(src_path, src_model, sizes)
    for k, (tex, t, bt, img, info) in metas.items():
        if bt not in done:
            rgb = img[..., :3].astype(np.float32) / 255
            out = rgb.copy()
            if v4:
                out = painted[k]
            elif k in maps:
                masks, station = maps[k]
                covered = np.clip(masks.sum(0), 0, 1)
                acc = np.zeros_like(rgb)
                for r_, nm in enumerate(REG.NAMES[:masks.shape[0]]):
                    if masks[r_].max() <= 0:
                        continue
                    op_ = assign.get(nm) or assign["body"]          # v2 schemes have no "rear"
                    acc += palette.apply_op(rgb, op_, station, masks[r_]) * masks[r_][..., None]
                out = acc + palette.apply_op(rgb, assign["body"], station, 1 - covered) * (1 - covered)[..., None]
            else:
                out = palette.apply_op(rgb, assign["body"])
            res = np.dstack([(np.clip(out, 0, 1) * 255 + .5).astype(np.uint8), img[..., 3]])
            name = "%s_%d" % (os.path.basename(bt), len(done))
            dst = os.path.join(files, "materials", matdir, name + ".vtf")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            fmt = 13 if res[..., 3].min() >= 250 else 15
            open(dst, "wb").write(vtf.encode(res, fmt=fmt, mips=True, flags=info["flags"] & ~0x4000))
            done[bt] = matdir + "/" + name
        t2 = set_basetexture(t, done[bt])
        vp = os.path.join(files, "materials", matdir, tex.lower() + ".vmt")
        os.makedirs(os.path.dirname(vp), exist_ok=True)
        open(vp, "w", encoding="latin-1", newline="").write(t2)


def paint_islands(src_path, src_model, sizes, metas, sch, done):
    """Palette v4: every UV island painted solid as one unit (palette.py). Materials are found
    jointly over the textures this model uses -> {texture index: painted rgb float}."""
    maps0, info = REG.island_map(src_path, src_model, sizes)
    # materials that share one base texture (e.g. the Sten's gun + wood VMTs) are painted together
    maps, first = {}, {}
    for k, (tex, t, bt, img, inf) in metas.items():
        if k in maps0:
            f_ = first.setdefault(bt, k)
            if f_ in maps and maps[f_].shape == maps0[k].shape:
                maps[f_] = np.where(maps[f_] > 0, maps[f_], maps0[k])
            else:
                maps[k] = maps0[k]
    for k, (tex, t, bt, img, inf) in metas.items():
        if k not in maps and bt in first and first[bt] in maps:
            maps[k] = maps[first[bt]]
    stats, rgbs = [], {}
    for k, (tex, t, bt, img, inf) in metas.items():
        rgb = img[..., :3].astype(np.float32) / 255
        rgbs[k] = rgb
        if k not in maps or bt in done or first.get(bt) != k:
            continue
        ids = maps[k]
        flat, fr = ids.ravel(), rgb.reshape(-1, 3)
        cnt = np.bincount(flat)
        sums = np.stack([np.bincount(flat, weights=fr[:, c_], minlength=len(cnt)) for c_ in range(3)], -1)
        for i in np.nonzero(cnt)[0]:
            if i == 0:
                continue
            stats.append(((k, int(i)), sums[i] / cnt[i], float(cnt[i]) / ids.size))
    mat_of, mats = palette.materials(stats)
    mpaint = palette.material_paints(sch, mats)
    sch["_materials"] = [dict(mean=[round(float(x) * 255) for x in m_["mean"]], area=round(m_["area"], 4),
                               natural=m_["natural"], paint=mpaint.get(j)) for j, m_ in enumerate(mats)]
    out = {}
    for k, rgb in rgbs.items():
        if k not in maps:
            out[k] = rgb
            continue
        ids = maps[k]
        groups = {}
        for (kk, i), mj in mat_of.items():
            if kk != k:
                continue
            isl = i - 1
            col = palette.island_paint(sch, mpaint.get(mj), float(info["station"][isl]), int(info["label"][isl]),
                                       float(info["share"][isl]))
            if col is not None:
                groups.setdefault((mj, tuple(col)), []).append(i)
        res = rgb.copy()
        for (mj, col), isl_ids in groups.items():
            res = palette.paint(res, np.isin(ids, isl_ids), col, sch)
        out[k] = res
    return out


def shrink_textures(d):
    """Halve every VTF in d (the weapon's own recoloured textures; never the icon), min 32 px."""
    for f in os.listdir(d) if os.path.isdir(d) else ():
        if not f.lower().endswith(".vtf"):
            continue
        p_ = os.path.join(d, f)
        w, h, img, info = vtf.decode(open(p_, "rb").read())
        if min(w, h) <= 32:
            continue
        img = np.asarray(Image.fromarray(img, "RGBA").resize((w // 2, h // 2), Image.LANCZOS))
        fmt = 13 if img[..., 3].min() >= 250 else 15
        open(p_, "wb").write(vtf.encode(img, fmt=fmt, mips=True, flags=info["flags"]))


def write_flat_vmt(vmt_text, dst, colour):
    """Copy a base-texture-less VMT with its $color2 (or $color) set to colour ("[r g b]")."""
    t2, n = re.subn(r'^(\s*"?\$color2?"?\s+)"[^"]*"', lambda m_: m_.group(1) + '"%s"' % colour, vmt_text,
                    count=1, flags=re.I | re.M)
    if not n:
        t2 = vmt_text.replace("{", '{\n\t"$color2" "%s"' % colour, 1)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    open(dst, "w", encoding="latin-1", newline="").write(t2)


def region_debug_render(ctx, src_path):
    """Render the donor with each colour region as a flat colour (validates the region map)."""
    m = S.load(src_path)
    sizes = {}
    for k, tex in enumerate(m.textures):
        sizes[k] = (TEX_MAX, TEX_MAX)
    try:
        maps, _ = REG.region_map(src_path, m, sizes)
    except Exception:
        return None
    texs = {k: REG.debug_texture(v[0]) for k, v in maps.items()}
    return RD.render(m, [], size=384, ss=1, textures=texs)


def struct_wh(raw):
    import struct
    return struct.unpack_from("<HH", raw, 16)


def structural_ok(orig, new):
    import build_proto
    r = build_proto.validate(orig, new)
    return all(r[k] for k in ("checksums_agree", "checksum_unchanged", "length_field_matches_file", "vertex_count_same",
                              "tris_identical", "max_tri_index_ok", "finite", "hull_contains_verts", "bones_identical",
                              "vtx_bytes_identical"))


def render_with_fs(ctx, model, files_root, v2=False):
    """Render resolving textures through files_root first (new materials), then the game VFS."""
    tex = {}
    for k, tname in enumerate(model.textures):
        img = None
        for cd in model.cdmaterials:
            relv = "materials/" + re.sub("/+", "/", (cd + tname).replace(chr(92), "/")).lstrip("/").lower() + ".vmt"
            t = None
            if files_root and os.path.exists(os.path.join(files_root, relv)):
                t = open(os.path.join(files_root, relv), encoding="latin-1").read()
            elif ctx.fs.read(relv) is not None:
                _, t = resolve_vmt(ctx, _One(cd), tname)
            if t:
                bt = VMR.basetexture(t)
                if bt:
                    bt = "materials/" + bt + ".vtf"
                    raw = open(os.path.join(files_root, bt), "rb").read() if files_root and os.path.exists(os.path.join(files_root, bt)) \
                        else ctx.fs.read(bt)
                    if raw:
                        img = vtf.decode(raw)[2]
                break
        tex[k] = img
    if v2:
        return RD.render(model, [], size=512, ss=4, textures=tex, mats=VMR.materials_for(ctx, model, files_root), v2=True)
    return RD.render(model, [], size=512, ss=2, textures=tex)


class _Cds:
    def __init__(self, cds):
        self.cdmaterials = list(cds)


class _One:
    def __init__(self, cd):
        self.cdmaterials = [cd]


def emit(defindex, name, desc, donor, slot, classes, attrs, mdir, tag, outs, snd=None, itn=None, item_class=None,
         item_keys=None, fx_visuals=None):
    # never carry Merc / tf2cc-only keys onto a non-Merc item (labels.sanitize)
    d = labels.sanitize(donor["kv"], donor["src"], list(classes))
    it = kv.KV()
    for k_, v_ in (("name", "customslop_%d" % defindex), ("item_name", name),
                   ("item_type_name", itn), ("item_description", desc),
                   ("item_quality", "unique"), ("propername", "0"), ("item_class", item_class or d.get("item_class")),
                   ("item_slot", slot)):
        it.add(k_, v_)
    ubc = kv.KV()
    for c, s in classes.items():
        ubc.add(c, s)
    it.add("used_by_classes", ubc)
    # anim_slot / bucket come from fits() for the class it is given to (item_keys), never blindly
    # from the donor: a Six-Shooter's "bucket 1" on a Spy would collide with his sapper
    ik = item_keys if item_keys is not None else {k: d.get(k) for k in ("anim_slot",) if d.get(k) is not None}
    for key in ("anim_slot", "bucket"):
        if ik.get(key) is not None:
            it.add(key, ik[key])
    for key in ("attach_to_hands", "flip_viewmodel", "item_logname", "item_iconname",
                "mouse_pressed_sound", "drop_sound", "extra_wearable"):
        if d.get(key) is not None:
            it.add(key, d.get(key))
        elif key == "attach_to_hands" and "v" in outs:
            # donors without the key (TF2 Classic beta 4 schema) are L4D-style weapon-only models,
            # as the arms gate assumes (default 2); without it TF2C keeps the base item's stock,
            # handless viewmodel (2026-11-30: 26118/26125/26155)
            it.add(key, "2")
    it.add("model_player", "%s/v_%s.mdl" % (mdir, tag) if "v" in outs else d.get("model_player"))
    if "w" in outs:
        it.add("model_world", "%s/w_%s.mdl" % (mdir, tag))
    it.add("image_inventory", "backpack/customslop/%s" % tag)
    for key in ("static_attrs", "visuals_red", "visuals_blu", "visuals_grn", "visuals_ylw"):
        if isinstance(d.get(key), kv.KV):
            it.add(key, d.get(key))
    # visuals: the donor's (animation replacements etc.) with CustomSlop's random sound scripts on top
    vis = kv.KV()
    if isinstance(d.get("visuals"), kv.KV):
        vis.pairs = [(k_, v_) for k_, v_ in d.get("visuals").pairs
                     if not (snd and k_.lower().startswith("sound_") and k_.lower()[6:] in snd)]
    for role in (snd or {}):
        vis.add("sound_" + role, "customslop.%d.%s" % (defindex, role))
    # cosmetic particle overrides (tools/effects.py): replace the donor's own value for the same key
    if fx_visuals:
        vis.pairs = [(k_, v_) for k_, v_ in vis.pairs if k_.lower() not in fx_visuals]
        for k_, v_ in fx_visuals.items():
            vis.add(k_, v_)
    if vis.pairs:
        it.add("visuals", vis)
    a = kv.KV()
    for x in attrs:
        b = kv.KV()
        b.add("attribute_class", x["cls"])
        b.add("value", str(x["value"]))
        a.add(x["name"], b)
    it.add("attributes", a)
    tags = kv.KV()
    tags.add("customslop", "1")
    it.add("tags", tags)
    return it
