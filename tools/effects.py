"""Cosmetic EFFECTS layer (user 2026-12-02): "randomly attribute halloween spell effects (eg pumpkin bombs,
gourd grenades, exorcism, voices from below, horseman footsteps etc) or the unused quake rocket launcher
firing and explosion particles, or other randomized weapon particles etc where appropriate-ish."

An effect sits ON TOP of a weapon's rolled stats: it never counts toward the stat count (N_ATTR), never
touches balance, and shows a card / tooltip line only when the game itself has stock text for it (the
Halloween spells, "Imbued with an ancient power", "Unusual Effect: ..."). Two mechanisms:
  attr    a stock 5205 attribute definition (by its schema name), e.g. "SPELL: Halloween pumpkin explosions"
  visual  a key in the item's "visuals" block that TF2C 5205 reads per item (strings in the live
          server.dll + client.dll): trail_effect / explosion_effect (exact particle names), tracer_effect
          (base name; the game appends _<team>[_crit]), muzzle_flash (exact name)

Research (2026-12-02, analysis/effects_research_5205.json + tools/fxtest.py):
  * every attribute class below is compiled into the live 5205 server.dll and/or client.dll, and its read
    site is the TF2 2025 SDK code (source-sdk-2013) - TF2C 5205 = Valve's 2025 TF2 SDK + TF2C additions
  * every particle name is a particle system defined in a PCF listed in TF2C's own particles_manifest.txt
    (tf2c_assets_dir.vpk; TF2's pcfs are mounted from tf2_misc), i.e. every client has it loaded
  * the Halloween SPELL reads (pumpkin bombs, green fire, exorcism, footprints, voices) are gated in the
    game code by TF_IsHolidayActive(kHoliday_HalloweenOrFullMoon): they show during Halloween (10-01..11-08)
    and for ~3 days around each full moon, or always if the server sets tf_forced_holiday 2/9 (the live
    server_1.cfg has tf_forced_holiday 11 = April Fools). TF2 itself behaves the same way.
  * NOT possible: the unused Quake rocket launcher particles (rocket_trail_classic*, rocket_explosion_classic*)
    live in particles/classic_rocket_trail.pcf, which is in NO particles manifest (TF2's or TF2C's), so no
    client ever loads those systems; naming them in trail_effect/explosion_effect would draw nothing.
    Loading them would need a particles manifest per map (maps/<map>_particles.txt) - out of scope.
  * NOT used: killstreak sheens/killstreakers (sheen needs the AnimatedWeaponSheen proxy in the weapon's own
    VMTs - CustomSlop writes its own VMTs; killstreaker eye effects need 5+ kill streaks; unverifiable),
    "projectile particle name" / "fire particle *" (no attribute class compiled into 5205), set_attached_particle
    values other than TF2C's own 5 (TF2C's attribute_controlled_attached_particles list has 5 entries).

status:
  verified     loaded on the isolated 5205 test server on a matching stock weapon with bots fighting, no
               crash / error, plus server-side evidence where the server can see it (tools/fxtest.py)
  client_only  the server never reads it (client.dll only): crash-safe on the server by construction and
               tested to load; what it looks like needs a human in game (no game client may be launched)
  needs_test   not rolled unless config effects_allow_untested
The server does not validate particle names (a bogus explosion_effect / particle on melee hit loads and fires
without a console line), so particle names are checked offline against the manifest instead (check()).
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# ---------------------------------------------------------------- where an effect is appropriate
EXPLOSIVE = r"tf_weapon_rocketlauncher|grenadelauncher|pipebomblauncher|tf2c_weapon_cyclops"
ROCKET = r"tf_weapon_rocketlauncher"
TRAIL = r"tf_weapon_rocketlauncher|tf_weapon_flaregun"
FIRE = r"tf_weapon_flamethrower|tf_weapon_flaregun"
HITSCAN = (r"scattergun|tf_weapon_shotgun|tf_weapon_pistol|tf_weapon_smg|tf_weapon_revolver|sniperrifle|minigun|"
           r"doubleshotgun|aagun|hunting_revolver")
MUZZLE = HITSCAN + r"|" + EXPLOSIVE + r"|nailgun|syringegun|coilgun|tf2c_weapon_tranq"
MELEE = (r"tf_weapon_bat|tf_weapon_bottle|tf_weapon_fireaxe|tf_weapon_club|tf_weapon_knife|tf_weapon_fists|"
         r"tf_weapon_shovel|tf_weapon_wrench|tf_weapon_bonesaw|tf2c_weapon_umbrella|tf2c_weapon_scythe|"
         r"tf2c_weapon_anchor|tf2c_weapon_chains|tf2c_weapon_taser|^saxxy$")
KNIFE = r"^tf_weapon_knife$"
# weapons that never deal the killing blow themselves (kill effects key on the killing weapon)
NO_KILL = r"medigun|lunchbox|buff_item|tf_weapon_jar|heallauncher|spellbook|invis|builder|pda|sapper"
ANY = r"."

# ---------------------------------------------------------------- the table
# value list: (value, card text or None, weight). text None = the game shows no line for it.
# group: at most one effect per group on a weapon. side: who reads it (server / client / both).
EFFECTS = [
    # ---- Halloween spells (holiday-gated in the game code, see module doc)
    dict(key="pumpkin_bombs", kind="attr", name="SPELL: Halloween pumpkin explosions", req=EXPLOSIVE,
         values=[(1, "Pumpkin Bombs", 1)], group="explosion", side="both", holiday=True, weight=3,
         note="rockets/pipes/stickies explode as pumpkins ('gourd grenades'); rocket trail = halloween_rockettrail"),
    dict(key="halloween_fire", kind="attr", name="SPELL: Halloween green flames", req=FIRE,
         values=[(1, "Halloween Fire", 1)], group="fire", side="both", holiday=True, weight=3,
         note="flamethrower flame = flamethrower_halloween*; afterburn adds halloween_burningplayer_flyingbits"),
    dict(key="exorcism", kind="attr", name="SPELL: Halloween death ghosts", req=ANY, not_req=NO_KILL,
         values=[(1, "Exorcism", 1)], group="kill_fx", side="server", holiday=True, weight=2,
         note="a kill with this weapon spawns halloween_player_death(_blue) (server DispatchParticleEffect)"),
    dict(key="voices_from_below", kind="attr", name="SPELL: Halloween voice modulation", req=ANY,
         values=[(1, "Voices from Below", 1)], group="voice", side="client", holiday=True, weight=2,
         note="player-level: the wielder's voice lines are pitched down (client)"),
    dict(key="footprints", kind="attr", name="SPELL: set Halloween footstep type", req=ANY,
         values=[(2, "Headless Horseshoes", 4), (1, "Team Spirit Footprints", 2), (8421376, "Gangreen Footprints", 1),
                 (3100495, "Corpse Gray Footprints", 1), (5322826, "Violent Violet Footprints", 1),
                 (13595446, "Rotten Orange Footprints", 1), (8208497, "Bruised Purple Footprints", 1)],
         group="footsteps_fx", side="client", holiday=True, weight=2,
         note="player-level: halloween_boss_foot_impact(_customcolor) footprints (client)"),
    # ---- kill / ragdoll effects (always on)
    dict(key="gold_ragdoll", kind="attr", name="turn to gold", req=ANY, not_req=NO_KILL,
         values=[(1, "Imbued with an ancient power", 1)], group="ragdoll", side="server", weight=2,
         note="victims turn to gold statues (tf_ragdoll m_bGoldRagdoll) + australium death flag"),
    dict(key="ash_ragdoll", kind="attr", name="ragdolls become ash", req=ANY, not_req=NO_KILL,
         values=[(1, None, 1)], group="ragdoll", side="server", weight=1,
         note="victims burn away to ash (tf_ragdoll m_bBecomeAsh); no stock text"),
    dict(key="plasma_ragdoll", kind="attr", name="ragdolls plasma effect", req=ANY, not_req=NO_KILL,
         values=[(1, None, 1)], group="ragdoll", side="server", weight=1,
         note="victims dissolve like Cow Mangler kills (ragdoll custom damage = plasma); no stock text"),
    dict(key="ice_backstab", kind="attr", name="freeze backstab victim", req=KNIFE,
         values=[(1, "Backstab turns victim to ice", 1)], group="ragdoll", side="server", weight=4,
         note="Spy-cicle ice statue on backstab kills (tf_ragdoll m_bIceRagdoll)"),
    dict(key="bombinomicon", kind="attr", name="bombinomicon effect on death", req=ANY,
         values=[(1, "Explode spectacularly on death", 1)], group="death_fx", side="client", weight=1,
         note="player-level: the wielder explodes (bombinomicon particles) when they die (client)"),
    # ---- footsteps (always on)
    dict(key="jingle", kind="attr", name="add jingle to footsteps", req=ANY,
         values=[(1, "Jingle all the way", 1)], group="footsteps_snd", side="both", weight=2,
         note="player-level: sleigh bells (xmas.jingle) on every footstep"),
    dict(key="footstep_set", kind="attr", name="override footstep sound set", req=ANY,
         values=[(1, None, 1), (8, None, 1), (9, None, 1)], group="footsteps_snd", side="both", weight=1,
         note="player-level: soccer cleats (1) / treasure chest (8) / octopus (9) footstep sounds; no stock text. "
              "MvM giant + sentry buster steps (2-7) left out: loud, misleading"),
    # ---- weapon particles
    dict(key="unusual", kind="attr", name="attach particle effect", req=ANY,
         values=[(2, "Unusual Effect: Flying Bits", 1), (4, "Unusual Effect: Community Sparkle", 2)],
         group="unusual", side="client", weight=2,
         note="TF2C's attribute_controlled_attached_particles: 2 burningplayer_flyingbits, 4 community_sparkle "
              "(drawn in the viewmodel too); 1 (whole-player fire) / 3 (one-shot burst) / 5 (hat halo) left out"),
    dict(key="melee_hit_particle", kind="attr", name="particle on melee hit", req=MELEE,
         values=[(p, None, 1) for p in ("spell_batball_impact_red", "spell_batball_impact_blue", "chicken_feather_explosion",
                                        "drg_cow_explosioncore_normal", "drg_bison_impact", "drg_pomson_impact",
                                        "drg_manmelter_impact", "halloween_explosion", "electrocuted_red",
                                        "hammer_bell_ring_shockwave", "ghost_appearation", "impact_metal")],
         group="hit_fx", side="both", weight=3, string=True,
         note="TF2C attribute: client particle at the melee impact point (stock: Fishwhacker impact_wood)"),
    dict(key="always_tracer", kind="attr", name="always draw tracer", req=HITSCAN,
         values=[(1, None, 1)], group="tracer_freq", side="both", weight=1,
         note="TF2C attribute: every bullet draws its tracer; no stock text"),
    dict(key="trail", kind="visual", vkey="trail_effect", req=TRAIL,
         values=[(p, None, 1) for p in ("halloween_rockettrail", "drg_cow_rockettrail_normal", "drg_cow_rockettrail_normal_blue",
                                        "drg_cow_rockettrail_charged", "rockettrail_airstrike", "pyrovision_rockettrail",
                                        "eyeboss_projectile", "spell_fireball_small_trail_red",
                                        "spell_fireball_small_trail_blue", "spell_batball_trail_red")],
         group="trail", side="client", weight=3,
         note="visuals trail_effect: projectile trail particle (exact name) for rockets / flares"),
    dict(key="explosion", kind="visual", vkey="explosion_effect", req=EXPLOSIVE,
         values=[(p, None, 1) for p in ("halloween_explosion", "drg_cow_explosioncore_normal", "drg_cow_explosioncore_charged",
                                        "drg_cow_explosioncore_normal_blue", "ExplosionCore_MidAir", "chicken_feather_explosion",
                                        "eotl_pyro_pool_explosion", "bl_killtaunt_explosion", "hightower_explosion",
                                        "mvm_loot_explosion", "drg_bison_impact", "cinefx_goldrush")],
         group="explosion", side="both", weight=3,
         note="visuals explosion_effect: explosion particle (exact name; the server precaches it)"),
    dict(key="tracer", kind="visual", vkey="tracer_effect", req=HITSCAN,
         values=[(p, None, 1) for p in ("bullet_bignasty_tracer01", "aagun_tracer_parent", "tracer_sniper_rifle_parent",
                                        "tranq_tracer_teamcolor", "bullet_hunting_revolver_tracer01",
                                        "bullet_scattergun_tracer01", "bullet_shotgun_tracer01", "bullet_pistol_tracer01")],
         group="tracer", side="both", weight=2,
         note="visuals tracer_effect: base name, the game appends _red/_blue/_green/_yellow and _crit; every listed "
              "base has all 8 variants in the manifest"),
    dict(key="muzzle", kind="visual", vkey="muzzle_flash", req=MUZZLE,
         values=[(p, None, 1) for p in ("muzzle_bignasty", "muzzle_raygun_red", "muzzle_tranq", "muzzle_super_shotgun",
                                        "muzzle_scattergun", "muzzle_minigun", "muzzle_sniperrifle", "drg_bison_muzzleflash",
                                        "drg_cowmangler_muzzleflash_normal", "drg_pomson_muzzleflash",
                                        "drg_manmelter_muzzleflash", "dxhr_sniper_muzzleflash", "muzzle_aagun_parent",
                                        "muzzle_grenadelauncher", "muzzle_nader")],
         group="muzzle", side="client", weight=2,
         note="visuals muzzle_flash: muzzle flash particle (exact name)"),
]
BY_KEY = {e["key"]: e for e in EFFECTS}
ATTR_NAMES = {e["name"].lower() for e in EFFECTS if e["kind"] == "attr"}
VISUAL_KEYS = {e["vkey"] for e in EFFECTS if e["kind"] == "visual"}

# test evidence (tools/fxtest.py -> analysis/effects_verify.json overrides these defaults)
STATUS = {k: "needs_test" for k in BY_KEY}
VERIFY_PATH = os.path.join(ROOT, "analysis", "effects_verify.json")


_VERIFIED = None


def status_of(key):
    global _VERIFIED
    if _VERIFIED is None:
        try:
            import json
            _VERIFIED = json.load(open(VERIFY_PATH)).get("status", {})
        except (OSError, ValueError):
            _VERIFIED = {}
    return _VERIFIED.get(key, STATUS.get(key, "needs_test"))


def is_effect_attr(name):
    return (name or "").lower() in ATTR_NAMES


def allowed(e, item_class, cfg=None):
    cfg = cfg or {}
    ic = item_class or ""
    if not re.search(e["req"], ic):
        return False
    if e.get("not_req") and re.search(e["not_req"], ic):
        return False
    st = status_of(e["key"])
    if st == "needs_test" and not cfg.get("effects_allow_untested"):
        return False
    if st == "client_only" and not cfg.get("effects_allow_client_only", True):
        return False
    if e.get("holiday") and not cfg.get("effects_allow_holiday", True):
        return False
    if e["key"] in (cfg.get("effects_disabled") or ()):
        return False
    return True


def _wpick(rng, items, w):
    tot = sum(w)
    x = rng.random() * tot
    for it, wi in zip(items, w):
        x -= wi
        if x <= 0:
            return it
    return items[-1]


def roll(cfg, rng, item_class, hist=None, existing=()):
    """-> dict(attrs=[attr dicts for pipeline], visuals={vkey: value}, effects=[summary rows], lines=[(text, role)]).

    existing: attribute definition names / classes already on the weapon (an effect never doubles one)."""
    out = dict(attrs=[], visuals={}, effects=[], lines=[])
    if not cfg.get("effects_enabled", True) or rng.random() >= float(cfg.get("effects_chance", 0.3)):
        return out
    import varietyrules as VR
    nmax = int(cfg.get("effects_max", 2))
    cd = int(cfg.get("effects_cooldown_days", 7))
    second = float(cfg.get("effects_second_chance", 0.25))
    taken_groups, taken_attr = set(), {(a or "").lower() for a in existing}
    for n in range(nmax):
        if n and rng.random() >= second:
            break
        cands = [e for e in EFFECTS if allowed(e, item_class, cfg) and e["group"] not in taken_groups
                 and (e["kind"] != "attr" or not {e["name"].lower(), _cls_of(e).lower()} & taken_attr)]
        if not cands:
            break
        if hist is not None:
            cands = VR.cooldown_filter(cands, lambda e: hist.age("effect", e["key"]), cd)
        e = _wpick(rng, cands, [float(e.get("weight", 1)) for e in cands])
        v, text, _ = _wpick(rng, e["values"], [w for _, _, w in e["values"]])
        taken_groups.add(e["group"])
        if hist is not None:
            hist.add("effect", e["key"])
        row = dict(key=e["key"], kind=e["kind"], value=v, text=text, status=status_of(e["key"]), side=e["side"],
                   holiday=bool(e.get("holiday")))
        if e["kind"] == "attr":
            taken_attr |= {e["name"].lower(), _cls_of(e).lower()}
            row["name"] = e["name"]
            out["attrs"].append(dict(name=e["name"], cls=_cls_of(e), value=v, disposition="effect", mvm=False,
                                     hidden=text is None, read=True, base_def=e["name"], effect=e["key"],
                                     gimmick="fx:" + e["key"], group="effect", joke=False, fx_text=text))
        else:
            row["vkey"] = e["vkey"]
            out["visuals"][e["vkey"]] = v
        if text:
            out["lines"].append((text, "neutral" if text.startswith("Unusual") else "positive"))
        out["effects"].append(row)
    return out


CLS = {"SPELL: Halloween pumpkin explosions": "halloween_pumpkin_explosions",
       "SPELL: Halloween green flames": "halloween_green_flames",
       "SPELL: Halloween death ghosts": "halloween_death_ghosts",
       "SPELL: Halloween voice modulation": "halloween_voice_modulation",
       "SPELL: set Halloween footstep type": "halloween_footstep_type",
       "turn to gold": "set_turn_to_gold", "ragdolls become ash": "ragdolls_become_ash",
       "ragdolls plasma effect": "ragdolls_plasma_effect", "freeze backstab victim": "freeze_backstab_victim",
       "bombinomicon effect on death": "bombinomicon_effect_on_death",
       "add jingle to footsteps": "add_jingle_to_footsteps",
       "override footstep sound set": "override_footstep_sound_set",
       "attach particle effect": "set_attached_particle", "particle on melee hit": "particle_on_melee_hit",
       "always draw tracer": "mod_always_draw_tracer_effect"}


def _cls_of(e):
    return CLS[e["name"]]


# ---------------------------------------------------------------- offline checks
def check(ctx=None):
    """Offline table check against the live install: every attribute definition exists in the 5205 schema with
    the expected attribute_class, every particle value is defined in a manifest PCF. -> list of problems."""
    import json
    probs = []
    pj = os.path.join(ROOT, "analysis", "effects_particles_5205.json")
    parts = set(x.lower() for x in json.load(open(pj))["manifest_systems"]) if os.path.exists(pj) else None
    if ctx is not None:
        info, _ = ctx._attr_info()
    for e in EFFECTS:
        if e["kind"] == "attr" and ctx is not None:
            i = info.get(e["name"].lower())
            if not i:
                probs.append("%s: no schema definition %r" % (e["key"], e["name"]))
            elif i["cls"] != _cls_of(e):
                probs.append("%s: class %s != %s" % (e["key"], i["cls"], _cls_of(e)))
            elif e.get("string") and not i["string"]:
                probs.append("%s: %r is not a string attribute" % (e["key"], e["name"]))
        if parts is None:
            continue
        if e["key"] in ("melee_hit_particle", "trail", "explosion", "muzzle"):
            for v, _, _ in e["values"]:
                if v.lower() not in parts:
                    probs.append("%s: particle %s not in a manifest pcf" % (e["key"], v))
        if e["key"] == "tracer":
            for v, _, _ in e["values"]:
                for t in ("red", "blue", "green", "yellow"):
                    for c in ("", "_crit"):
                        if ("%s_%s%s" % (v, t, c)).lower() not in parts:
                            probs.append("tracer: %s_%s%s missing" % (v, t, c))
    return probs
