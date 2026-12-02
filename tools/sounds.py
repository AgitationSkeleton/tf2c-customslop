"""Random weapon sounds for CustomSlop, from game content every TF2C client already has.

Content (TF2C 5205 gameinfo.txt search paths; nothing has to be downloaded): TF2C's own
vpks/tf2c_assets + mb2_shared_content, then TF2's tf2_sound_vo_english + tf2_sound_misc, then
HL2's hl2_sound_vo_english + hl2_sound_misc (tf2_misc / hl2_misc / platform_misc / mb2_tf_content /
tf2c_overrides carry no sound/ files). A path present in several VPKs is indexed once, from the
first one in gameinfo order (the copy the client actually plays). Loose server files and
custom/ VPKs are NOT indexed: clients do not have them.

Both .wav and .mp3 are indexed. Source soundscripts play .mp3 waves (TF2C's own
scripts/game_sounds_vo.txt plays ~7300 TF2 class VO lines as vo/*.mp3), so the 12.7k TF2 class
voice lines (mp3 only) are usable.

index()  -> analysis/sound_index.json rows: path, src (tf2c/tf2/hl2), cat, role, fmt, bytes, vpk
  cat:  voice  = */vo/* and HL2 npc/ (class VO, announcer, HL2 citizens/Combine, TF2C VO)
        weapon = sound/weapons/* (and items/ paths naming weapons)
        other  = everything else (impacts, physics, items, player, misc, ui, ambient one-shots)
        None   = excluded: music/, ui/gamestartup*, misc/your_team*, ambient/music
  role (weapon sounds only; first matching rule on the lower-case path with trailing digits stripped,
        see ROLE_RULES): loop, misc, empty, reload, deploy, hit_world, hit_flesh, swing, projectile,
        explode, charge, shot, misc (no rule matched)

pick(rng, role) -> a validated wave for a CustomSlop sound role, or None:
  * with probability cfg sound_role_match (default 0.65) a WEAPON sound whose role matches the
    CustomSlop role (ROLE_MATCH: single_shot/burst -> shot, reload -> reload, empty -> empty,
    deploy -> deploy, melee_miss -> swing, melee_hit -> hit_flesh, melee_hit_world -> hit_world);
  * otherwise a "dip": a category drawn by cfg sound_dip_weights (default voice 0.40, other 0.35,
    weapon 0.25), and within weapon only sounds whose role does NOT match (off-role weapon sounds).
  * a branch whose candidates all fail falls back to the other branch.
Checks (wav_check / mp3_check, both): local blacklist, length 0.05 s .. role maximum
(ROLE_MAX_SECONDS), no loops (wav smpl loops / cue points), loudness: reject peak at full scale on
> 0.5% of samples or RMS above -10 dBFS (earrape-prone). mp3 also: every byte must be valid
MPEG layer III frames (ID3 tags allowed), one sample rate of 44.1/22.05/11.025 kHz, and the file
must decode (PyAV) for the loudness check; without PyAV mp3 is rejected (old behaviour).
Soundscripts are written as customslop.<defindex>.<role> into custom_level_sounds.txt.
"""
import io
import json
import math
import os
import re
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import vfs as VFS  # noqa: E402

# gameinfo.txt order (first hit wins). TF2/HL2 content comes from the TF2 client install: same files
# every client mounts via DependsOnAppID 440 (the dedicated server ships the same sound VPKs).
SOURCES = [
    ("tf2c", VFS.TF2C + r"\vpks\tf2c_assets_dir.vpk"),
    ("tf2c", VFS.TF2C + r"\vpks\mb2_shared_content_dir.vpk"),
    ("tf2", VFS.TF2_CLIENT + r"\tf\tf2_sound_vo_english_dir.vpk"),
    ("tf2", VFS.TF2_CLIENT + r"\tf\tf2_sound_misc_dir.vpk"),
    ("hl2", VFS.TF2_CLIENT + r"\hl2\hl2_sound_vo_english_dir.vpk"),
    ("hl2", VFS.TF2_CLIENT + r"\hl2\hl2_sound_misc_dir.vpk"),
]
INDEX = os.path.join(ROOT, "analysis", "sound_index.json")
BLACKLIST = os.path.join(ROOT, "config", "sound_blacklist.local.txt")
CONFIG = os.path.join(ROOT, "config", "customslop.json")
ROLE_MAX_SECONDS = {"single_shot": 2.5, "burst": 2.5, "empty": 1.5, "reload": 4.0, "deploy": 2.0,
                    "melee_miss": 1.5, "melee_hit": 2.0, "melee_hit_world": 2.0}
# CustomSlop sound role -> weapon-sound roles that count as "matching"
ROLE_MATCH = {"single_shot": ("shot",), "burst": ("shot",), "reload": ("reload",), "empty": ("empty",),
              "deploy": ("deploy",), "melee_miss": ("swing",), "melee_hit": ("hit_flesh",),
              "melee_hit_world": ("hit_world",)}
DEFAULT_ROLE_MATCH = 0.65
DEFAULT_DIP_WEIGHTS = {"voice": 0.40, "other": 0.35, "weapon": 0.25}

# Weapon-sound role rules: first match wins, tested on the path below sound/ (lower case, extension
# a trailing _crit and trailing digits/underscores stripped, e.g. "weapons/cbar_hit1.wav" -> "weapons/cbar_hit").
ROLE_RULES = [
    ("loop", r"loop|_lp$|_lp_|idle|hum$"),
    # not a weapon action: idle fidgets, heal beams, buildings, vehicles, creature noises, distant tails
    ("misc", r"_end$|pilot|inspect|growl|grunt|slosh|scream|bumper_car|healing/|heal|medigun|dispenser|"
             r"teleporter|sentry_(move|scan|spot|upgrading|damage|finish|wire|shaft_laser)|sapper|buff_banner|"
             r"battalions|radar|beacon|recon_ping|mirv_(beep|fuse|disarm)|proxy_(beep|hook)|tick$"),
    ("empty", r"empty|dry_?fire|no_?fire|no_?ammo|no_target|not_ready|_dud$"),
    ("reload", r"reload|clip_?in|clip_?out|shells?_(in|out)$|shells_inserts|_cock|cock_(back|forward)|"
               r"bolt_?(back|forward|load)|drum_(open|close|load|start|stop)|cylinder|load_dart|"
               r"tube_(open|close)|twinbarrel|lever_(back|forward)|pump_action|slide_?(back|forward)|"
               r"poapri_(open|close)|_eject|shotgun_shell"),
    ("deploy", r"draw|deploy|equip|holster|knife_open|pickup|switch_|_on$|zoom_?in|zoom_?out|_ready$"),
    ("hit_world", r"hit_build|hit_?world|hitworld|impact_world|_world$|impact_(concrete|metal|wood|object|hard|soft)|"
                  r"rics/ric$|_ric$|crowbar_impact|stunstick_impact|cbar_hit$|impact_default|anchor_impact$"),
    ("hit_flesh", r"hit_?flesh|hitbod|fleshhit|impact_flesh|bckstb|slice|critdonk|punch|frying_pan|"
                  r"(^|[/_])hit($|_)|impact_(?!sentry)|_impact$|skewer|_smash$|tranq_hit"),
    ("swing", r"swing|(?<!near)miss$|_miss_|woosh|swoosh|whoosh|chekhov_swing|eviction_notice_?$|_slap_swing"),
    ("projectile", r"nearmiss|whistle|bolt_fly|projectile|incomming|bounce|fizzle|flyby|ropeshoot|rocket$"),
    ("shot", r"charged?_sho|shoot_charged|bomblauncher_shoot"),     # charged / sticky shots, not charge-up
    ("explode", r"explo|(^|[/_])det($|_)|detonat|boom|bomb(?!launcher)|underwater_explode|_break"),
    ("charge", r"wind_?(up|down)|spin|charg|pull|power_(up|down)|pressure_build|crit_enabled"),
    ("shot", r"shoot|shot|fire|scatter|gatling|letranger|ambassador|diamond_back|reserve_shooter|"
             r"enforcer_revolver|bazaar_bargain|syringe_overdose|backshot|doom_|(^|[/_])throw$|grenade_launcher$|railgun_single|"
             r"pipe_bomb|airblast|stinger|holy_mackerel|hks$|jar_single|launch"),
]
_ROLE_RX = [(r, re.compile(x)) for r, x in ROLE_RULES]


def category(path):
    p = path.lower()
    if p.startswith(("sound/music/", "sound/ui/gamestartup", "sound/misc/your_team", "sound/ambient/music")):
        return None
    if "/vo/" in p or p.startswith(("sound/vo/", "sound/npc/")):
        return "voice"
    if p.startswith(("sound/weapons/", "sound/items/", "sound/physics/impact")) and "weapons" in p:
        return "weapon"
    if p.startswith("sound/weapons/"):
        return "weapon"
    return "other"


def weapon_role(path):
    s = path.lower().replace("\\", "/")
    s = s[len("sound/"):] if s.startswith("sound/") else s
    s = re.sub(r"\.(wav|mp3)$", "", s)
    s = re.sub(r"[0-9_]+$", "", s)
    s = re.sub(r"[0-9_]+$", "", re.sub(r"_?crit$", "", s))
    for r, rx in _ROLE_RX:
        if rx.search(s):
            return r
    return "misc"


def index():
    rows, seen = [], set()
    for src, p in SOURCES:
        if not os.path.exists(p):
            continue
        v = VFS.VPK(p)
        for path, (arc, off, ln, pd) in v.ents.items():
            if not (path.startswith("sound/") and path.endswith((".wav", ".mp3"))) or path in seen:
                continue
            c = category(path)
            if c:
                seen.add(path)
                rows.append(dict(path=path, src=src, cat=c, role=weapon_role(path) if c == "weapon" else None,
                                 fmt=path[-3:], bytes=ln + len(pd), vpk=p))
    json.dump(rows, open(INDEX, "w"))
    return rows


def _loudness(a, info):
    """a: float samples in [-1, 1]. Same rule for wav and mp3."""
    if not len(a):
        return True, info
    clip = float(np.mean(np.abs(a) > 0.995))
    rms = 20 * math.log10(float(np.sqrt(np.mean(a * a))) + 1e-9)
    info.update(clip=round(clip, 4), rms_db=round(rms, 1))
    if clip > 0.005 or rms > -10:
        return False, "too loud (clip %.3f, rms %.1f dB)" % (clip, rms)
    return True, info


def wav_check(data, role):
    """-> (ok, info). Parses RIFF chunks: fmt, data, smpl (loops), cue."""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return False, "not RIFF/WAVE"
    o, fmt, pcm, loops, cue = 12, None, None, 0, False
    while o + 8 <= len(data):
        cid, sz = data[o:o + 4], struct.unpack_from("<I", data, o + 4)[0]
        body = data[o + 8:o + 8 + sz]
        if cid == b"fmt ":
            fmt = struct.unpack_from("<HHIIHH", body, 0)
        elif cid == b"data":
            pcm = body
        elif cid == b"smpl" and len(body) >= 36:
            loops = struct.unpack_from("<I", body, 28)[0]
        elif cid == b"cue ":
            cue = True
        o += 8 + sz + (sz & 1)
    if not fmt or pcm is None:
        return False, "no fmt/data"
    tag, ch, rate, brate, align, bits = fmt
    if tag not in (1, 2) or rate <= 0 or brate <= 0:
        return False, "format %d" % tag
    secs = len(pcm) / brate
    if loops or cue:
        return False, "looping wave"
    if secs > ROLE_MAX_SECONDS.get(role, 3.0) or secs < 0.05:
        return False, "length %.2fs" % secs
    info = dict(seconds=round(secs, 2), rate=rate, bits=bits, channels=ch)
    if tag == 1 and bits == 16:
        a = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        return _loudness(a, info)
    elif tag == 1 and bits == 8:
        a = (np.frombuffer(pcm, dtype=np.uint8).astype(np.float32) - 128) / 128
        rms = 20 * math.log10(float(np.sqrt(np.mean(a * a))) + 1e-9) if len(a) else -99
        info.update(rms_db=round(rms, 1))
        if rms > -10:
            return False, "too loud"
    return True, info


_MP3_KBPS = {1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],      # MPEG-1 layer III
             2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]}          # MPEG-2/2.5 layer III
_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
MP3_OK_RATES = (44100, 22050, 11025)


def mp3_frames(data):
    """Walk MPEG audio frames. -> (ok, info|reason): seconds, rate, channels, frames."""
    o, end = 0, len(data)
    if data[:3] == b"ID3" and len(data) >= 10:
        o = 10 + ((data[6] & 0x7f) << 21 | (data[7] & 0x7f) << 14 | (data[8] & 0x7f) << 7 | (data[9] & 0x7f))
    if end >= 128 and data[end - 128:end - 125] == b"TAG":
        end -= 128
    frames, samples, rate0, ch0 = 0, 0, None, None
    while o + 4 <= end:
        h = struct.unpack_from(">I", data, o)[0]
        if (h >> 21) & 0x7ff != 0x7ff:
            break
        ver, layer, bi, si, pad, mode = (h >> 19) & 3, (h >> 17) & 3, (h >> 12) & 15, (h >> 10) & 3, (h >> 9) & 1, (h >> 6) & 3
        if ver == 1 or layer != 1 or bi in (0, 15) or si == 3:       # reserved version, not layer III, free/bad
            return False, "bad mp3 frame at %d" % o
        rate = _MP3_RATES[ver][si]
        kbps = _MP3_KBPS[1 if ver == 3 else 2][bi]
        spf = 1152 if ver == 3 else 576
        flen = (spf // 8) * kbps * 1000 // rate + pad
        if rate0 is None:
            rate0, ch0 = rate, (1 if mode == 3 else 2)
        elif rate != rate0:
            return False, "mp3 sample rate changes"
        frames += 1
        samples += spf
        o += flen
    if not frames:
        return False, "no mp3 frames"
    if end - o > 1024 or o > end + 4:          # junk tail (or a truncated last frame beyond the data)
        return False, "mp3 junk/truncated (%d bytes)" % (end - o)
    return True, dict(seconds=samples / rate0, rate=rate0, channels=ch0, frames=frames)


def mp3_check(data, role):
    """-> (ok, info). Frame walk (validity, length) + PyAV decode (loudness)."""
    ok, fi = mp3_frames(data)
    if not ok:
        return False, fi
    if fi["rate"] not in MP3_OK_RATES:
        return False, "mp3 rate %d" % fi["rate"]
    secs = fi["seconds"]
    if secs > ROLE_MAX_SECONDS.get(role, 3.0) or secs < 0.05:
        return False, "length %.2fs" % secs
    try:
        import av
    except ImportError:
        return False, "mp3 without decoder"
    try:
        with av.open(io.BytesIO(data), format="mp3") as f:
            parts = [fr.to_ndarray().astype(np.float32).ravel() for fr in f.decode(audio=0)]
    except Exception as e:  # noqa: BLE001 - any decode failure = unusable
        return False, "mp3 decode: %s" % type(e).__name__
    a = np.concatenate(parts) if parts else np.zeros(0, np.float32)
    if not len(a):
        return False, "mp3 decodes empty"
    info = dict(seconds=round(secs, 2), rate=fi["rate"], bits=16, channels=fi["channels"], fmt="mp3")
    return _loudness(a, info)


def check(data, path, role):
    return mp3_check(data, role) if path.lower().endswith(".mp3") else wav_check(data, role)


def load_cfg():
    try:
        return json.load(open(CONFIG, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


class Picker:
    def __init__(self, cfg=None):
        cfg = load_cfg() if cfg is None else cfg
        self.p_match = float(cfg.get("sound_role_match", DEFAULT_ROLE_MATCH))
        self.dip_w = dict(cfg.get("sound_dip_weights") or DEFAULT_DIP_WEIGHTS)
        rows = json.load(open(INDEX)) if os.path.exists(INDEX) else index()
        if rows and "role" not in rows[0]:                     # old index (no roles): classify now
            for r in rows:
                r["role"] = weapon_role(r["path"]) if r["cat"] == "weapon" else None
        self.by = {}
        self.by_role = {}
        for r in rows:
            self.by.setdefault(r["cat"], []).append(r)
            if r["cat"] == "weapon":
                self.by_role.setdefault(r["role"], []).append(r)
        self.vpks = {}
        self.rejected = []
        # Optional local-only blacklist (one wave path per line, '#' comments), never committed: an
        # operator's own "never pick this sound again" list (config/sound_blacklist.local.txt is gitignored).
        self.blacklist = set()
        if os.path.exists(BLACKLIST):
            for ln in open(BLACKLIST, encoding="utf-8"):
                ln = ln.split("#", 1)[0].strip().lower().replace("\\", "/")
                if ln:
                    self.blacklist.add(ln[len("sound/"):] if ln.startswith("sound/") else ln)

    def _read(self, r):
        v = self.vpks.get(r["vpk"]) or self.vpks.setdefault(r["vpk"], VFS.VPK(r["vpk"]))
        return v.read(r["path"])

    def _try(self, rng, pool, role, tries):
        for _ in range(tries):
            if not pool:
                return None
            r = rng.choice(pool)
            if r["path"][len("sound/"):].lower() in self.blacklist:
                continue
            data = self._read(r)
            if data is None:
                continue
            ok, info = check(data, r["path"], role)
            if ok:
                return r, info
            self.rejected.append((r["path"], info))
        return None

    def _dip_pool(self, rng, match):
        cats = [c for c in self.dip_w if self.dip_w[c] > 0]
        cat = rng.choices(cats, weights=[self.dip_w[c] for c in cats])[0]
        pool = self.by.get(cat) or []
        if cat == "weapon":
            pool = [r for r in pool if r["role"] not in match]
        return pool

    def pick(self, rng, role, tries=40):
        match = ROLE_MATCH.get(role, ())
        matched = [r for m in match for r in self.by_role.get(m, [])]
        want_match = bool(matched) and rng.random() < self.p_match
        order = [True, False] if want_match else [False, True]
        for is_match in order:
            for _ in range(4):                       # dips redraw their category a few times
                pool = matched if is_match else self._dip_pool(rng, match)
                got = self._try(rng, pool, role, tries if is_match else max(20, tries // 2))
                if got:
                    r, info = got
                    return dict(info, wave=r["path"][len("sound/"):], src=r["src"], cat=r["cat"],
                                srole=r.get("role"), match=is_match)
                if is_match:
                    break
        return None


def soundscript(name, pick, role):
    chan = "CHAN_WEAPON" if role in ("single_shot", "burst", "empty") else "CHAN_STATIC" if role == "reload" else "CHAN_ITEM"
    return ('"%s"\n{\n\t"channel"\t"%s"\n\t"volume"\t"0.85"\n\t"soundlevel"\t"SNDLVL_80dB"\n\t"pitch"\t"PITCH_NORM"\n'
            '\t"wave"\t")%s"\n}\n' % (name, chan, pick["wave"]))


if __name__ == "__main__":
    rows = index()
    import collections
    print(len(rows), collections.Counter((r["src"], r["cat"]) for r in rows))
    print(collections.Counter(r["role"] for r in rows if r["cat"] == "weapon"))
