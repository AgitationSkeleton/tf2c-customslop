"""Variety rules (user 2026-11-28, after the variety audit analysis/variety_audit/REPORT.md):

  "recent models, classes and stats do need a long cooldown" - "every weapon that has a model on the
  server that isn't from customslop is eligible to be a customslop base and ... goes in a slot
  matching its origin and fires in a similar way ... before they are tweaked" - "in thirdperson they
  dont tpose and use one of their available weapon anims" - low values as well as high ones.

What lives here (pipeline / slopqueue call it):
  behaviour twins  item classes that fire identically (a shotgun is any per-class shotgun entity);
                   the old slot fallback "any item class of the same family" (shotgun -> hunting
                   revolver) is gone
  anim roles       the third-person activity set a weapon uses (schema anim_slot, else its weapon
                   script's WeaponType) must exist in the class's player model, else it T-poses
  stat groups      every whitelisted stat belongs to one mechanic group; a weapon draws a group
                   first, then a stat in it, at most one stat per group
  gimmick keys     near-duplicate stats share one key ("crits while airborne" x3 -> airborne_crit)
  History          when each model / item class / class / gimmick key was last used (catalogue)
  cooldown pick    prefer candidates unused for >= N days, else the longest-unused ones
  value roll       log-uniform over wide ranges, so small values are as likely per doubling as big
"""
import datetime as dt
import json
import math
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# ---------------------------------------------------------------- cooldowns (days)
# Chosen with tools/varietysim.py (analysis/variety_audit/COOLDOWN_SIM.md). A cooldown is a
# preference, never a dead end: when every candidate is cooling down, the longest-unused one wins.
COOLDOWN = dict(model=28, item_class=7, gimmick=14, core=1, class_window=7)

# ---------------------------------------------------------------- behaviour twins
GENERIC_MELEE = {"tf_weapon_bat", "tf_weapon_bottle", "tf_weapon_fireaxe", "tf_weapon_club", "tf_weapon_shovel",
                 "tf_weapon_bonesaw", "saxxy", "tf_weapon_fists", "tf2c_weapon_umbrella"}
TWINS = [
    {"tf_weapon_shotgun", "tf_weapon_shotgun_primary", "tf_weapon_shotgun_soldier", "tf_weapon_shotgun_hwg",
     "tf_weapon_shotgun_pyro"},
    {"tf_weapon_pistol", "tf_weapon_pistol_scout"},
    GENERIC_MELEE,
]


def type_key(item_class):
    """One cooldown key per behaviour (all per-class shotguns are one weapon type)."""
    return min(twins(item_class))


def twins(item_class):
    """Item classes that behave like `item_class`, its own first (then a stable order)."""
    ic = (item_class or "").lower()
    for g in TWINS:
        if ic in g:
            return [ic] + sorted(g - {ic})
    return [ic]


# (family, origin slot) -> slot-native carrier for a gun no class accepts in its own slot (an SMG /
# Tommy gun made for the Merc's primary): the carrier fires like the donor via base attributes
CARRIERS = {("hitscan", "primary"): "tf_weapon_shotgun"}


# ---------------------------------------------------------------- third-person animation roles
ROLE_NAMES = {"primary": "PRIMARY", "secondary": "SECONDARY", "melee": "MELEE", "grenade": "GRENADE",
              "building": "BUILDING", "pda": "PDA", "item1": "ITEM1", "item2": "ITEM2", "head": "HEAD", "misc": "MISC",
              "melee_allclass": "MELEE_ALLCLASS", "secondary2": "SECONDARY2", "primary2": "PRIMARY2",
              "item3": "ITEM3", "item4": "ITEM4"}
PLAYER_MODEL = {"Scout": "scout", "Soldier": "soldier", "Pyro": "pyro", "Demoman": "demo", "Heavy": "heavy",
                "Engineer": "engineer", "Medic": "medic", "Sniper": "sniper", "Spy": "spy", "Civilian": "civilian"}
_ROLES = {}
_WTYPE = {}


def class_roles(fs, cls):
    """Activity sets the class's player model (and the animation models it includes) has: a set is
    usable when it has both ACT_MP_STAND_<ROLE> and ACT_MP_RUN_<ROLE>."""
    if cls in _ROLES:
        return _ROLES[cls]
    acts, seen = set(), set()

    def walk(p):
        if p in seen:
            return
        seen.add(p)
        d = fs.read(p)
        if d is None:
            return
        acts.update(x.decode() for x in re.findall(rb"ACT_MP_[A-Z0-9_]+", d))
        for inc in set(re.findall(rb"models/[A-Za-z0-9_/.]+?\.mdl", d)):
            walk(inc.decode().lower())
    walk("models/player/%s.mdl" % PLAYER_MODEL.get(cls, cls.lower()))
    _ROLES[cls] = {r for r in ROLE_NAMES.values() if "ACT_MP_STAND_" + r in acts and "ACT_MP_RUN_" + r in acts}
    return _ROLES[cls]


def weapon_role(fs, entity, anim_slot=None):
    """GetActivityWeaponRole: the schema's anim_slot when set, else the weapon script's WeaponType."""
    if anim_slot:
        r = ROLE_NAMES.get(str(anim_slot).lower())
        if r:
            return r
    if entity not in _WTYPE:
        d = fs.read("scripts/%s.txt" % entity)
        m = re.search(rb'"?WeaponType"?\s+"([A-Za-z0-9_]+)"', d or b"")
        _WTYPE[entity] = ROLE_NAMES.get(m.group(1).decode().lower(), "PRIMARY") if m else "PRIMARY"
    return _WTYPE[entity]


def anim_ok(fs, cls, item_class, anim_slot=None):
    import taunts
    ent = taunts.entity(item_class, cls) or item_class
    return weapon_role(fs, ent, anim_slot) in class_roles(fs, cls)


# ---------------------------------------------------------------- stat groups and gimmick keys
GROUPS = [   # (group, regex on attribute class + definition name); first match wins
    ("crit", r"crit"),
    # on/off damage effects are gimmicks (14-day cooldown), not core numbers
    ("damage_mod", r"explosive bullets|explosive_bullets|set_dmgtype_ignite|DamageType Ignite|pierce|falloff"),
    # situational gimmicks that would otherwise land in a core group by name
    ("conditional", r"reduced health|reduced_health|sweep|deflect_on_smack|fishwhacker"),
    ("damage", r"^mult_dmg\b|damage bonus|damage penalty|headshot|bodyshot|mult_dmg_vs|dmg bonus vs|dmg penalty vs"),
    ("rate", r"postfiredelay|fire rate|attack rate|reload|deploy_time|deploy time"),
    ("ammo", r"clipsize|clip size|ammo_per_shot|ammo per shot|maxammo|energy_weapon"),
    ("shot", r"bullets_per_shot|bullets per shot|spread|projectile_speed|projectile speed|penetration|"
             r"explosion_radius|blast radius|rocket_gravity|rocket gravity|fuse|no bounce|air burst|pipebomb|"
             r"stickybomb|sticky|melee_range|sweep|cyclops"),
    ("special", r"sniper|scoped|charge|spinup|spin sounds|flame|airblast|construction|repair|metal|ubercharge|cloak"),
    ("sustain", r"heal|health|overheal|dispenser|packs|patient|regen|afterburn"),
    ("defence", r"dmgtaken|dmg taken|flinch|blast_dmg_to_self|blast dmg to self|self blast|rocket_jump_dmg|"
                r"jump damage|mark for death"),
    ("mobility", r"movespeed|jump|gravity|knockback|air dash|push force|z_velocity"),
    ("on_hit", r"bleed|tranq|viewpunch|view punch|on hit|on kill|instant reload|add ammo|ignite self"),
]
CORE_GROUPS = {"damage", "rate", "ammo", "shot"}
# weapons that never deal damage: only stats about the wielder / their own mechanic apply
NO_DAMAGE = {"tf_weapon_medigun", "tf_weapon_lunchbox", "tf_weapon_lunchbox_drink", "tf_weapon_buff_item", "tf_weapon_jar",
             "tf_weapon_jar_milk", "tf_weapon_jar_gas", "tf2c_weapon_heallauncher"}
NO_DAMAGE_GROUPS = {"sustain", "defence", "mobility", "special", "misc"}
# on hit / kill / miss / attack / self-damage stats: never real stats on a NO_DAMAGE weapon (balance audit
# 2026-12-02: self blast damage, self push force, self mark for death (melee-only read) and on-attack
# self knockback (CTFWeaponBaseGun::FireProjectile - mediguns / lunchboxes never call it) rolled there)
ON_HIT_RX = re.compile(r"on hit|onhit|on_hit|on direct hit|on kill|on_kill|on miss|vs burning|vs_burning|"
                       r"self_knockback|self knockback|dmgself|dmg to self|dmg_to_self|self blast|self_blast|"
                       r"mark for death|mark_for_death|ammo per shot|ammo_per_shot", re.I)
# near-duplicate stats share a key, so one cooldown covers every variant of a gimmick
GIMMICK_KEYS = [
    ("airborne_crit", r"airborne"),
    ("objective_crit", r"objective"),
    ("crit_conversion", r"crits_become_minicrits|minicrits_become_crits"),
    ("crit_vs_condition", r"crit_vs|or_crit_vs|crit vs|crit_from_behind|crit from behind|while disguised"),
    ("stored_crits", r"stored_crits|stored crits"),
    ("crit_on_kill", r"critboost|heal_on_kill_crit|on kill on crit"),
    ("random_crits", r"mult_crit_chance|crit mod disabled"),
    ("tranq", r"tranq"),
    ("heal_on_hit", r"onhit_addhealth|heal on hit"),
    ("heal_on_kill", r"heal_on_kill|heal on kill"),
    ("healing_in", r"healing_received|healing received|health_frompacks|health from packs|dispenser_healing|"
                   r"overheal|medigun healing"),
    ("jump", r"jump_height|jump height|air dash|air_dash"),
    ("self_knockback", r"self_knockback|self knockback|push force"),
    ("view_punch", r"viewpunch|view punch"),
    ("bleed", r"bleed"),
    ("instant_reload", r"instant_reload|instant reload"),
    ("dmg_taken", r"dmgtaken|dmg taken"),
    ("flinch", r"flinch"),
    ("movespeed", r"movespeed"),
    ("reload", r"reload"),                 # mult_reload_time / faster_reload_rate: one reload stat per weapon
    ("clip", r"clipsize|clip size|clip_override"),
    ("spread", r"spread"),
    ("explosive_shells", r"explosive bullets|explosive_bullets"),
    ("ignite", r"ignite"),
]


def group_of(p):
    s = "%s %s" % (p.get("cls") or "", p.get("name") or "")
    for g, rx in GROUPS:
        if re.search(rx, s, re.I):
            return g
    return "misc"


def gimmick_key(p_or_cls, name=None):
    if isinstance(p_or_cls, dict):
        cls, name = p_or_cls.get("cls") or "", p_or_cls.get("name") or ""
    else:
        cls = p_or_cls or ""
    s = "%s %s" % (cls, name or "")
    for k, rx in GIMMICK_KEYS:
        if re.search(rx, s, re.I):
            return k
    return cls


# ---------------------------------------------------------------- history
def model_key(path):
    return os.path.basename((path or "").lower().replace("\\", "/"))


class History:
    """When things were last used (days ago), from the catalogue plus tonight's picks."""

    def __init__(self, today=None):
        self.today = dt.date.fromisoformat(today) if isinstance(today, str) else (today or dt.date.today())
        self.last = {}          # (kind, key) -> date
        self.uses = []          # (date, kind, key)

    def add(self, kind, key, when=None):
        when = when or self.today
        if isinstance(when, str):
            when = dt.date.fromisoformat(when)
        k = (kind, key)
        if k not in self.last or self.last[k] < when:
            self.last[k] = when
        self.uses.append((when, kind, key))

    def age(self, kind, key):
        """Days since last use (0 = tonight), or a large number if never used."""
        d = self.last.get((kind, key))
        return 10 ** 6 if d is None else (self.today - d).days

    def count(self, kind, key, window):
        return sum(1 for d, k, x in self.uses if k == kind and x == key and 0 <= (self.today - d).days < window)

    def add_weapon(self, model_path, item_class, classes, attrs, when=None):
        self.add("model", model_key(model_path), when)
        if item_class:
            self.add("item_class", type_key(item_class), when)
        for c in classes or ():
            self.add("class", c, when)
        for a in attrs or ():
            if a.get("effect"):                        # cosmetic effect (effects.py): its own cooldown kind
                self.add("effect", a["effect"], when)
                continue
            if not a.get("base"):                      # a donor's hidden base behaviour isn't a roll
                g = a.get("gimmick")
                if not (isinstance(g, str) and g.startswith("sig:")):     # signature stats: "sig:<cls>"
                    g = gimmick_key(a.get("cls"), a.get("base_def") or a.get("name"))
                self.add("gimmick", g, when)

    @classmethod
    def from_catalogue(cls, st, today=None):
        h = cls(today)
        for w in st.get("weapons", {}).values():
            if w.get("status") == "rejected" or not w.get("created"):
                continue
            day = w["created"]
            if dt.date.fromisoformat(day) > h.today:
                continue
            b = w.get("base") if isinstance(w.get("base"), dict) else {}
            summ = {}
            if w.get("dir"):
                try:
                    summ = json.load(open(os.path.join(ROOT, w["dir"], "summary.json")))
                except (OSError, ValueError):
                    summ = {}
            h.add_weapon(b.get("model_player"), summ.get("item_class") or b.get("item_class"),
                         list(w.get("classes") or {}), summ.get("attributes"), day)
            for fx in summ.get("effects") or ():       # visuals effects have no attribute row
                h.add("effect", fx.get("key"), day)
        return h


def cooldown_filter(items, age, days):
    """items whose age >= days; when none qualify, the ones with the greatest age (never empty)."""
    items = list(items)
    if not items:
        return items
    ok = [x for x in items if age(x) >= days]
    if ok:
        return ok
    best = max(age(x) for x in items)
    return [x for x in items if age(x) == best]


# ---------------------------------------------------------------- values
def log_uniform(rng, lo, hi):
    """Uniform in log space between two positive bounds (x1.2..x2 as likely as x5..x10 per doubling)."""
    lo, hi = min(lo, hi), max(lo, hi)
    if lo <= 0:
        return rng.uniform(lo, hi)
    return math.exp(rng.uniform(math.log(lo), math.log(hi)))


def wide(lo, hi):
    """Ranges spanning at least x4 are rolled log-uniform; narrower ones stay linear."""
    try:
        lo, hi = float(lo), float(hi)
    except (TypeError, ValueError):
        return False
    return lo > 0 and hi > 0 and max(lo, hi) / min(lo, hi) >= 4
