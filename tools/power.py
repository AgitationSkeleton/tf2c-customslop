"""Power score of a CustomSlop weapon vs its stock donor (user 2026-12-02: "too often ... wildly
high-damage buffs outlandishly past stock with no consequences").

score(rows, W) -> dict(total, offense, defense, mobility, utility, up, down, parts)
  every value is a natural LOG of an effectiveness multiplier: total 0 = as good as stock,
  log(2) = twice as good, log(0.5) = half as good. P = exp(total).
  rows = summary.json-style attribute rows (cls, value, joke, base, signature, ...); donor base
  attributes (base=True) are the donor's own behaviour and jokes (joke=True) are inert: both 0.
  W = weapon(item_class, classes, family, props) context.

The model is a deliberately simple, explainable estimate - not a simulation:
  offense   damage multipliers (conditional ones weighted by how often the condition holds),
            crit chances (crit x3, mini-crit x1.35), and the fire-rate / clip / reload / ammo-per-shot
            cycle (geometric mean of burst and sustained DPS), pellets, spread, projectile speed,
            blast radius, on-hit extras
  defense   damage taken while active, mark for death, self blast damage, healing / sustain
  mobility  move speed while active, jump, gravity, deploy / holster time
  utility   weapon-type (signature) stats: heal rate, uber, buildings, ...; unknown stats fall back
            to their definition's effect colour (positive / negative) at a small weight
A part <= DOWNSIDE (log 0.85) counts as a REAL downside; jokes never do.
"""
import math
import re

L = math.log
DOWNSIDE = L(0.85)          # a single stat costing >= 15% effectiveness is a real downside
SEVERE = L(0.6)             # ... >= 40%: a severe one (glass-cannon compensation)

RAPID = re.compile(r"minigun|smg|syringegun|nailgun|flamethrower|aagun|pistol")
EXPLOSIVE = re.compile(r"rocketlauncher|grenadelauncher|pipebomblauncher|cyclops|grenade_mirv")
PROJECTILE = re.compile(r"rocketlauncher|grenadelauncher|pipebomblauncher|cyclops|flaregun|compound_bow|syringegun|"
                        r"nailgun|coilgun|tranq|heallauncher|grenade_mirv|brick|building_rescue")
HITSCAN = re.compile(r"shotgun|scattergun|pistol|smg|revolver|minigun|sniperrifle|aagun")
PELLET = re.compile(r"shotgun|scattergun|minigun")
HEADSHOT = re.compile(r"sniperrifle|compound_bow|hunting_revolver")
NO_DAMAGE = {"tf_weapon_medigun", "tf_weapon_lunchbox", "tf_weapon_lunchbox_drink", "tf_weapon_buff_item",
             "tf_weapon_jar", "tf_weapon_jar_milk", "tf_weapon_jar_gas", "tf2c_weapon_heallauncher"}


def weapon(item_class, classes=(), family=None, props=None, kind=None):
    ic = (item_class or "").lower()
    props = props or {}
    melee = family == "melee" or kind in ("melee", "fists", "knife", "wrench", "anchor", "chains", "scythe", "umbrella",
                                          "taser")
    return dict(ic=ic, classes=set(classes or ()), family=family, melee=melee, clip=props.get("clip"),
                bullets=props.get("bullets") or 1, kind=kind, no_damage=ic in NO_DAMAGE,
                explosive=bool(EXPLOSIVE.search(ic)), projectile=bool(PROJECTILE.search(ic)),
                hitscan=bool(HITSCAN.search(ic)), pellets=bool(PELLET.search(ic)), rapid=bool(RAPID.search(ic)),
                headshot=bool(HEADSHOT.search(ic)), sniper="sniperrifle" in ic, flame="flamethrower" in ic,
                fire=bool(re.search(r"flamethrower|flaregun", ic)), rocket="rocketlauncher" in ic)


def _crit(p, mini=False):
    return L(1 + p * (0.35 if mini else 2.0))


def _cl(x, lo, hi):
    return max(lo, min(hi, x))


# signature / unknown-stat main-function weights (multiplier classes): weight * log(v), sign as the class means it
UTILITY_MULT = {
    "mult_medigun_healrate": 0.7, "mult_medigun_uberchargerate": 0.4, "mult_medigun_overheal_amount": 0.2,
    "mult_medigun_overheal_decay": -0.1, "mult_medigun_overheal_uberchargerate": 0.1,
    "lunchbox_healing_scale": 0.4, "mult_lunchbox_throwable_velocity": 0.05,
    "mod_buff_duration": 0.4, "mod_soldier_buff_range": 0.2,
    "mult_construction_value": 0.15, "mult_repair_value": 0.2, "mult_engy_building_health": 0.25,
    "mult_engy_sentry_damage": 0.4, "mult_sentry_firerate": -0.4, "mult_dispenser_radius": 0.1,
    "mult_maxammo_metal": 0.15, "upgrade_rate_mod": -0.15, "mult_taser_heal_scale": 0.2,
    "mult_sniper_charge_per_sec": 0.3, "sniper_full_charge_damage_bonus": 0.45,
    "mult_minigun_spinup_time": -0.3, "mult_minigun_spindown_time": -0.05, "spunup_damage_resistance": -0.3,
    "mult_airblast_refire_time": -0.1, "mult_airblast_cone_scale": 0.1, "mult_airblast_cost": -0.1,
    "mult_flame_size": 0.3, "mult_flame_ammopersec": -0.2, "mult_flame_life": 0.15, "mult_wpn_burndmg": 0.15,
    "melee_range_multiplier": 0.3, "melee_bounds_multiplier": 0.15, "mult_melee_smack_delay": -0.25,
    "mult_mirv_impact_damage": 0.2, "mirv_drag_mod": -0.05, "weapon_enemy_knockback_mod": 0.05,
    "umbrella_recharge_rate": -0.2, "effectbar_recharge_rate": -0.3, "mult_anchor_airborne_time": 0.0,
    "mult_max_afterburn_duration_self": -0.05, "stickybomb_charge_rate": -0.1, "mult_dmgself_push_force": 0.0,
    "mult_patient_overheal_penalty_active": 0.05,
}


def score(rows, W, effect_of=None):
    """effect_of(row) -> (effect colour, description_format) of the row's definition (fallback)."""
    parts = []
    fam = {"offense": 0.0, "defense": 0.0, "mobility": 0.0, "utility": 0.0}
    live = [r for r in rows if not r.get("base") and not r.get("joke") and r.get("cls")]
    have = {r["cls"]: r["value"] for r in live}
    base = {r["cls"]: r["value"] for r in rows if r.get("base") and r.get("cls")}
    fire = W["fire"] or "set_dmgtype_ignite" in have or "set_dmgtype_ignite" in base
    bleed = "bleeding_duration" in have or "bleeding_duration" in base
    nd = W["no_damage"]

    def add(r, f, x):
        x = float(x)
        fam[f] += x
        parts.append((r, f, x))

    d = c = rl = n = 1.0
    rate_rows = []
    for r in live:
        cls, v = r["cls"], r["value"]
        try:
            fv = float(v)
        except (TypeError, ValueError):
            fv = None
        # ---------------- fire-rate cycle (aggregated below)
        if cls == "mult_postfiredelay" and fv:
            d *= fv; rate_rows.append(r); continue
        if cls in ("mult_reload_time", "fast_reload") and fv:
            rl *= fv; rate_rows.append(r); continue
        if cls == "mult_clipsize" and fv:
            c *= fv; rate_rows.append(r); continue
        if cls == "mod_ammo_per_shot" and fv:
            n *= max(1.0, fv); rate_rows.append(r); continue
        x, f = _one(cls, fv, v, W, fire, bleed, have, r, effect_of)
        if nd and f == "offense":
            x = 0.0                                   # a no-damage weapon deals none: nothing to multiply
        if x:
            add(r, f, x)
    if rate_rows and not nd:
        clip = W["clip"] if (W["clip"] and W["clip"] > 0 and not W["melee"]) else None
        burst = -L(d)
        if clip:
            shots = c / n                              # clip shots relative to stock
            fshare = 0.6                               # firing share of a stock clip+reload cycle
            sustained = L(shots / (fshare * shots * d + (1 - fshare) * rl))
            x = 0.5 * burst + 0.5 * sustained
        else:
            x = burst - (0.15 * L(n) if n > 1 else 0.0)   # clipless: extra ammo per shot drains the reserve
        # a row whose own direction is a downside (slower fire, longer reload, smaller clip) is
        # reported as a downside even when the cycle total is positive
        for r in rate_rows:
            cls, fv = r["cls"], float(r["value"])
            own = {"mult_postfiredelay": -L(fv), "mult_reload_time": -L(fv) * (0.2 if clip else 0),
                   "fast_reload": -L(fv) * (0.2 if clip else 0),
                   "mult_clipsize": (0.5 * L(fv) if clip else 0), "mod_ammo_per_shot": -(0.5 if clip else 0.15) * L(fv)}[cls]
            add(r, "offense", own)
        resid = x - sum(own_x for _, _, own_x in parts[-len(rate_rows):])
        if abs(resid) > 1e-9:
            fam["offense"] += resid                    # cycle interaction (e.g. a big clip + slow reload)
    total = sum(fam.values())
    up = sum(x for _, _, x in parts if x > 0)
    down = sum(x for _, _, x in parts if x < 0)
    return dict(total=total, P=math.exp(total), up=up, down=down, parts=parts, **fam,
                worst=min([x for _, _, x in parts] or [0.0]),
                n_real_down=sum(1 for _, _, x in parts if x <= DOWNSIDE))


def _one(cls, fv, v, W, fire, bleed, have, r, effect_of):
    """(log contribution, family) for one non-cycle stat."""
    o, df, mo, ut = "offense", "defense", "mobility", "utility"
    melee = W["melee"]
    if fv is None:                                     # string value (signature addcond / boost)
        return _fallback(r, None, effect_of), ut
    # ---------------- damage
    if cls == "mult_dmg":
        return L(fv), o
    if cls == "mult_dmg_vs_burning":
        return L(1 + (0.5 if fire else 0.12) * (fv - 1)), o
    if cls == "mult_dmg_vs_buildings":
        return L(max(0.05, 1 + 0.12 * (fv - 1))), o
    if cls == "mult_dmg_vs_players":
        return L(max(0.05, 1 + 0.88 * (fv - 1))), o
    if cls == "headshot_damage_modify":
        return (L(1 + 0.4 * (fv - 1)) if W["headshot"] else 0.0), o
    if cls == "bodyshot_damage_modify":
        return (L(max(0.05, 1 + 0.6 * (fv - 1))) if W["sniper"] else 0.0), o
    if cls == "grenade_detonation_damage_penalty":
        return L(max(0.05, 1 + 0.5 * (fv - 1))), o
    if cls in ("sniper_full_charge_damage_bonus",):
        return L(1 + 0.4 * (fv - 1)), o
    # ---------------- crits
    if cls in ("crit_airborne_simple", "crit_while_airborne"):
        return _crit(0.12), o
    if cls == "mini_crit_airborne":
        return _crit(0.12, True), o
    if cls == "crit_on_objectives":
        return _crit(0.1), o
    if cls == "mini_crit_on_objectives":
        return _crit(0.1, True), o
    if cls == "crit_vs_bleeding_players":
        return _crit(0.8 if bleed else 0.05), o
    if cls == "crit_vs_wet_players":
        return _crit(0.05), o
    if cls == "or_crit_vs_playercond":
        return _crit({1: 0.5 if fire else 0.1, 16: 0.03, 65536: 0.05}.get(int(fv), 0.05)), o
    if cls == "or_crit_vs_not_playercond":
        return _crit(0.85 if int(fv) == 1 else 0.5), o
    if cls == "crit_from_behind":
        return _crit(0.25 if melee else 0.12), o
    if cls == "minicrit_while_disguised":
        return _crit(0.1, True), o
    if cls == "minicrits_become_crits":
        return L(1 + 0.1 * (3 / 1.35 - 1)), o
    if cls == "crits_become_minicrits":
        return -0.05, o
    if cls == "mult_crit_chance":
        return (-0.05 if fv < 1 else L(1 + 0.02 * (fv - 1) * 2)), o
    if cls == "crit_dmg_falloff":
        return -0.03, o
    if cls == "critboost":
        return L(3) * 0.9, o
    if cls == "add_onkill_critboost_time":
        return _crit(min(fv, 40) / 80.0), o
    if cls == "gain_stored_crits_on_kill":
        return _crit(0.12 * min(fv, 3) / 3), o
    if cls == "gain_stored_crits_on_hit":
        return _crit(0.25 * min(fv, 3) / 3), o
    if cls == "lose_stored_crits_on_miss":
        return -0.05, o
    if cls == "headshot_is_minicrit":
        return (-0.4 * L(3 / 1.35) if W["headshot"] else 0.0), o
    if cls == "no_headshot":
        return (-0.45 if W["headshot"] else 0.0), o
    # ---------------- shot / projectile / damage type
    if cls == "mult_postfiredelay_scoped":
        return -0.8 * L(fv), o
    if cls == "mult_postfiredelay_with_reduced_health":
        return -0.3 * L(fv), o
    if cls == "mult_bullets_per_shot":
        return 0.85 * L(fv), o
    if cls == "mult_spread_scale":
        return _cl(-0.25 * L(fv), -0.6, 0.3), o
    if cls == "mod_horizontal_spread":
        return -0.03, o
    if cls == "explosive_bullets":
        return 0.12, o
    if cls == "set_dmgtype_ignite":
        return (0.0 if W["fire"] else 0.12), o
    if cls == "mod_pierce_resists_absorbs":
        return 0.05, o
    if cls == "mod_no_dmg_falloff":
        return 0.08, o
    if cls == "mult_projectile_speed":
        return _cl(0.3 * L(fv), -0.7, 0.35), o
    if cls == "mult_explosion_radius":
        return _cl(0.3 * L(fv), -0.6, 0.4), o
    if cls == "projectile_penetration":
        return 0.08, o
    if cls == "bleeding_duration":
        return L(1 + min(fv, 10) * 0.03), o
    if cls == "mod_tranq_onhit":
        return 0.12 * min(fv, 5) / 5, o
    if cls in ("add_viewpunch_onhit", "add_ammo_on_direct_hit", "add_shield_bash_aoe_knockback"):
        return 0.03, o
    if cls in ("instant_reload_on_hit", "instant_reload_on_direct_hit"):
        return ((0.2 if cls == "instant_reload_on_hit" else 0.15) if W["clip"] and W["clip"] > 0 else 0.0), o
    if cls == "deflect_on_smack_hit_player":
        return 0.05, o
    if cls == "add_max_pipebombs":
        return 0.1 * L(max(1, 8 + fv) / 8.0), o
    if cls == "mod_rocket_gravity":
        return (-0.3 * min(abs(fv), 1.5) if W["rocket"] else 0.0), o
    if cls == "set_detonate_mode":
        return {2: -0.15, 3: 0.05}.get(int(fv), 0.0), o
    if cls == "mod_sticky_fizzles":
        return -0.1, o
    if cls in ("fuse_mult", "grenade_no_bounce", "apply_self_knockback", "apply_self_knockback_swing",
               "apply_self_knockback_airblast", "mult_dmgself_push_force"):
        return 0.0, mo
    if cls == "airblast_disabled":
        return -0.15, ut
    # ---------------- defense / sustain
    if cls == "mult_dmgtaken_active":
        return -0.8 * L(fv), df
    if cls == "dmg_from_ranged":
        return -0.6 * L(fv), df
    if cls in ("mult_dmgtaken_from_fire_active", "mult_dmgtaken_from_burning_target_wearer"):
        return -0.12 * L(fv), df
    if cls == "self_mark_for_death":
        return -0.3, df
    if cls == "blast_dmg_to_self":
        return (_cl(-0.12 * L(fv), -0.5, 0.2) if W["explosive"] else 0.0), df
    if cls == "no_self_blast_dmg":
        return (0.12 if W["explosive"] else 0.0), df
    if cls == "customslop_ignite_self":
        return -0.25, df
    if cls == "add_onhit_addhealth":
        h = max(0.0, fv) * (3 if W["rapid"] else 1) * (W["bullets"] if W["pellets"] else 1) ** 0.5
        return L(1 + min(h, 150) / 150 * 0.6), df
    if cls in ("heal_on_kill", "restore_health_on_kill"):
        return L(1 + min(fv, 300) / 300 * 0.25), df
    if cls == "heal_on_kill_crit":
        return L(1 + min(fv, 300) / 300 * 0.1), df
    if cls == "extinguish_restores_health":
        return 0.05, df
    if cls == "flat_heal_on_afterburn_active":
        return 0.1 * min(fv, 20) / 20, df
    if cls in ("mult_health_frompacks", "mult_health_frompacks_active"):
        return 0.08 * L(fv), df
    if cls in ("mult_medigun_healing_received_active", "mult_dispenser_healing_received_active",
               "mult_healing_received_active"):
        return _cl(0.1 * L(fv), -0.2, 0.2), df
    if cls in ("health_kits_can_overheal_active", "dispenser_can_overheal_active", "everything_can_overheal_active",
               "everything_can_overheal_wearer"):
        return 0.04, df
    if cls in ("no_metal_from_dispensers_while_active", "no_primary_ammo_from_dispensers"):
        return -0.03, df
    if cls in ("mult_flinch_resist_active", "mult_flinch_resist_aiming"):
        return _cl(-0.03 * L(fv), -0.06, 0.06), df
    if cls == "add_maxhealth":
        return L(max(0.1, (125 + fv) / 125.0)), df
    # ---------------- mobility
    if cls == "mult_player_movespeed_active":
        if fv < 1:
            return (1.0 if melee else 0.7) * L(fv), mo
        return 0.45 * min(L(fv), L(2.5)), mo
    if cls == "mult_player_aiming_movespeed":
        return 0.15 * L(fv), mo
    if cls == "mod_jump_height_from_weapon":
        return _cl(0.08 * L(fv), -0.1, 0.1), mo
    if cls == "gravity_mod_active":
        return _cl(-0.1 * L(fv), -0.15, 0.05), mo
    if cls in ("air_dash_count", "set_scattergun_has_knockback"):
        return 0.08, mo
    if cls in ("mult_single_wep_deploy_time", "mult_deploy_time", "mult_switch_from_wep_deploy_time"):
        return _cl(-0.12 * L(fv), -0.35, 0.15), mo
    # ---------------- weapon-type main functions
    if cls in UTILITY_MULT and fv > 0:
        return UTILITY_MULT[cls] * L(fv), (o if cls.startswith(("mult_engy_sentry", "mult_sentry", "melee_",
                                                                 "mult_melee", "mult_flame", "mult_wpn", "sniper_",
                                                                 "mult_sniper", "mult_minigun", "mult_mirv"))
                                            else ut)
    if cls == "add_uber_time":
        return 0.4 * L(max(1, 8 + fv) / 8.0), ut
    if cls == "add_onhit_ubercharge":
        return 0.03, ut
    return _fallback(r, fv, effect_of), ut


def _fallback(r, fv, effect_of):
    eff, fmt = effect_of(r) if effect_of else (None, None)
    s = {"positive": 1, "negative": -1}.get(eff, 0)
    if not s:
        return 0.0
    if fv is not None and fv > 0 and fv != 1 and (fmt or "") in ("value_is_percentage", "value_is_inverted_percentage"):
        return s * min(0.3 * abs(L(fv)), 0.4)
    return s * 0.08


def verdict(sc):
    """'objectively better by a lot with no meaningful downside'."""
    return sc["P"] >= 2.0 and sc["n_real_down"] == 0 and sc["down"] > 2 * DOWNSIDE
