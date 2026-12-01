"""Test-server evidence for the signature stats -> analysis/signature_verify.json (read by signature.py:
status_of() promotes / demotes table entries, cond_id() resolves '{TF_COND_X}' in string values).

Evidence = the isolated-test-server runs of tools/sigtest.py (2026-12-01):
  analysis/signature_probe_run1.json   probe run (medigun, stickies, rockets/flares, GL, bow, umbrella, lunchbox)
  analysis/signature_probe_lunch_umb.json  re-run of the umbrella (cooldown cleared per case) + lunchbox cases
  analysis/signature_crash.json        crash run (every entry at both ends of its range, bots fighting)
  analysis/etfcond_5205.json           Constants.ETFCond dump (TF_ names only; TF2C conds are not in it)
The verdicts below are written from those logs (quoted in 'evidence'); re-run sigtest.py and edit
PROBE when the game updates.

  python -I sigverify.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import signature as SIG  # noqa: E402

A = os.path.join(ROOT, "analysis")
V, N, B = "verified", "needs_test", "broken"

PROBE = {   # entry key -> (status, evidence)
    "medigun_charge_megaheal": (V, "set_charge_type 2: deploy gives the Medic cond 28 TF_COND_MEGAHEAL (Quick-Fix uber) - "
                                   "5205 kept the SDK index, not TF2C 2024's RADIAL_UBER"),
    "medigun_charge_bullet": (B, "set_charge_type 3: SecondaryAttack never deploys (m_bChargeRelease stays false) - "
                                 "the uber is lost; needs medigun mode 3 (Vaccinator), not rolled"),
    "medigun_charge_blast": (V, "set_charge_type 4: deploy gives cond 59 TF_COND_MEDIGUN_UBER_BLAST_RESIST"),
    "medigun_charge_fire": (V, "set_charge_type 5: deploy gives cond 60 TF_COND_MEDIGUN_UBER_FIRE_RESIST"),
    "sticky_landmine": (V, "mod_sticky_is_landmine: mine model w_minebomb, an enemy placed on it -> it exploded (hp 603->489)"),
    "sticky_nodet": (V, "mod_sticky_no_detonation: Alt-Fire left the stickybomb in place (control: detonated)"),
    "sticky_nostick": (V, "stickies_dont_stick: m_bTouched stays 0 and the bomb rolled ~300 u"),
    "sticky_proxy": (N, "mod_sticky_is_proxy: mine model, explodes on an enemy on top (603->485) - works, but the live "
                        "text says 'laser' and the laser was not observed"),
    "sticky_tripwire": (N, "mod_sticky_is_tripwire: mine model, explodes on an enemy on top - laser not observed"),
    "flare_lifetime": (V, "rocket_lifetime 0.3 on the flare gun: flare gone after <0.23 s, an enemy 110 u beside the burst "
                          "point took damage and got cond 22 TF_COND_BURNING (control flare: no damage)"),
    "rocket_lifetime": (N, "rocket_lifetime 0.3 on the rocket launcher: rocket removed early but the enemy beside the "
                           "burst point took NO damage (control rocket: 62 damage) - inconclusive / may only fizzle"),
    "gl_impact": (V, "set_detonate_mode 3: the pipe exploded on first ground contact (enemy 603->557, self 175->105); "
                     "control pipe still bouncing 0.5 s later"),
    "cyc_impact": (N, "set_detonate_mode 3 shown on the grenade launcher only (Cyclops inherits the pipe class: untested)"),
    "bow_firearrows": (V, "mod_set_fire_arrows: tf2c_projectile_arrow m_bArrowAlight = 1 (control 0)"),
    "umbrella_cooldown-": (V, "umbrella_recharge_rate 0.5: next boost 8 s after a boost (control 16 s) - cooldown x v"),
    "umbrella_cooldown+": (V, "same multiplier on the cooldown (0.5 -> 8 s measured; 2.0 case did not run: bot lookup)"),
    "umbrella_boost_speed": (V, "TF2C_COND_CIV_SPEED 1: the teammate got TF2C cond 137 instead of the default 143"),
    "umbrella_boost_heal": (V, "TF2C_COND_CIV_HEAL 1: the teammate got TF2C cond 145 instead of 143 (heal amount not measured)"),
    "umbrella_boost_damage_dur": (B, "TF2C_COND_CIV_DAMAGE 2: the boost did NOT fire at all (no cond, no cooldown)"),
    "umbrella_boost_enemy_tranq": (V, "add_civ_boost_enemies 1 + TF2C_COND_TRANQUILIZED 1: the ENEMY Heavy got TF2C cond 136"),
    "umbrella_boost_self": (B, "add_civ_boost_to_self 1: the boost did NOT fire at all - value format unknown"),
    "lunchbox_mode_choc": (V, "set_weapon_mode 1: max health 300 -> 350 after eating, heals in small bites"),
    "lunchbox_mode_steak": (V, "set_weapon_mode 2: no healing (100 HP stays 100), conds 19 TF_COND_ENERGY_BUFF + 41 "
                               "(melee-only lock) after eating"),
    "lunchbox_mode_ammo": (N, "set_weapon_mode 5: eats and heals like stock; the ammo refill was not measured"),
    "lunchbox_addcond_speed": (V, "lunchbox_addcond '32 4': cond 32 TF_COND_SPEED_BOOST on the eater; ids match ETFCond"),
    "lunchbox_addcond_minicrit": (N, "same mechanism as the speed variant (cond 16 TF_COND_OFFENSEBUFF id confirmed), not run"),
    "lunchbox_heal+": (V, "lunchbox_healing_scale 4: 100 -> 220 HP after ~2 s (control 130)"),
}
CLASS_NOTES = {
    "lunchbox": "every class eats a tf_weapon_lunchbox in 5205 (Engineer 100->125, Soldier 100->200, Heavy 100->220); "
                "the SDK's Heavy-only gate is not live - no eligibility restriction",
    "medigun": "a medigun on a Soldier deploys its uber (cond 5 TF_COND_INVULNERABLE) - no class gate",
    "umbrella": "a Soldier holding the umbrella boosts teammates (no class gate); the boost cooldown survives a "
                "respawn / a new umbrella (it is per player)",
    "set_charge_type 6": "deploying a medigun with set_charge_type 6 CRASHES the 5205 server (out-of-range "
                         "g_MedigunEffects index) - signature.check() only allows 1, 2, 4, 5",
}


def main():
    conds = json.load(open(os.path.join(A, "etfcond_5205.json"))) if os.path.exists(os.path.join(A, "etfcond_5205.json")) else {}
    crash = json.load(open(os.path.join(A, "signature_crash.json"))) if os.path.exists(os.path.join(A, "signature_crash.json")) else {}
    entries = {}
    keys = {e["key"] for _, e in SIG.all_entries()}
    for k, (st, ev) in PROBE.items():
        assert k in keys, k
        entries[k] = dict(status=st, evidence=ev, source="sigtest.py --mode probe")
    held = {}
    for c in crash.get("cases", []):
        if "defindex" in c:
            held.setdefault(c["key"], []).append(dict(value=c["value"], cls=c["cls"], held=c.get("held")))
    for k, cs in held.items():
        entries.setdefault(k, dict(status=None, evidence="", source=""))
        entries[k]["crash"] = dict(ok=bool(crash.get("ok")), cases=cs)
    out = dict(generated="sigverify.py", crash_run=dict(ok=crash.get("ok"), items=crash.get("items"),
                                                        held_ok=crash.get("held_ok"), never_held=crash.get("never_held"),
                                                        bad_lines=crash.get("bad_lines"), died=crash.get("died")),
               class_notes=CLASS_NOTES, conds=conds, entries=entries)
    # entries without a probe verdict keep the table status (status None is ignored by status_of)
    for k, e in entries.items():
        if e.get("status") is None:
            e.pop("status")
    json.dump(out, open(os.path.join(A, "signature_verify.json"), "w"), indent=1, default=str)
    SIG._VERIFY = None
    for k, (v, n) in sorted(SIG.coverage().items()):
        print("%-18s verified %2d  needs_test %2d" % (k, v, n))


if __name__ == "__main__":
    main()
