"""Retrofit the LIVE CustomSlop roster with the 2026-12-02 capabilities, keeping each weapon as it is.

User 2026-12-02: "Just re-roll the existing weapon roster of customslop to give them newly-defined
attributes and capabilities from today's work, keeping their prior model and stats etc."

For every catalogue weapon with status "live" (CustomSlop's own items only: catalogue + defindex range
+ the item's own customslop tag, HARD_RULES.txt):
  kept      name, description, model/icon files, recolour, item_class / slot / classes, every existing
            attribute (name, class, value) byte for byte, level / type line, assets (so no FastDL change)
  effects   tools/effects.py rolled exactly as pipeline.make_weapon does (config effects_* chance,
            appropriateness per item class, groups, cooldown via a shared varietyrules.History so the
            roster doesn't get the same effect everywhere); seeded per defindex -> reproducible
  sounds    re-picked with the new sounds.Picker (role-matched / dips incl. class VO mp3) for the SAME
            roles the item already references (visuals sound_<role> = customslop.<id>.<role>); waves
            are stock game content, so nothing new is downloaded (customslop.<id>.* scripts only)
Rewritten per weapon: item.txt (effect attributes appended, effect particles in "visuals", sound
script names unchanged), sounds.txt, summary.json (effects, sounds, attribute rows, card_lines,
retrofit stamp; everything else kept) and card.png (same renderer/look as the other live re-render
tools, effect lines added; only when an effect has card text). icon.png / files/ are never touched.
apply.py / publish.py read item.txt + sounds.txt + summary.json from the weapon dir on every run, so
the next apply/publish picks the retrofit up with no catalogue change (assets + shas are unchanged).

Backups: <file>.pre_retrofit next to every file changed (first run only). A re-run starts again from
the .pre_retrofit originals (idempotent, deterministic). --rollback restores them and removes them.
Weapons whose summary already has an "effects" key (made by the pipeline after 2026-12-02) are skipped.

  python -I tools/retrofit.py --sandbox <sandbox dir> [--ids N ...] [--dry-run]
  python -I tools/retrofit.py --live [--ids N ...] [--dry-run]       (this tree's state/ + queue/)
  python -I tools/retrofit.py (--sandbox DIR | --live) --rollback [--ids N ...]
  --chance X overrides config effects_chance for this run only (default: the config's, as nightly).
The sandbox is a copy: <DIR>/state/catalogue.json and <DIR>/queue/pending/<id>/ ("dir" fields are
relative to ROOT and start with queue/, they are mapped into <DIR>/queue/).
"""
import argparse
import datetime as dt
import json
import os
import random
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BAK = ".pre_retrofit"
FILES = ("item.txt", "sounds.txt", "summary.json", "card.png")
CRLF, LF = bytes([13, 10]), bytes([10])


def below_normal():
    """Heavy work never competes with the live servers (BelowNormal priority)."""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00004000)
    except Exception:
        pass


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sandbox", help="sandbox dir with state/catalogue.json and queue/pending/<id>/ copies")
    g.add_argument("--live", action="store_true", help="the real tree (this checkout's state/ + queue/)")
    ap.add_argument("--ids", type=int, nargs="*")
    ap.add_argument("--dry-run", action="store_true", help="roll + check, write nothing")
    ap.add_argument("--rollback", action="store_true", help="restore every .pre_retrofit backup and remove it")
    ap.add_argument("--chance", type=float, help="override effects_chance for this run")
    ap.add_argument("--report", help="write the per-weapon result JSON here")
    ap.add_argument("--force-window", action="store_true", help="allow --live inside the 01:30-04:00 nightly window")
    return ap.parse_args(argv)


A = parse_args() if __name__ == "__main__" else None
if A is not None:
    if A.sandbox:
        sb = os.path.abspath(A.sandbox)
        if os.path.normcase(sb) == os.path.normcase(ROOT):
            raise SystemExit("--sandbox must not be the real tree (use --live)")
        os.environ["CUSTOMSLOP_STATE_DIR"] = os.path.join(sb, "state")
        os.environ["CUSTOMSLOP_QUEUE_DIR"] = os.path.join(sb, "queue")
    elif os.environ.get("CUSTOMSLOP_STATE_DIR") or os.environ.get("CUSTOMSLOP_QUEUE_DIR"):
        raise SystemExit("--live with CUSTOMSLOP_STATE_DIR/QUEUE_DIR set - refusing (ambiguous target)")

sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kv  # noqa: E402
import slopqueue as Q  # noqa: E402


def weapon_dir(w):
    """A catalogue weapon's folder in the target tree. "dir" is relative to ROOT (queue/pending/<id>);
    in a sandbox it maps into CUSTOMSLOP_QUEUE_DIR."""
    rel = os.path.normpath(w["dir"])
    parts = rel.split(os.sep)
    if parts[0] != "queue" or os.path.isabs(rel) or ".." in parts:
        raise SystemExit("refused: %s dir %r is not under queue/" % (w["defindex"], w["dir"]))
    return os.path.join(Q.QUEUE, *parts[1:])


def owned(w, c, it_key, it):
    di = int(w["defindex"])
    if not (c["defindex_first"] <= di <= c["defindex_last"]):
        return "defindex %d outside CustomSlop's range" % di
    if str(it_key) != str(di) or (it.get("name") or "") != "customslop_%d" % di:
        return "item.txt key/name is not customslop_%d" % di
    tags = it.get("tags")
    if not (isinstance(tags, kv.KV) and tags.get("customslop") == "1"):
        return "item.txt lacks the customslop tag"
    return None


def src_text(path, binary=False):
    """The pre-retrofit original of a file (its backup if a previous retrofit run made one)."""
    p = path + BAK if os.path.exists(path + BAK) else path
    if not os.path.exists(p):
        return None
    return open(p, "rb").read() if binary else open(p, encoding="utf-8").read()


def item_frag(key, it):
    return '"%s"\n{\n%s}\n' % (key, kv.dump(it, 1))


def card_lines(ctx, P, FX, it, fx_lines):
    at = it.get("attributes")
    stats = [(n, b.get("value")) for n, b in (at.blocks() if at is not None else []) if not FX.is_effect_attr(n)]
    lines = P.attrdesc.sort_lines(P.attrdesc.item_lines(stats, ctx.defs, ctx.L))
    lines = [tuple(x) for x in lines] + [tuple(x) for x in fx_lines]
    lines.append((it.get("item_description") or "", "neutral"))
    return lines


def register_defs(ctx):
    """CustomSlop's own definitions (display fixes, signature stats) for the card text, exactly as
    pipeline.Ctx._new_def registers them while a weapon is made (Ctx() alone does not)."""
    for name, d in ctx.attr_registry.items():
        ctx.defs[name.lower()] = dict(name=name, desc_text=d.get("desc_text", ""), fmt=d["fmt"], effect=d["effect"],
                                      hidden=bool(d.get("hidden")))


def render(ctx, P, it, summ, lines, d):
    from PIL import Image
    ip = os.path.join(d, "icon.png")
    icon = Image.open(ip) if os.path.exists(ip) else None
    return P.card.render_card(it.get("item_name"), summ.get("type_line", ""), lines, icon, fonts=ctx.fonts,
                              crisp=ctx.cfg.get("renderer") == "v2")


def attr_triples(it):
    at = it.get("attributes")
    return [(n, b.get("attribute_class"), b.get("value")) for n, b in (at.blocks() if at is not None else [])]


def retrofit_one(ctx, P, FX, SND, c, w, hist, dry):
    di = int(w["defindex"])
    d = weapon_dir(w)
    res = dict(defindex=di, name=w.get("name"), dir=d)
    paths = {f: os.path.join(d, f) for f in FILES}
    old_item = src_text(paths["item.txt"])
    old_summ_t = src_text(paths["summary.json"])
    if old_item is None or old_summ_t is None:
        return dict(res, status="error", why="item.txt or summary.json missing")
    key, it = kv.parse(old_item)[0].pairs[0]
    why = owned(w, c, key, it)
    if why:
        return dict(res, status="refused", why=why)
    summ = json.loads(old_summ_t)
    if "effects" in summ and not os.path.exists(paths["summary.json"] + BAK):
        return dict(res, status="skipped", why="already made with the effects layer")
    if item_frag(key, it) != old_item:
        return dict(res, status="error", why="item.txt does not round-trip through kv (would reformat)")
    ic = it.get("item_class")
    before = attr_triples(it)
    if any(FX.is_effect_attr(n) for n, _, _ in before):
        return dict(res, status="skipped", why="item.txt already carries an effect attribute")
    # ---- (1) effects: same call as pipeline.make_weapon, per-defindex seed, shared history
    rng_fx = random.Random("customslop-retrofit-fx:%d" % di)
    fx = FX.roll(c, rng_fx, ic, hist, [n for n, _, _ in before] + [cl for _, cl, _ in before])
    # ---- (2) sounds: the roles the item already references
    vis = it.get("visuals")
    roles = []
    for k_, v_ in (vis.pairs if isinstance(vis, kv.KV) else []):
        if k_.lower().startswith("sound_") and v_ == "customslop.%d.%s" % (di, k_[6:]):
            roles.append(k_[6:])
    old_snd = summ.get("sounds") or {}
    rng_s = random.Random("customslop-retrofit-snd:%d" % di)
    snd, kept_snd = {}, []
    for role in roles:
        pk = ctx.sounds.pick(rng_s, role)
        if pk is None:
            pk = old_snd.get(role)
            kept_snd.append(role)
        if pk is None:
            return dict(res, status="error", why="no sound for role %s" % role)
        snd[role] = pk
    # ---- new item.txt: effect attributes appended, effect particles in visuals (as pipeline.emit)
    pairs = list(it.pairs)
    if fx["visuals"]:
        nv = kv.KV([(k_, v_) for k_, v_ in (vis.pairs if isinstance(vis, kv.KV) else []) if k_.lower() not in fx["visuals"]])
        for k_, v_ in fx["visuals"].items():
            nv.add(k_, v_)
        if isinstance(vis, kv.KV):
            pairs = [(k_, nv if k_ == "visuals" else v_) for k_, v_ in pairs]
        else:
            at_i = next(i for i, (k_, _) in enumerate(pairs) if k_ == "attributes")
            pairs.insert(at_i, ("visuals", nv))
    if fx["attrs"]:
        na = kv.KV(list(it.get("attributes").pairs))
        for x in fx["attrs"]:
            b = kv.KV()
            b.add("attribute_class", x["cls"])
            b.add("value", str(x["value"]))
            na.add(x["name"], b)
        pairs = [(k_, na if k_ == "attributes" else v_) for k_, v_ in pairs]
    nit = kv.KV(pairs)
    frag = item_frag(key, nit)
    after = attr_triples(nit)
    if after[:len(before)] != before:
        return dict(res, status="error", why="existing attributes changed (bug)")
    own = {n.lower(): dict(integer=False, string=bool(r.get("string"))) for n, r in ctx.attr_registry.items()}
    own["customslop ignite self on attack"] = dict(integer=False)
    serrs = P.VM.schema_check(frag, ctx.schema_defs, own, ctx.item_classes)
    lerrs = P.labels.label_check(frag, ctx.tf2c_tokens)
    if serrs or lerrs:
        return dict(res, status="error", why="gate: %s" % (serrs + lerrs)[:3])
    sscript = "".join(SND.soundscript("customslop.%d.%s" % (di, r_), pk, r_) for r_, pk in snd.items())
    # ---- card: existing look (same lines as reicon/relabel/strip_attrs), plus the effect lines
    lines = card_lines(ctx, P, FX, nit, fx["lines"])
    nsumm = dict(summ)
    nsumm["effects"] = fx["effects"]
    nsumm["attributes"] = list(summ.get("attributes") or []) + [dict(a, line=a.get("fx_text")) for a in fx["attrs"]]
    nsumm["sounds"] = snd
    if fx["lines"]:
        nsumm["card_lines"] = [list(x) for x in lines]
    nsumm["retrofit"] = dict(date=dt.date.today().isoformat(), tool="tools/retrofit.py",
                             seed="customslop-retrofit-{fx,snd}:%d" % di, kept_sounds=kept_snd)
    res.update(status="ok", item_class=ic, effects=fx["effects"], fx_lines=fx["lines"], fx_visuals=fx["visuals"],
               roles=roles, sounds_before={r: (old_snd.get(r) or {}).get("wave") for r in roles},
               sounds_after={r: snd[r]["wave"] for r in roles},
               sound_match={r: bool(snd[r].get("match")) for r in roles},
               attrs_before=before, attrs_after=after, schema="ok", card="re-render" if fx["lines"] else "unchanged")
    if dry:
        return res
    # ---- write (backups first; a backup is never overwritten: it is the pre-retrofit original)
    new = {"item.txt": frag.encode("utf-8"), "sounds.txt": sscript.encode("utf-8"),
           "summary.json": json.dumps(nsumm, indent=1, default=str).encode("utf-8")}
    if fx["lines"]:
        import io
        buf = io.BytesIO()
        render(ctx, P, nit, nsumm, lines, d).save(buf, format="PNG")
        new["card.png"] = buf.getvalue()
    elif os.path.exists(paths["card.png"] + BAK):                 # re-run that no longer adds lines
        new["card.png"] = open(paths["card.png"] + BAK, "rb").read()
    for f in ("item.txt", "sounds.txt", "summary.json"):     # keep each file's own line endings (CRLF from
        orig = src_text(paths[f], binary=True) or b""       # the pipeline's text-mode writes on Windows)
        if CRLF in orig:
            new[f] = new[f].replace(CRLF, LF).replace(LF, CRLF)
    for f, data in new.items():
        p = paths[f]
        if os.path.exists(p) and not os.path.exists(p + BAK):
            shutil.copyfile(p, p + BAK)
        tmp = p + ".retrofit_tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, p)
    res["written"] = sorted(new)
    return res


def rollback(st, ids):
    out = []
    for k, w in sorted(st["weapons"].items()):
        if ids and int(k) not in ids:
            continue
        if not w.get("dir"):
            continue
        d = weapon_dir(w)
        done = []
        for f in FILES:
            p = os.path.join(d, f)
            if os.path.exists(p + BAK):
                os.replace(p + BAK, p)
                done.append(f)
        if done:
            out.append(dict(defindex=int(k), restored=done))
    return out


def main(a):
    below_normal()
    c = Q.cfg()
    if a.live:
        now = dt.datetime.now().time()
        if dt.time(1, 30) <= now <= dt.time(4, 0) and not a.force_window:
            raise SystemExit("--live inside the 01:30-04:00 nightly window - refusing (--force-window)")
        if os.path.exists(os.path.join(Q.STATE_DIR, "apply.lock")):
            raise SystemExit("apply.lock present - an apply may be running; refusing")
    if not os.path.exists(Q.STATE):
        raise SystemExit("no catalogue at %s" % Q.STATE)
    st = Q.load_state(c)
    print("target:", "LIVE tree" if a.live else "sandbox", Q.STATE, Q.QUEUE)
    if a.rollback:
        out = rollback(st, a.ids)
        if out:
            Q.journal(st, "retrofit_rollback", ids=[r["defindex"] for r in out])
            Q.save_state(st)
        for r in out:
            print(json.dumps(r))
        print("rolled back %d weapon(s)" % len(out))
        return out
    import pipeline as P
    import effects as FX
    import sounds as SND
    import varietyrules as VR
    if a.chance is not None:
        c["effects_chance"] = a.chance
    c["_attr_registry"] = st.get("attr_defs", {})
    c["_used_hues"], c["_donor_hues"] = [], {}
    ctx = P.Ctx(c, audit=False)
    register_defs(ctx)
    probs = FX.check(ctx)
    if probs:
        raise SystemExit("effects table check failed: %s" % probs[:3])
    live = sorted((w for w in st["weapons"].values() if w.get("status") == "live"
                   and (not a.ids or int(w["defindex"]) in a.ids)), key=lambda w: int(w["defindex"]))
    ids = {int(w["defindex"]) for w in live}
    # effect history: effects already on non-retrofitted catalogue weapons (by their creation day);
    # every retrofit pick then counts as today's, so cooldowns rotate effects across the roster
    hist = VR.History(dt.date.today())
    for w in st["weapons"].values():
        if int(w["defindex"]) in ids or w.get("status") == "rejected" or not w.get("dir") or not w.get("created"):
            continue
        try:
            s_ = json.load(open(os.path.join(weapon_dir(w), "summary.json")))
        except (OSError, ValueError, SystemExit):
            continue
        for fx_ in s_.get("effects") or ():
            hist.add("effect", fx_.get("key"), w["created"])
    out = []
    for w in live:
        r = retrofit_one(ctx, P, FX, SND, c, w, hist, a.dry_run)
        out.append(r)
        print(r["defindex"], r["status"], r.get("why", ""), [e["key"] for e in r.get("effects", [])],
              r.get("sounds_after", ""))
    okk = [r["defindex"] for r in out if r["status"] == "ok"]
    if okk and not a.dry_run:
        Q.journal(st, "retrofit", ids=okk, effects={r["defindex"]: [e["key"] for e in r["effects"]] for r in out
                                                     if r["status"] == "ok" and r["effects"]})
        Q.save_state(st)
    if a.report:
        json.dump(out, open(a.report, "w"), indent=1, default=str)
    bad = [r for r in out if r["status"] in ("error", "refused")]
    print("ok %d, skipped %d, errors %d%s" % (len(okk), sum(r["status"] == "skipped" for r in out), len(bad),
                                              " (dry run: nothing written)" if a.dry_run else ""))
    return out


if __name__ == "__main__":
    main(A)
