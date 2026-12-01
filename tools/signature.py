"""Signature stats: stats tailored to a weapon's TYPE (user 2026-12-01: "CustomSlop weapons must get
stats tailored to their weapon type, not only generic stats" - a medigun variant gets heal rate /
uber build / uber duration / overheal / charge type stats, a lunchbox bite heal / recharge / throw
stats, sticky launchers mine / charge / max-bomb stats, ...).

Phase 1: stock attribute classes only (no new item slots, no SourceMod plugin).

KIND_OF(item_class) -> kind. TABLE[kind] = reviewed entries; every entry is ONE stat:
  key      unique id (also names the CustomSlop definition "customslop sig <key>")
  cls      attribute_class the engine hooks
  pool     an existing 5205 definition name whose text/format reads true for the whole range, or
  text     a NEW CustomSlop definition: description text (literal, ASCII), fmt (description_format:
           decides ADD vs MULTIPLY in the engine - attribute_manager ApplyAttribute - and how the
           number is shown), effect (positive / negative / neutral colour)
  v        (lo, hi) the whole WORKING range (rolled log-uniform when it spans x4+, else uniform);
           or variants=[(value, text)] - one definition per variant (string values, enums whose
           text names the effect)
  integer  roll whole numbers (int hooks truncate; e.g. add_uber_time is an int in the SDK medigun)
  string   attribute_type string (the value is a string the engine parses, e.g. "COND mult")
  extra    [(cls, value, string)] hidden companion attributes emitted with the stat
  classes  the stat only works for these wielding classes (Engineer buildings, Spy cloak, ...)
  needs_base  donor base attribute classes the stat needs (the MIRV impact damage needs mirv_impact)
  status   "verified" = read site in the 2024 TF2C source AND class string in the live 5205
           server.dll AND the research found no semantic change (and/or a live 5205 item uses it);
           "needs_test" = SDK-only, 5205-only or changed: rolled only with cfg
           signature_allow_untested until analysis/signature_verify.json promotes it
  why      evidence (file:line in the research notes, sig_research_*.md)
The gimmick key of every entry is "sig:<cls>" (one stat per attribute class and cooldown key).

Research (read-only, 2026-12-01): sig_research_support.md (medigun, heal launcher, banner,
lunchbox, jar, Civilian boost), sig_research_projectile.md (launchers, projectile knobs),
sig_research_class.md (PDA, wrench, knife, melee, flamethrower, minigun, sniper, Civilian).
Caveat: live 5205 = 2025 TF2 SDK + TF2C additions; a class string in the dll does not prove a
weapon reads it.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VERIFY = os.path.join(ROOT, "analysis", "signature_verify.json")

V, N = "verified", "needs_test"
PCT, INV, ADD, ADDP = ("value_is_percentage", "value_is_inverted_percentage", "value_is_additive",
                       "value_is_additive_percentage")

# ---------------------------------------------------------------- kinds
_KIND_RX = [
    (r"^tf_weapon_medigun$", "medigun"),
    (r"^tf2c_weapon_heallauncher$", "heallauncher"),
    (r"^tf_weapon_buff_item$", "buff"),
    (r"^tf_weapon_lunchbox(_drink)?$", "lunchbox"),
    (r"^tf_weapon_jar(_milk|_gas)?$", "jar"),
    (r"^tf2c_weapon_umbrella$", "umbrella"),
    (r"^tf2c_weapon_taser$", "taser"),
    (r"^tf2c_weapon_brick$", "brick"),
    (r"^tf_weapon_grenade_mirv$", "mirv"),
    (r"^tf_weapon_pipebomblauncher$", "sticky"),
    (r"^tf_weapon_grenadelauncher$", "grenadelauncher"),
    (r"^tf2c_weapon_cyclops$", "cyclops"),
    (r"^tf_weapon_rocketlauncher", "rocket"),
    (r"^tf_weapon_flaregun$", "flaregun"),
    (r"^tf_weapon_compound_bow$", "bow"),
    (r"^tf2c_weapon_coilgun$", "coilgun"),
    (r"^tf2c_weapon_tranq$", "tranq"),
    (r"^tf_weapon_syringegun", "syringe"),
    (r"^tf2c_weapon_nailgun$", "syringe"),
    (r"^tf_weapon_flamethrower$", "flamethrower"),
    (r"^tf_weapon_minigun$", "minigun"),
    (r"^tf_weapon_sniperrifle$", "sniperrifle"),
    (r"^tf2c_weapon_hunting_revolver$", "hunting_revolver"),
    (r"^tf_weapon_revolver", "revolver"),
    (r"^tf2c_weapon_doubleshotgun$", "doubleshotgun"),
    (r"^tf_weapon_scattergun$", "scattergun"),
    (r"^tf_weapon_shotgun_building_rescue$", "rescue"),
    (r"^tf_weapon_shotgun", "shotgun"),
    (r"^tf_weapon_(pistol|smg)", "hitscan"),
    (r"^tf2c_weapon_aagun$", "hitscan"),
    (r"^tf_weapon_knife$", "knife"),
    (r"^tf_weapon_wrench$", "wrench"),
    (r"^tf2c_weapon_anchor$", "anchor"),
    (r"^tf2c_weapon_chains$", "chains"),
    (r"^tf2c_weapon_scythe$", "scythe"),
    (r"^tf_weapon_fists$", "fists"),
    (r"^(tf_weapon_(bat|bottle|club|shovel|fireaxe|bonesaw|sword)|saxxy)", "melee"),
]
MELEE_KINDS = {"melee", "fists", "knife", "wrench", "anchor", "chains", "scythe", "umbrella", "taser"}
# weapons that never deal damage: their signature stats make up most of the weapon
NO_DAMAGE_KINDS = {"medigun", "lunchbox", "jar", "buff", "heallauncher"}


def KIND_OF(item_class):
    ic = (item_class or "").lower()
    for rx, k in _KIND_RX:
        if re.search(rx, ic):
            return k
    return None


def E(key, cls, v=None, *, pool=None, text=None, fmt=ADD, effect="neutral", status=N, variants=None,
      integer=False, string=False, extra=(), classes=None, needs_base=(), why="", req=None):
    return dict(key=key, cls=cls, v=v, pool=pool, text=text, fmt=fmt, effect=effect, status=status,
                variants=variants, integer=integer, string=string, extra=list(extra), classes=classes,
                needs_base=set(needs_base), why=why, req=req)


# ---------------------------------------------------------------- shared entry builders
def _fuse(kind_word, base, status=V):
    return [E("%s_fuse+" % kind_word, "fuse_mult", (1.25, 4.0), text="+%s1% fuse time on grenades", fmt=PCT,
              effect="neutral", status=status, why="tf_weaponbase_grenadeproj.cpp:525-529 (%s base fuse %s s)" % (kind_word, base)),
            E("%s_fuse-" % kind_word, "fuse_mult", (0.1, 0.8), text="%s1% fuse time on grenades", fmt=PCT,
              effect="neutral", status=status, why="SetDetonateTimerLength x v; 0 would explode on the next think")]


def _charge(kw, what, status=V):
    return [E("%s_charge-" % kw, "stickybomb_charge_rate", (0.05, 0.8), pool="stickybomb charge rate", status=status,
              why="inverted %%: 'Max charge time decreased by X%%' (%s); 0 = instant launch, HUD guards it" % what),
            E("%s_charge+" % kw, "stickybomb_charge_rate", (1.25, 3.0), text="+%s1% max charge time", fmt=PCT,
              effect="negative", status=status, why=what)]


def _flat_speed(kw, text, status=V, why=""):
    return [E("%s_flatspeed" % kw, "chargeweapon_no_extra_speed", (1, 1), text=text, effect="neutral", status=status,
              why=why or "chargeweapon_no_extra_speed (5131 has no text): fixed minimum speed, no charge ramp")]


def _effectbar(kw, base_s, status=V):
    return [E("%s_recharge-" % kw, "effectbar_recharge_rate", (0.1, 0.8), pool="effect bar recharge rate increased",
              status=status, why="effect bar time %s s x v (C24 tf_weaponbase.cpp:1918-1931); inverted %% v<1 reads true; never 0" % base_s),
            E("%s_recharge+" % kw, "effectbar_recharge_rate", (1.25, 5.0), text="+%s1% longer recharge time", fmt=PCT,
              effect="negative", status=status, why="effect bar time %s s x v" % base_s)]


def _gravity(kw, base, noun, status=V):
    return [E("%s_gravity_flat" % kw, "mod_rocket_gravity", (0.02, round(base * 0.6, 2)),
              text="%s fly flatter, with a small upward kick" % noun, fmt=ADDP, effect="positive", status=status,
              why="CTFBaseRocket::Create replaces the %s gravity %s and adds 100 u/s up (tf_weaponbase_rocket.cpp:300-317)" % (noun.lower(), base)),
            E("%s_gravity_arc" % kw, "mod_rocket_gravity", (round(base * 2, 2), 2.0),
              text="%s drop in a steep arc" % noun, fmt=ADDP, effect="neutral", status=status,
              why="as above; 1.0 = player gravity")]


def _lifetime(kw, noun, extra_text, lo, hi, status=N, why=""):
    return [E("%s_lifetime" % kw, "rocket_lifetime", (lo, hi), text="%s explode in mid-air after %%s1 seconds%s" % (noun, extra_text),
              fmt=ADD, effect="neutral", status=status,
              why=why or "rocket_lifetime 5039 is hidden: CTFBaseRocket::Spawn schedules DetonateThink (C24 tf_weaponbase_rocket.cpp:166-172)")]


MELEE_COMMON = [
    E("melee_range+", "melee_range_multiplier", (1.25, 3.0), text="+%s1% melee range", fmt=PCT, effect="positive", status=V,
      why="trace length x v (C24 tf_weaponbase_melee.cpp:919, SDK :420); 264 is hidden"),
    E("melee_range-", "melee_range_multiplier", (0.4, 0.8), text="%s1% melee range", fmt=PCT, effect="negative", status=V,
      why="as above"),
    E("melee_bounds+", "melee_bounds_multiplier", (1.25, 3.0), text="+%s1% melee hit area", fmt=PCT, effect="positive", status=V,
      why="swing hull x v (C24 tf_weaponbase_melee.cpp:477, SDK :399); 263 is hidden"),
    E("melee_bounds-", "melee_bounds_multiplier", (0.3, 0.8), text="%s1% melee hit area", fmt=PCT, effect="negative", status=V,
      why="as above"),
    E("melee_smack-", "mult_melee_smack_delay", (0.2, 0.8), text="%s1% shorter delay before a swing hits", fmt=INV,
      effect="positive", status=V, why="smack delay x v (C24 tf_weaponbase_melee.cpp:375); 5237 has no text"),
    E("melee_smack+", "mult_melee_smack_delay", (1.25, 3.0), text="+%s1% longer delay before a swing hits", fmt=PCT,
      effect="negative", status=V, why="as above"),
    E("melee_deflect", "deflect_on_swing", (1, 1), text="Swings deflect enemy projectiles", effect="positive", status=V,
      why="C24 tf_weaponbase_melee.cpp:98,123; 5233 has no text"),
]

# ---------------------------------------------------------------- the reviewed table
TABLE = {
    # ---- support: no damage -----------------------------------------------------------------
    "medigun": [
        E("medigun_heal+", "mult_medigun_healrate", (1.25, 4.0), pool="heal rate bonus", status=V,
          why="heal rate x v on the owner (SDK tf_weapon_medigun.cpp:508; C24 :540)"),
        E("medigun_heal-", "mult_medigun_healrate", (0.1, 0.8), pool="heal rate penalty", status=V,
          why="as above; 0 would stop healing and uber build"),
        E("medigun_uber+", "mult_medigun_uberchargerate", (1.25, 5.0), pool="ubercharge rate bonus", status=V,
          why="build x v (SDK :1326 owner; C24 :802)"),
        E("medigun_uber-", "mult_medigun_uberchargerate", (0.1, 0.8), pool="ubercharge rate penalty", status=V,
          why="as above; 0 = can never build"),
        E("medigun_overheal_uber-", "mult_medigun_overheal_uberchargerate", (0.1, 0.8),
          pool="ubercharge overheal rate penalty", status=V,
          why="build x v while the patient is overhealed (SDK :1320-1323; C24 heal launcher :409)"),
        E("medigun_ubertime+", "add_uber_time", (1, 12), pool="uber duration bonus", integer=True, status=V,
          why="drain = 1/(int)(8+v) (SDK :1437-1446; C24 :1262); whole seconds"),
        E("medigun_ubertime-", "add_uber_time", (-7, -1), text="%s1 seconds UberCharge duration", fmt=ADD,
          effect="negative", integer=True, status=V,
          why="total 8+v must stay > 0: -8 divides by zero, below -8 the drain is negative (endless uber)"),
        E("medigun_overheal+", "mult_medigun_overheal_amount", (1.2, 2.5), pool="overheal bonus", status=V,
          why="max overheal up (SDK :2669-2683 adds v-1 to the 0.5 bonus; C24 tf_player_shared.cpp:1565 multiplies)"),
        E("medigun_overheal-", "mult_medigun_overheal_amount", (0.1, 0.8), text="%s1% max overheal", fmt=PCT,
          effect="negative", status=V, why="v<1 multiplies the overheal bonus (SDK :2669-2683)"),
        E("medigun_decay+", "mult_medigun_overheal_decay", (1.25, 10.0), text="+%s1% longer overheal duration", fmt=PCT,
          effect="positive", status=N, why="decay = boost/(15 x v) (SDK tf_player_shared.cpp:2708-2711); SDK only"),
        E("medigun_decay-", "mult_medigun_overheal_decay", (0.1, 0.8), pool="overheal decay penalty", status=N,
          why="inverted v<1: 'X% shorter overheal time'; never 0 (divide by zero)"),
        E("medigun_charge_crit", "set_charge_type", (1, 1), pool="medigun charge is crit boost", status=V,
          why="g_MedigunEffects[1] = CRITBOOSTED; the live Kritzkrieg uses it (items_game.txt:942-944)"),
        E("medigun_charge_megaheal", "set_charge_type", (2, 2), pool="medigun charge is megaheal", status=N,
          why="index 2: SDK MEGAHEAL, TF2C 2024 RADIAL_UBER - probe on the test server"),
        E("medigun_charge_bullet", "set_charge_type", (3, 3), text="UberCharge grants bullet resistance instead of invulnerability",
          effect="neutral", status=N, why="index 3 = MEDIGUN_UBER_BULLET_RESIST in the SDK table; no range check - probe"),
        E("medigun_charge_blast", "set_charge_type", (4, 4), text="UberCharge grants blast resistance instead of invulnerability",
          effect="neutral", status=N, why="index 4 = UBER_BLAST_RESIST (SDK); probe"),
        E("medigun_charge_fire", "set_charge_type", (5, 5), text="UberCharge grants fire resistance instead of invulnerability",
          effect="neutral", status=N, why="index 5 = UBER_FIRE_RESIST (SDK); probe"),
        E("medigun_mastery", "healing_mastery", (1, 1), pool="healing mastery", status=N,
          why="SDK only (tf_weapon_medigun.cpp:510-516); fixed text = level 1"),
        E("medigun_overheal_expert", "overheal_expert", (1, 1), pool="overheal expert", status=N,
          why="SDK only (:2694-2726); fixed text = 1 point"),
        E("medigun_keep_uber", "ubercharge_preserved_on_spawn_max", (0.1, 1.0), text="Keeps up to %s1% UberCharge after death",
          fmt=ADDP, effect="positive", status=N, why="SDK only (:796); pool 811 text is wrong ('organs')"),
        E("medigun_quickfix_mode", "set_weapon_mode", (2, 2), text="Follows patients' blast jumps and self-heals while UberCharged",
          effect="positive", status=N, why="SDK medigun type 2 (tf_weapon_medigun.h:25-28, tf_gamemovement.cpp:500)"),
    ],
    "heallauncher": [
        E("heallauncher_speed+", "mult_projectile_speed", (1.25, 2.5), pool="Projectile speed increased", status=N,
          why="C24 heal grenade speed; 5205 heal code is not the 2024 code (apply_heal_explosion absent)"),
        E("heallauncher_speed-", "mult_projectile_speed", (0.4, 0.8), pool="Projectile speed decreased", status=N, why="as above"),
        E("heallauncher_radius+", "mult_explosion_radius", (1.25, 2.5), pool="Blast radius increased", status=N,
          why="C24 tf_weapon_grenade_healimpact.cpp:270-275 heal splash radius"),
        E("heallauncher_radius-", "mult_explosion_radius", (0.4, 0.8), pool="Blast radius decreased", status=N, why="as above"),
        E("heallauncher_heal+", "mult_medigun_healrate", (1.25, 3.0), pool="heal rate bonus", status=N,
          why="C24 tf_weapon_grenade_healimpact.cpp:293"),
        E("heallauncher_uber+", "mult_medigun_uberchargerate", (1.25, 4.0), pool="ubercharge rate bonus", status=N,
          why="C24 tf_weapon_heallauncher.cpp:409-416 (direct-hit uber)"),
        E("heallauncher_ubertime+", "add_uber_time", (1, 8), pool="uber duration bonus", integer=True, status=N,
          why="C24 :653-657 generator duration 5 s + v"),
    ],
    "buff": [
        E("buff_duration+", "mod_buff_duration", (1.2, 3.0), pool="increase buff duration", status=N,
          why="10 pulses x v, int (SDK tf_player_shared.cpp:13707-13767); SDK only"),
        E("buff_duration-", "mod_buff_duration", (0.3, 0.8), text="%s1% buff duration", fmt=PCT, effect="negative", status=N,
          why="as above"),
        E("buff_range+", "mod_soldier_buff_range", (1.25, 3.0), text="+%s1% buff radius", fmt=PCT, effect="positive", status=N,
          why="450u x v (SDK :13884-13885); no pool definition"),
        E("buff_range-", "mod_soldier_buff_range", (0.3, 0.8), text="%s1% buff radius", fmt=PCT, effect="negative", status=N,
          why="as above"),
    ],
    "lunchbox": [
        E("lunchbox_heal+", "lunchbox_healing_scale", (1.25, 4.0), text="+%s1% healing per bite", fmt=PCT, effect="positive",
          status=V, why="per-bite heal x v (SDK tf_weapon_lunchbox.cpp:415-417; C24 :265-267); caps at max HP"),
        E("lunchbox_heal-", "lunchbox_healing_scale", (0.1, 0.8), pool="lunchbox healing decreased", status=V,
          why="as above"),
        E("lunchbox_recharge-", "mult_item_meter_charge_rate", (0.15, 0.8), pool="mult_item_meter_charge_rate", status=N,
          why="meter time x v (SDK tf_player_shared.cpp:7880-7883); SDK only; inverted v<1 = 'X% faster recharge rate'"),
        E("lunchbox_recharge+", "mult_item_meter_charge_rate", (1.25, 4.0), text="+%s1% longer recharge time", fmt=PCT,
          effect="negative", status=N, why="as above"),
        E("lunchbox_critboost", "mod_lunchbox_critboostable", (1, 1),
          text="While crit-boosted: bites heal triple and overheal, the thrown snack is a full health kit",
          effect="positive", status=N, why="C24 tf_weapon_lunchbox.cpp:148-151,259-263,368-373; SDK lunchbox lacks it"),
        E("lunchbox_throw_small", "custom_lunchbox_throwable_type", (1, 1), text="Alt-Fire: throws a small health kit",
          effect="negative", status=N, why="C24 :153-167 (1 = small, 3 = full kit)"),
        E("lunchbox_throw_full", "custom_lunchbox_throwable_type", (3, 3), text="Alt-Fire: throws a full health kit",
          effect="positive", status=N, why="as above"),
        E("lunchbox_throwspeed+", "mult_lunchbox_throwable_velocity", (1.5, 4.0), text="+%s1% throw speed", fmt=PCT,
          effect="positive", status=N, why="500 u/s x v (C24 :174-176); 5223 is hidden"),
        E("lunchbox_throwspeed-", "mult_lunchbox_throwable_velocity", (0.2, 0.7), text="%s1% throw speed", fmt=PCT,
          effect="negative", status=N, why="as above"),
        E("lunchbox_mode_choc", "set_weapon_mode", (1, 1), pool="lunchbox adds maxhealth bonus", status=N,
          why="SDK lunchbox type 1: 25/bite, +50 max HP for 30 s (tf_weapon_lunchbox.cpp:385-412); probe"),
        E("lunchbox_mode_steak", "set_weapon_mode", (2, 2),
          text="Eating grants mini-crits and a speed boost for 16 seconds but no healing; melee only while it lasts",
          effect="neutral", status=N, why="SDK type 2 ADDS_MINICRITS (:394-402); probe"),
        E("lunchbox_mode_ammo", "set_weapon_mode", (5, 5), text="Each bite also restores 25% primary ammo",
          effect="positive", status=N, why="SDK type 5 ADDS_AMMO (:427-431); probe"),
        E("lunchbox_addcond_speed", "lunchbox_addcond", None, string=True, status=N,
          variants=[("{TF_COND_SPEED_BOOST} 4", "Each bite grants a speed boost for 4 seconds"),
                    ("{TF_COND_SPEED_BOOST} 8", "Each bite grants a speed boost for 8 seconds")],
          why="per bite AddCond(id, dur) (C24 :278-288); 5205 numeric IDs from the test-server ETFCond dump"),
        E("lunchbox_addcond_minicrit", "lunchbox_addcond", None, string=True, status=N,
          variants=[("{TF_COND_OFFENSEBUFF} 3", "Each bite grants mini-crits for 3 seconds")],
          why="as above"),
    ],
    "jar": _effectbar("jar", "20.1") + [
        E("jar_snare", "applies_snare_effect", None, fmt=PCT, effect="positive", status=N,
          variants=[(0.65, "Coated enemies are slowed by 35% for 10 seconds"), (0.5, "Coated enemies are slowed by 50% for 10 seconds")],
          why="StunPlayer(10 s, v, MOVEMENT) on coated enemies (SDK tf_weapon_jar.cpp:376-381); SDK only"),
        E("jar_extinguish", "extinguish_reduces_cooldown", (0.2, 0.9), text="Extinguishing teammates refunds %s1% of the recharge",
          fmt=INV, effect="positive", status=N, why="refunds (1-v) of the bar (SDK tf_weapon_jar.cpp:454-466); SDK only"),
    ],
    # ---- Civilian umbrella / derby cane --------------------------------------------------------
    "umbrella": [
        E("umbrella_cooldown-", "umbrella_recharge_rate", (0.25, 0.8), pool="umbrella recharge rate increased", status=N,
          why="live Derby Cane 0.85 = '+15% increase in recharge rate' (items_game.txt:2912); 5205-only, probe the cooldown"),
        E("umbrella_cooldown+", "umbrella_recharge_rate", (1.25, 3.0), text="+%s1% longer Alt-Fire boost cooldown", fmt=PCT,
          effect="negative", status=N, why="as above"),
        E("umbrella_boost_speed", "add_civ_boost_override", None, string=True, status=V,
          variants=[("TF2C_COND_CIV_SPEED 1", "Alt-Fire boost gives a speed boost instead of the damage boost")],
          why="exactly the live Derby Cane value (items_game.txt:2917)"),
        E("umbrella_boost_speed_dur", "add_civ_boost_override", None, string=True, status=N,
          variants=[("TF2C_COND_CIV_SPEED 2", "Alt-Fire boost gives a speed boost lasting twice as long, instead of the damage boost"),
                    ("TF2C_COND_CIV_SPEED 0.5", "Alt-Fire boost gives a speed boost lasting half as long, instead of the damage boost")],
          why="C24 :141-159 'cond mult': duration = boost time x mult; 5205 parser accepts names"),
        E("umbrella_boost_heal", "add_civ_boost_override", None, string=True, status=N,
          variants=[("TF2C_COND_CIV_HEAL 1", "Alt-Fire boost heals the teammate over time instead of the damage boost")],
          why="TF2C_COND_CIV_HEAL in the 5205 cond table; effect unverified - probe"),
        E("umbrella_boost_damage_dur", "add_civ_boost_override", None, string=True, status=N,
          variants=[("TF2C_COND_CIV_DAMAGE 2", "Alt-Fire damage boost lasts twice as long"),
                    ("TF2C_COND_CIV_DAMAGE 0.5", "Alt-Fire damage boost lasts half as long")],
          why="TF2C_COND_CIV_DAMAGE is probably the default boost; probe"),
        E("umbrella_boost_enemy_tranq", "add_civ_boost_override", None, string=True, status=N,
          variants=[("TF2C_COND_TRANQUILIZED 1", "Alt-Fire tranquilizes the targeted ENEMY instead of boosting a teammate")],
          extra=[("add_civ_boost_enemies", 1, False)],
          why="add_civ_boost_enemies flips the trace to enemies (C24 :73-84); probe"),
        E("umbrella_boost_self", "add_civ_boost_to_self", (1, 1), text="Alt-Fire boost also applies to you",
          effect="positive", status=N, why="5205-only ('add_civ_boost_to_self: %d, %2.2f'); semantics unknown - probe"),
    ] + MELEE_COMMON,
    "taser": _effectbar("taser", "30") + [
        E("taser_heal+", "mult_taser_heal_scale", (1.25, 3.0), text="+%s1% healing on teammates from a full charge", fmt=PCT,
          effect="positive", status=V, why="heal x v, int (C24 tf_weapon_taser.cpp:136-147); 5150 is hidden"),
        E("taser_heal-", "mult_taser_heal_scale", (0.1, 0.8), text="%s1% healing on teammates from a full charge", fmt=PCT,
          effect="negative", status=V, why="as above"),
        E("taser_noscale", "mod_taser_damage_noscale", (1, 1), text="Deals full damage regardless of charge",
          effect="positive", status=V, why="C24 tf_weapon_taser.cpp:228-231; 5151 is hidden"),
    ] + MELEE_COMMON,
    # ---- throwables ------------------------------------------------------------------------------
    "brick": _charge("brick", "brick wind-up 0.15 s x v (C24 tf_weapon_throwable.cpp:227-232; brick class mapping unverified)", status=N)
    + _effectbar("brick", "6", status=N) + [
        E("brick_minicrit_time", "mod_brick_minicrit_over_time", (0.2, 1.5), text="Mini-crits after %s1 seconds of flight",
          fmt=ADD, effect="positive", status=N, why="C24 tf_projectile_brick.cpp:244-254 (dead in 2024: projectile hook); live base Brick uses 0.6"),
    ],
    "mirv": _fuse("mirv", "2.5") + _charge("mirv", "pack charge 2 s x v (C24 tf_weapon_mirv.cpp:191-196)")
    + _flat_speed("mirv", "Throw speed does not increase while charging", why="C24 tf_weapon_mirv.cpp:170-188")
    + _effectbar("mirv", "10") + [
        E("mirv_bomblets+", "bomblets_count_mod", None, fmt=PCT, status=V, effect="positive",
          variants=[(1.25, "+25% bomblets per pack (5)"), (1.5, "+50% bomblets per pack (6)"), (2.0, "+100% bomblets per pack (8)"),
                    (2.5, "+150% bomblets per pack (10)"), (3.0, "+200% bomblets per pack (12)")],
          why="4 x v, int-truncated (C24 tf_weapon_grenade_mirv.cpp:144,209-210); <= 3x for the edict budget"),
        E("mirv_bomblets-", "bomblets_count_mod", None, fmt=PCT, status=V, effect="negative",
          variants=[(0.25, "-75% bomblets per pack (1)"), (0.5, "-50% bomblets per pack (2)"), (0.75, "-25% bomblets per pack (3)")],
          why="as above"),
        E("mirv_scatter", "bomblets_velocity_horizontal", (100, 800), text="+%s1 bomblet scatter speed", fmt=ADD,
          effect="neutral", integer=True, status=V, why="added to the +-375 random xy scatter (C24 tf_weapon_grenade_mirv.cpp:213-219)"),
        E("mirv_pop", "bomblets_velocity_vertical", (100, 800), text="+%s1 bomblet pop-up speed", fmt=ADD,
          effect="neutral", integer=True, status=V, why="added to the 150-350 z scatter (:213-219)"),
        E("mirv_drag-", "mirv_drag_mod", (0.05, 0.8), text="%s1% air drag on the pack", fmt=PCT, effect="positive", status=V,
          why="drag x v (C24 tf_weapon_grenade_mirv.cpp:86-92); 5001 has no text"),
        E("mirv_drag+", "mirv_drag_mod", (1.5, 5.0), text="+%s1% air drag on the pack", fmt=PCT, effect="negative", status=V,
          why="as above"),
        E("mirv_impact+", "mult_mirv_impact_damage", (1.25, 5.0), text="+%s1% pack impact damage", fmt=PCT, effect="positive",
          status=V, needs_base={"mirv_impact"}, why="impact dmg x v (C24 :321-355); needs the donor's mirv_impact"),
        E("mirv_impact-", "mult_mirv_impact_damage", (0.1, 0.8), text="%s1% pack impact damage", fmt=PCT, effect="negative",
          status=V, needs_base={"mirv_impact"}, why="as above"),
    ],
    # ---- grenades / stickies -----------------------------------------------------------------
    "sticky": _charge("sticky", "max charge 4 s x v (C24 tf_weapon_pipebomblauncher.cpp:490-495)")
    + _flat_speed("sticky", "Launch speed does not increase while charging", why="C24 tf_weapon_pipebomblauncher.cpp:167-171") + [
        E("sticky_max+", "add_max_pipebombs", (1, 24), pool="max pipebombs increased", integer=True, status=V,
          why="8+v (C24 :522-527); total <= 32 for the edict budget"),
        E("sticky_max-", "add_max_pipebombs", (-7, -1), pool="max pipebombs decreased", integer=True, status=V,
          why="total must stay >= 1: 0 indexes an empty vector (C24 :205-207)"),
        E("sticky_nostick", "stickies_dont_stick", (1, 1), text="Stickybombs bounce and roll instead of sticking",
          effect="neutral", status=V, why="C24 tf_weapon_grenade_stickybomb.cpp:769-772"),
        E("sticky_proxy", "mod_sticky_is_proxy", (1, 1), pool="proximity mines", status=N,
          why="live text 'Tripmines explode when laser is crossed' (5205 reworked); probe"),
        E("sticky_landmine", "mod_sticky_is_landmine", (1, 1), text="Stickybombs are land mines that explode when an enemy steps on them",
          effect="neutral", status=N, why="5205-only class, no source; probe"),
        E("sticky_tripwire", "mod_sticky_is_tripwire", (1, 1), text="Stickybombs are tripwire mines that explode when the laser is crossed",
          effect="neutral", status=N, why="5205-only; the live Mine Layer uses it (hidden 5310); probe"),
        E("sticky_nodet", "mod_sticky_no_detonation", (1, 1), text="Alt-Fire cannot detonate stickybombs",
          effect="negative", status=N, why="C24 tf_weapon_pipebomblauncher.cpp:315-331; pairs with mines; probe"),
        E("sticky_armtime-", "sticky_arm_time", (-0.6, -0.2), text="%s1 sec. stickybomb arm time", fmt=ADD,
          effect="positive", status=N, why="SDK-only read (tf_weapon_grenade_pipebomb.cpp:1190) - may not reach TF2C's launcher"),
    ],
    "grenadelauncher": _fuse("gl", "2.0") + [
        E("gl_nobounce", "grenade_no_bounce", (1, 1), pool="grenade no bounce", status=V,
          why="halves velocity per collision (C24 tf_weapon_grenade_pipebomb.cpp:287-298)"),
        E("gl_shatter", "set_detonate_mode", (2, 2), pool="sticky air burst mode", status=V,
          why="2 = FIZZLEONWORLD (C24 :272-283): only direct hits count"),
        E("gl_impact", "set_detonate_mode", (3, 3), text="Grenades explode on impact with any surface",
          effect="neutral", status=N, why="3 = EXPLODEONWORLD (C24 :272-283); probe"),
        E("gl_timerdmg-", "grenade_detonation_damage_penalty", (0.1, 0.9), pool="grenade detonation damage penalty", status=V,
          why="timer explosions x 0.6 x v (C24 :189-191)"),
        E("gl_timerdmg+", "grenade_detonation_damage_penalty", (1.1, 1.66), text="+%s1% damage on grenades that explode on timer",
          fmt=PCT, effect="positive", status=V, why="1.66 cancels the 0.6 timer penalty"),
    ],
    "cyclops": _fuse("cyclops", "0.5") + [
        E("cyc_nobounce", "grenade_no_bounce", (1, 1), pool="grenade no bounce", status=V, why="inherits the pipe class"),
        E("cyc_shatter", "set_detonate_mode", (2, 2), pool="sticky air burst mode", status=V, why="inherits the pipe class"),
        E("cyc_impact", "set_detonate_mode", (3, 3), text="Grenades explode on impact with any surface", effect="neutral",
          status=N, why="as the grenade launcher; probe"),
        E("cyc_timerdmg-", "grenade_detonation_damage_penalty", (0.1, 0.9), pool="grenade detonation damage penalty", status=V,
          why="pipe Detonate x 0.6 x v"),
    ],
    # ---- rocket family -------------------------------------------------------------------------
    "rocket": [
        E("rocket_gravity", "mod_rocket_gravity", (0.05, 2.0), pool="rocket gravity", status=V,
          why="arcing rockets (tf_weaponbase_rocket.cpp:300-317); live RPG uses 0.45"),
    ] + _lifetime("rocket", "Rockets", "", 0.15, 5.0),
    "flaregun": _gravity("flare", 0.3, "Flares") + [
        E("flare_nocrit", "not_crit_vs_burning_flare", (1, 1), text="No guaranteed critical hits vs burning players",
          effect="negative", status=V, why="C24 tf_projectile_flare.cpp:121-126; 5192 has no text"),
    ] + _lifetime("flare", "Flares", ", igniting enemies near the burst", 0.2, 3.0,
                  why="flare Spawn calls CTFBaseRocket::Spawn: mid-air radius burst with DMG_IGNITE (C24 :166-172,770-841)"),
    "tranq": _gravity("tranq", 0.2, "Darts") + _lifetime("tranq", "Darts", "", 0.3, 4.0),
    "coilgun": [
        E("coil_bounce+", "mod_coil_max_bounces", (1, 7), text="+%s1 bounces on fully charged coils", fmt=ADD,
          effect="positive", integer=True, status=V, why="3+v bounces at speed >= 3000 (C24 tf_projectile_coil.cpp:263-265)"),
        E("coil_bounce-", "mod_coil_max_bounces", (-3, -1), text="%s1 bounces on fully charged coils", fmt=ADD,
          effect="negative", integer=True, status=V, why="as above"),
        E("coil_bouncedmg", "mod_coil_bounce_damage_penalty", (5, 60), text="+%s1 damage lost per coil bounce", fmt=ADD,
          effect="negative", integer=True, status=V, why="15+v lost per bounce, floored at 0 (C24 :129-136)"),
        E("coil_charge-", "mod_charge_time", (-1.2, -0.3), text="%s1 sec. coil charge time", fmt=ADD, effect="positive",
          status=V, why="1.5+v (C24 tf_weapon_coilgun.cpp:346-360); keep the total > 0. NB the SDK also reads "
                        "mod_charge_time on the player (shield charge, tf_player_shared.cpp:6025)"),
        E("coil_charge+", "mod_charge_time", (0.3, 5.0), text="+%s1 sec. coil charge time", fmt=ADD, effect="negative",
          status=V, why="as above"),
        E("coil_explode+", "mod_coilgun_explode_time", (0.5, 10.0), text="+%s1 sec. before an overcharged coil explodes",
          fmt=ADD, effect="positive", status=V, why="1.5+v grace (C24 :362-375)"),
        E("coil_explode-", "mod_coilgun_explode_time", (-1.2, -0.3), text="%s1 sec. before an overcharged coil explodes",
          fmt=ADD, effect="negative", status=V, why="as above; keep the total > 0"),
    ],
    "bow": _flat_speed("bow", "Arrow speed does not increase while drawing",
                       why="C24 tf_weapon_compound_bow.cpp (chargeweapon_no_extra_speed): flat 1800 x speed mult") + [
        E("bow_pierce", "projectile_penetration", (1, 1), pool="projectile penetration", status=V,
          why="only FireArrow, only == 1 (C24 tf_weaponbase_gun.cpp:1543-1548)"),
        E("bow_jumpdraw", "mod_sniper_zoom_while_jumping", (1, 1), text="Can draw the bow while airborne", effect="positive",
          status=V, why="C24 tf_weapon_compound_bow.cpp:332-341; 5226 has no text"),
        E("bow_minicrit_head", "headshot_is_minicrit", (1, 1), pool="headshot is minicrit", status=N,
          why="arrow-side read (C24 tf_projectile_arrow.cpp:472-485); live arrow class is tf2c_projectile_arrow"),
        E("bow_noheadshot", "no_headshot", (1, 1), text="Arrows cannot headshot", effect="negative", status=N,
          why="arrow-side read (C24 :205-216); live arrow class differs"),
        E("bow_firearrows", "mod_set_fire_arrows", (1, 1), text="Arrows are always on fire", effect="positive", status=N,
          why="5205-only; presumably sets m_bArrowAlight - probe"),
    ],
    # ---- class weapons ------------------------------------------------------------------------
    "flamethrower": [
        E("flame_airblast_refire-", "mult_airblast_refire_time", (0.25, 0.8), text="%s1% shorter airblast refire time",
          fmt=INV, effect="positive", status=V, why="refire x v, <= 0 means 1 (SDK tf_weapon_flamethrower.cpp:1024-1030; C24 :278,548); 256 is hidden"),
        E("flame_airblast_refire+", "mult_airblast_refire_time", (1.25, 3.0), text="+%s1% longer airblast refire time",
          fmt=PCT, effect="negative", status=V, why="as above"),
        E("flame_backcrit", "set_flamethrower_back_crit", (1, 1), pool="mod flamethrower back crit", status=N,
          why="SDK only (:876)"),
        E("flame_cone+", "mult_airblast_cone_scale", (1.25, 2.0), text="+%s1% airblast cone size", fmt=PCT, effect="positive",
          status=N, why="SDK only (:1682-1690)"),
        E("flame_reverse", "reverse_airblast", (1, 1), text="Airblast pulls enemies toward you", effect="neutral", status=N,
          why="SDK only (:1665-1667)"),
        E("flame_dash", "airblast_dashes", (1, 1), text="Airblast dashes you in your movement direction instead of deflecting",
          effect="neutral", status=N, why="SDK only (:985-995)"),
    ],
    "minigun": [
        E("minigun_spinup+", "mult_minigun_spinup_time", (1.25, 3.0), pool="minigun spinup time increased", status=V,
          why="spin-up x v (C24 :629; SDK :258-262)"),
        E("minigun_spinup-", "mult_minigun_spinup_time", (0.1, 0.8), pool="minigun spinup time decreased", status=V,
          why="as above; inverted v<1 reads 'X% faster'"),
        E("minigun_spindown-", "mult_minigun_spindown_time", (0.2, 0.8), text="%s1% faster spin down time", fmt=INV,
          effect="positive", status=V, why="spin-down x v (C24 tf_weapon_minigun.cpp:645-650); no pool definition"),
        E("minigun_spindown+", "mult_minigun_spindown_time", (1.25, 3.0), text="+%s1% slower spin down time", fmt=PCT,
          effect="negative", status=V, why="as above"),
        E("minigun_jump", "minigun_jump_while_revved", (1, 1), text="Can jump while spun up", effect="positive", status=V,
          why="C24 tf_weapon_minigun.cpp:164-169; 5196 has no text"),
        E("minigun_noflinch", "aiming_no_flinch", (1, 1), pool="aiming no flinch", status=V,
          why="C24 tf_player.cpp:9257, SDK :3419"),
        E("minigun_eatproj", "attack_projectiles", (1, 1), pool="attack projectiles", status=N, why="SDK only (:377,628)"),
        E("minigun_spunresist", "spunup_damage_resistance", (0.4, 0.9),
          text="%s1% damage resistance when below 50% health and spun up", fmt=INV, effect="positive", status=N,
          why="damage taken x v (SDK tf_gamerules.cpp:7269); pool 738 is a plain percentage (would read -60%)"),
    ],
    "sniperrifle": [
        E("sniper_charge+", "mult_sniper_charge_per_sec", (1.25, 4.0), pool="SRifle Charge rate increased", status=V,
          why="charge rate x v (C24 :647; SDK :643-648)"),
        E("sniper_charge-", "mult_sniper_charge_per_sec", (0.2, 0.8), pool="SRifle Charge rate decreased", status=V,
          why="as above; inverted v<1 reads 'X% slower'"),
        E("sniper_fullcharge+", "sniper_full_charge_damage_bonus", (1.1, 2.0), pool="sniper full charge damage bonus", status=V,
          why="full-charge damage x v (C24 :610; SDK :445-452)"),
        E("sniper_jumpzoom", "mod_sniper_zoom_while_jumping", (1, 1), text="Can zoom while airborne", effect="positive",
          status=V, why="C24 tf_weapon_sniperrifle.cpp:221,421"),
        E("sniper_noheadshot", "no_headshot", (1, 1), text="No headshots", effect="negative", status=V,
          why="C24 tf_weapon_sniperrifle.cpp:765-770"),
        E("sniper_onlyzoom", "sniper_only_fire_zoomed", (1, 1), pool="sniper only fire zoomed", status=N, why="SDK only (:711)"),
        E("sniper_nozoomcrit", "sniper_crit_no_scope", (1, 1), pool="sniper crit no scope", status=N, why="SDK only (:1038)"),
        E("sniper_pierce", "sniper_penetrate_players_when_charged", (1, 1), pool="sniper penetrate players when charged",
          status=N, why="SDK only (:763)"),
        E("sniper_jarate", "jarate_duration", (3, 8), pool="jarate duration", integer=True, status=N, why="SDK only (:1231)"),
    ],
    "hunting_revolver": [],          # its mechanic = stock attributes (can_headshot, ...); mult_zoom_fov semantics unknown
    "revolver": [
        E("revolver_headcrit", "set_weapon_mode", (1, 1), pool="revolver use hit locations", status=N,
          why="SDK revolver mode 1 (tf_weapon_revolver.h:49)"),
        E("revolver_lastshot", "last_shot_crits", (1, 1), text="The last shot in the clip is a critical hit", effect="positive",
          status=N, why="SDK only (tf_weapon_revolver.cpp:150)"),
    ],
    "doubleshotgun": [
        E("dbl_knock+", "weapon_enemy_knockback_mod", (1.5, 5.0), text="+%s1% knockback on targets", fmt=PCT, effect="positive",
          status=V, why="C24 tf_player.cpp:6118-6119; 5016 is hidden"),
        E("dbl_knock-", "weapon_enemy_knockback_mod", (0.1, 0.7), text="%s1% knockback on targets", fmt=PCT, effect="negative",
          status=V, why="as above"),
    ],
    # set_scattergun_has_knockback is a generic stat on every damage-dealing weapon since the
    # customslop_mechanics plugin (cfg mechanics_plugin): no longer the scattergun's signature
    "scattergun": [],
    "rescue": [
        E("rescue_pickup", "building_teleporting_pickup", (25, 150), pool="engineer building teleporting pickup", integer=True,
          status=V, classes={"Engineer"}, why="active-weapon ranged pickup (C24 tf_player_shared.cpp:6164-6219)"),
    ],
    "knife": [
        E("knife_cloakkill", "add_cloak_on_kill", (10, 100), pool="add cloak on kill", integer=True, status=V, classes={"Spy"},
          why="+N% cloak on kill (C24 tf_player.cpp:6474-6479)"),
        E("knife_sanguisuge", "sanguisuge", (1, 1), pool="sanguisuge", status=N, classes={"Spy"}, why="SDK knife only (:267-280)"),
        E("knife_disguise", "set_disguise_on_backstab", (1, 1), pool="disguise on backstab", status=N, classes={"Spy"},
          why="SDK knife only (:336-342)"),
    ] + MELEE_COMMON,
    "wrench": [
        E("wrench_construct+", "mult_construction_value", (1.25, 3.0), pool="Construction rate increased", status=V,
          classes={"Engineer"}, why="construction boost x v (C24 tf_weapon_wrench.cpp:211-232)"),
        E("wrench_construct-", "mult_construction_value", (0.2, 0.8), pool="Construction rate decreased", status=V,
          classes={"Engineer"}, why="as above; inverted v<1"),
        E("wrench_repair+", "mult_repair_value", (1.25, 3.0), pool="Repair rate increased", status=V, classes={"Engineer"},
          why="heal per hit 100 x v (C24 tf_obj.cpp:2595,2694-2714)"),
        E("wrench_repair-", "mult_repair_value", (0.2, 0.8), pool="Repair rate decreased", status=V, classes={"Engineer"},
          why="as above; inverted v<1"),
        E("wrench_upgrade-", "upgrade_rate_mod", (0.3, 0.9), pool="upgrade rate decrease", status=V, classes={"Engineer"},
          why="metal per upgrade hit x v (C24 tf_obj.cpp:2612-2615)"),
        E("wrench_bldhp+", "mult_engy_building_health", (1.25, 2.5), pool="engy building health bonus", status=V,
          classes={"Engineer"}, why="C24 tf_obj.cpp:985-995 (wearer)"),
        E("wrench_sentrydmg+", "mult_engy_sentry_damage", (1.2, 2.0), pool="engy sentry damage bonus", status=V,
          classes={"Engineer"}, why="C24 tf_obj_sentrygun.cpp:1437,1501"),
        E("wrench_sentryrate+", "mult_sentry_firerate", (0.4, 0.85), pool="engy sentry fire rate increased", status=V,
          classes={"Engineer"}, why="attack interval x v (C24 tf_obj_sentrygun.cpp:554); inverted v<1"),
        E("wrench_disprange+", "mult_dispenser_radius", (1.5, 3.0), pool="engy dispenser radius increased", status=V,
          classes={"Engineer"}, why="64 x v (C24 tf_obj_dispenser.cpp:519-524)"),
        E("wrench_sentrykill_metal", "metal_on_sentry_kill", (10, 100), pool="return metal on sentry kill", integer=True,
          status=V, classes={"Engineer"}, why="C24 tf_player.cpp:6388"),
        E("wrench_metal+", "mult_maxammo_metal", (1.25, 2.5), pool="maxammo metal increased", status=V, classes={"Engineer"},
          why="max metal 200 x v (C24 tf_player_shared.cpp:6697)"),
        E("wrench_metal-", "mult_maxammo_metal", (0.4, 0.8), pool="maxammo metal reduced", status=V, classes={"Engineer"},
          why="as above"),
    ] + MELEE_COMMON,
    "anchor": [
        E("anchor_air-", "mult_anchor_airborne_time", (0.2, 0.8), text="%s1% less air time needed to charge the anchor", fmt=INV,
          effect="positive", status=V, why="ANCHOR_TF2C_AIRBORNE_TIME x v (C24 tf_weapon_anchor.cpp:73-86); no pool definition"),
        E("anchor_air+", "mult_anchor_airborne_time", (1.25, 3.0), text="+%s1% more air time needed to charge the anchor",
          fmt=PCT, effect="negative", status=V, why="as above"),
    ] + MELEE_COMMON,
    "scythe": [
        E("scythe_afterburn_self", "mult_max_afterburn_duration_self", (0.3, 0.8), pool="mult max afterburn duration self",
          status=N, why="5205-only"),
    ] + MELEE_COMMON,
    "chains": list(MELEE_COMMON),
    "fists": list(MELEE_COMMON),
    "melee": list(MELEE_COMMON),
    "syringe": [],
    "shotgun": [],
    "hitscan": [],
}

# classes read on the PLAYER in the live (SDK-based) code: a stat of these classes on one item
# also changes the wearer's other weapons, so they are never deliberate "inert" jokes and never
# roll on an item of another weapon type (research: flame_* / mult_flame_size via the flame
# manager's attacker, the SDK medigun reading mult_medigun_uberchargerate on the owner)
WEARER_LEAK_RX = re.compile(r"^(flame_|mult_flame_size|mult_end_flame_size|mult_flame_life|redirected_flame|"
                            r"mult_medigun_uberchargerate|mult_medigun_healrate|healing_mastery|overheal_expert|"
                            r"mult_wpn_burntime)", re.I)
WEARER_LEAK_HOME = {"flame": r"flamethrower", "medigun": r"medigun|heallauncher", "burn": r"flamethrower|flaregun"}


def leaks(cls, item_class):
    """True when `cls` is read on the player live and this item is not that mechanic's weapon."""
    if not WEARER_LEAK_RX.search(cls or ""):
        return False
    c = cls.lower()
    home = WEARER_LEAK_HOME["flame"] if "flame" in c else WEARER_LEAK_HOME["burn"] if "burntime" in c \
        else WEARER_LEAK_HOME["medigun"]
    return not re.search(home, item_class or "", re.I)


# ---------------------------------------------------------------- verification state
_VERIFY = None


def verify_state():
    global _VERIFY
    if _VERIFY is None:
        try:
            _VERIFY = json.load(open(VERIFY))
        except (OSError, ValueError):
            _VERIFY = {}
    return _VERIFY


def status_of(e):
    """Table status, promoted / demoted by test-server evidence in analysis/signature_verify.json
    (entries[key].status = verified | needs_test | broken)."""
    r = verify_state().get("entries", {}).get(e["key"])
    if r and r.get("status") in (V, N, "broken"):
        return r["status"]
    return e["status"]


def cond_id(name):
    """5205 numeric condition id from the test-server ETFCond dump (None when not dumped yet)."""
    t = verify_state().get("conds") or {}
    return t.get(name)


def _resolve(value):
    """'{TF_COND_X} 4' -> '<id> 4' with the dumped 5205 table; None when an id is unknown."""
    if not isinstance(value, str) or "{" not in value:
        return value
    bad = []

    def sub(m):
        i = cond_id(m.group(1))
        if i is None:
            bad.append(m.group(1))
            return "?"
        return str(i)
    out = re.sub(r"\{([A-Z0-9_]+)\}", sub, value)
    return None if bad else out


def all_entries():
    seen = set()
    for kind, es in TABLE.items():
        for e in es:
            if id(e) not in seen:
                seen.add(id(e))
                yield kind, e


# ---------------------------------------------------------------- candidates and rolls
def candidates(item_class, classes, allow_untested=False, base=()):
    """Entries that may roll on this item for these wielding classes."""
    kind = KIND_OF(item_class)
    if not kind:
        return []
    base_cls = {b["cls"] for b in base}
    out = []
    for e in TABLE.get(kind, []):
        st = status_of(e)
        if st == "broken" or (st != V and not allow_untested):
            continue
        if e["req"] and not re.search(e["req"], item_class or "", re.I):
            continue
        if e["classes"] and not set(classes) <= e["classes"]:
            continue
        if e["needs_base"] and not e["needs_base"] <= base_cls:
            continue
        # the donor already sets this override / flag / additive class: that is its identity
        # (a multiplier stacks multiplicatively with the donor's own, so that one may roll)
        mult = e["cls"].startswith("mult_") or (not e["pool"] and e["fmt"] in (PCT, INV))
        if e["cls"] in base_cls and not mult:
            continue
        if e["variants"] and all(_resolve(v) is None for v, _ in e["variants"]):
            continue
        out.append(e)
    return out


def kind_classes(item_class):
    """Every attribute class a signature entry (any status) makes WORK on this item class: such a
    stat is never a deliberate "inert" joke here (a joke 'Max charge time decreased' on a Dynamite
    pack would really change it)."""
    return {e["cls"] for e in TABLE.get(KIND_OF(item_class), [])} | {c for e in TABLE.get(KIND_OF(item_class), [])
                                                                       for c, _, _ in e["extra"]}


def gk(e):
    return "sig:" + e["cls"]


def roll(e, rng):
    """(value, variant index or None). Uniform over the working range (log-uniform when it spans
    x4 or more, like attreffect.roll); variants uniformly."""
    import varietyrules as VR
    if e["variants"]:
        ok = [i for i, (v, _) in enumerate(e["variants"]) if _resolve(v) is not None]
        i = ok[rng.randrange(len(ok))]
        return _resolve(e["variants"][i][0]), i
    lo, hi = e["v"]
    if lo == hi:
        return lo, None
    if VR.wide(lo, hi):
        v = VR.log_uniform(rng, lo, hi)
    elif e["integer"]:
        return rng.randint(min(lo, hi), max(lo, hi)), None
    else:
        v = rng.uniform(min(lo, hi), max(lo, hi))
    if e["integer"]:
        return max(min(lo, hi), min(max(lo, hi), int(round(v)))), None
    if e["fmt"] == ADD:
        return round(v, 1), None          # seconds / units: the game prints one decimal
    return round(v, 2), None


def check(e, v):
    """Hard value guards from the research (never trust a range edit alone)."""
    c = e["cls"]
    if c == "add_uber_time":
        return isinstance(v, int) and 8 + v >= 1 and v != 0
    if c == "add_max_pipebombs":
        return isinstance(v, int) and 1 <= 8 + v <= 32
    if c in ("mult_medigun_overheal_decay", "effectbar_recharge_rate", "umbrella_recharge_rate",
             "mult_item_meter_charge_rate", "mult_airblast_refire_time"):
        return v > 0
    if c == "set_charge_type":
        return v in (1, 2, 4, 5)       # test server: 3 never deploys, 6 CRASHES the server on deploy
    if c == "bomblets_count_mod":
        return 0 < v <= 3
    if c in ("mod_charge_time", "mod_coilgun_explode_time"):
        return 1.5 + v > 0.1
    if c == "projectile_penetration":
        return v == 1
    if c == "fuse_mult":
        return v > 0
    return True


def pick(ctx, rng, item_class, classes, want, base, hist, free, damage):
    """Signature entries for one weapon: [(entry, value, variant)]; the caller turns them into
    attribute rows. damage-dealing kinds get 1..min(3, want-1), no-damage kinds most of `want`.
    free(cls) -> False when the class is taken / conflicts. Cooldown: prefer gimmick keys unused
    for VR.COOLDOWN['gimmick'] days, else the longest unused (never a dead end)."""
    import varietyrules as VR
    import attreffect
    allow = bool(ctx.cfg.get("signature_allow_untested"))
    cands = candidates(item_class, classes, allow, base)
    if not cands or want < 1:
        return []
    by = {}
    for e in cands:
        by.setdefault(gk(e), []).append(e)
    if KIND_OF(item_class) in NO_DAMAGE_KINDS or not damage:
        n = rng.randint((want + 2) // 2, want)
    else:
        n = rng.randint(1, max(1, min(3, want - 1)))
    age = (lambda k: hist.age("gimmick", k)) if hist is not None else (lambda k: 10 ** 6)
    keys = sorted(by)
    out = []
    while len(out) < n and keys:
        fresh = VR.cooldown_filter(keys, age, VR.COOLDOWN["gimmick"])
        k = fresh[rng.randrange(len(fresh))]
        keys.remove(k)
        mine = {x[0]["cls"] for x in out} | {c for x in out for c, _, _ in x[0]["extra"]}
        es = [e for e in by[k] if free(e["cls"]) and e["cls"] not in mine and not attreffect.conflicts(e["cls"], mine)]
        if not es:
            continue
        e = es[rng.randrange(len(es))]
        for _ in range(20):
            v, vi = roll(e, rng)
            if check(e, v):
                break
        else:
            continue
        out.append((e, v, vi))
    return out


def text_of(e, vi=None):
    if e["variants"]:
        return e["variants"][vi or 0][1]
    return e["text"]


def def_name(e, vi=None):
    return "customslop sig %s%s" % (e["key"], "" if vi is None else " %d" % vi)


def coverage():
    """{kind: (verified, needs_test)} over the whole table (statuses after promotion)."""
    out = {}
    for kind, es in TABLE.items():
        v = sum(1 for e in es if status_of(e) == V)
        out[kind] = (v, len(es) - v)
    return out


if __name__ == "__main__":
    for k, (v, n) in sorted(coverage().items()):
        print("%-18s verified %2d  needs_test %2d" % (k, v, n))
