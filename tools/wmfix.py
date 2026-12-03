"""Give LIVE CustomSlop weapons whose donor has no world model a synthesised one (tools/worldmodel.py).

Bug 2026-12-02: 26145 "Sermon" (TF2 Classic b4 Battle Knife, v_paratrooper_knife) and the b4 per-class
shotguns (26118, 26125, 26155) have model_player only, so TF2C 5205 uses their VIEW model as the world
model: drops have no collision model (server: "Can't create physics object for ...v_cs26145.mdl", the
prop_physics hangs frozen, movetype NONE) and the knife sits in the hand in the wrong frame.

Per weapon (catalogue status live/approved, CustomSlop-owned, item.txt without model_world, donor
model_world null):
  * models/customslop/cs<id>/w_cs<id>_<h8>.mdl/.vvd/.dx90.vtx/.phy from the weapon's OWN shipped view
    model (its mutation + recolour: the same materials, no new textures). <h8> = sha1(view model bytes +
    worldmodel.VERSION + reference model)[:8]: a NEW path, never one a client has cached.
  * item.txt: "model_world" added after model_player (backup item.txt.pre_wmfix, first run only).
  * apply safety: like tools/reicon.py, item.txt.pre_reicon keeps the current fragment and the catalogue's
    icon_pending lists the new files, so apply.py serves the OLD fragment until publish.py has put the
    new files on FastDL (apply.item_text / pending_unpublished); publish then ships them (they are in
    the weapon's catalogue "assets" but not in published_blobs).
  * summary.json: the new files in "assets" (bytes / bz2 / sha1), asset totals, "world_model" record
    (backup summary.json.pre_wmfix).
  * catalogue: assets += new files, asset_bz2, icon_pending += new files, world_model path; journal "wmfix".
Hard rules: only CustomSlop's own catalogued items (defindex range + customslop tag + catalogue); nothing
outside the weapon's own folder is written; --live refuses inside the nightly window or with apply.lock.

  python -I tools/wmfix.py --sandbox DIR [--ids ...] [--dry-run]      (DIR/state/catalogue.json + DIR/queue/)
  python -I tools/wmfix.py --live [--ids ...] [--dry-run]
  python -I tools/wmfix.py (--sandbox DIR | --live) --rollback [--ids ...]
"""
import argparse
import bz2
import ctypes
import datetime as dt
import hashlib
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BAK = ".pre_wmfix"


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sandbox")
    g.add_argument("--live", action="store_true")
    ap.add_argument("--ids", type=int, nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--rollback", action="store_true")
    ap.add_argument("--force-window", action="store_true")
    ap.add_argument("--report")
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
import retrofit as RF  # noqa: E402  (weapon_dir / owned; puts tf2cc's kv on the path)
import kv  # noqa: E402
import slopqueue as Q  # noqa: E402
import worldmodel as WM  # noqa: E402


def idle():
    try:
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x40)
    except Exception:
        pass


def read_item(path):
    key, it = kv.parse(open(path, encoding="utf-8").read())[0].pairs[0]
    return key, it


def write_item(path, key, it):
    """Same layout and line endings as the existing file (only the new key differs)."""
    crlf = b"\r\n" in open(path, "rb").read()
    open(path, "w", encoding="utf-8", newline="\r\n" if crlf else "\n").write('"%s"\n{\n%s}\n' % (key, kv.dump(it, 1)))


def manifest_row(files, rel):
    raw = open(os.path.join(files, rel.replace("/", os.sep)), "rb").read()
    return dict(path=rel, bytes=len(raw), bz2=len(bz2.compress(raw, 9)), sha1=hashlib.sha1(raw).hexdigest())


def candidates(st, c, ids):
    out = []
    for w in sorted(st["weapons"].values(), key=lambda w: int(w["defindex"])):
        if w.get("status") not in ("live", "approved") or (ids and int(w["defindex"]) not in ids):
            continue
        if (w.get("base") or {}).get("model_world"):
            continue
        if not ids and (w.get("base") or {}).get("src") != "tf2classic_b4":
            continue          # default scope: the b4 view-model-only donors (bug 2026-12-02)
        d = RF.weapon_dir(w)
        if not os.path.exists(os.path.join(d, "item.txt")):
            print("skip %s: no %s" % (w["defindex"], d))
            continue
        key, it = read_item(os.path.join(d, "item.txt"))
        why = RF.owned(w, c, key, it)
        if why:
            print("skip %s: %s" % (w["defindex"], why))
            continue
        if it.get("model_world") and not w.get("world_model"):
            continue
        mp = it.get("model_player") or ""
        if not mp.startswith("models/customslop/cs%d/" % int(w["defindex"])) or (it.get("attach_to_hands") or "2") != "2":
            continue
        import srcmodel as S_
        if WM.weapon_frame(S_.load(os.path.join(d, "files", mp.replace("/", os.sep)))) is None:
            print("skip %s: view model has no weapon_bone mesh" % w["defindex"])
            continue
        out.append((w, d, key, it))
    return out


def fix_one(ctx_ref, w, d, key, it, dry):
    di = int(w["defindex"])
    files = os.path.join(d, "files")
    mp = it.get("model_player")
    v = os.path.join(files, mp.replace("/", os.sep))
    ref = ctx_ref(w)
    h = hashlib.sha1(open(v, "rb").read() + b"|wm%d|" % WM.VERSION + (ref.rel if ref else "").encode()).hexdigest()[:8]
    rel = "models/customslop/cs%d/w_cs%d_%s.mdl" % (di, di, h)
    rels = [rel[:-4] + e for e in (".dx90.vtx", ".mdl", ".phy", ".vvd")]
    if dry:
        return dict(defindex=di, world_model=rel, dry_run=True, ref=ref.rel if ref else None)
    if w.get("world_model") and w["world_model"] != rel:
        raise SystemExit("%d already has world model %s (rollback first)" % (di, w["world_model"]))
    info = WM.synthesize(v, files, rel, ref)
    p = os.path.join(files, rel.replace("/", os.sep))
    import validate_model as VM
    import vfs as VFS
    eng = VM.engine_checks(p, files, VFS.VFS(), None)
    chk = WM.check(p, ref)
    bad = [n for n, (ok, _) in list(eng.items()) + list(chk.items()) if not ok]
    if bad:
        for r_ in rels:
            fp = os.path.join(files, r_.replace("/", os.sep))
            if os.path.exists(fp):
                os.remove(fp)
        raise SystemExit("%d: synthesised world model failed checks %s" % (di, bad))
    # backups (first run only) + the apply fallback fragment (reicon.py's mechanism)
    ipath, spath = os.path.join(d, "item.txt"), os.path.join(d, "summary.json")
    for f in (ipath, spath):
        if not os.path.exists(f + BAK):
            shutil.copyfile(f, f + BAK)
    import apply as AP
    prev = ipath + ".pre_reicon"
    if not os.path.exists(prev) or not AP.pending_unpublished(w):
        if os.path.exists(prev):
            shutil.copyfile(prev, prev + ".pre_wmfix")
        shutil.copyfile(ipath, prev)
    pairs = []
    for k_, v_ in it.pairs:
        if k_.lower() == "model_world":
            continue
        pairs.append((k_, v_))
        if k_.lower() == "model_player":
            pairs.append(("model_world", rel))
    write_item(ipath, key, kv.KV(pairs))
    summ = json.load(open(spath))
    rows = [manifest_row(files, r_) for r_ in rels]
    summ["assets"] = [a for a in summ.get("assets", []) if a["path"] not in rels] + rows
    summ["asset_bytes"] = sum(a["bytes"] for a in summ["assets"])
    summ["asset_bz2"] = sum(a["bz2"] for a in summ["assets"])
    summ["world_model"] = dict(path=rel, date=dt.date.today().isoformat(), tool="tools/wmfix.py", synth=info,
                               engine="ok", checks={k_: v_[1] for k_, v_ in chk.items()})
    json.dump(summ, open(spath, "w"), indent=1, default=str)
    w["assets"] = [a for a in w["assets"] if a not in rels] + rels
    w["asset_bz2"] = summ["asset_bz2"]
    w["icon_pending"] = sorted(set(w.get("icon_pending") or []) | set(rels))
    w["world_model"] = rel
    return dict(defindex=di, world_model=rel, rotated=info["rotated"], ref=info["ref"], bounds=info["bounds"],
                tris=info["tris"], mass=info["mass"], surfaceprop=info["surfaceprop"],
                bz2_added=sum(r_["bz2"] for r_ in rows))


def rollback(st, ids):
    out = []
    for w in st["weapons"].values():
        if not w.get("world_model") or (ids and int(w["defindex"]) not in ids):
            continue
        d = RF.weapon_dir(w)
        rel = w["world_model"]
        rels = [rel[:-4] + e for e in (".dx90.vtx", ".mdl", ".phy", ".vvd")]
        pub = {r["path"] for r in w.get("published_blobs", [])}
        if any(p.endswith("/" + r_ + ".bz2") for p in pub for r_ in rels):
            print("%s: world model already on FastDL - its files stay catalogued (own-files rule)" % w["defindex"])
        else:
            for r_ in rels:
                fp = os.path.join(d, "files", r_.replace("/", os.sep))
                if os.path.exists(fp):
                    os.remove(fp)
            w["assets"] = [a for a in w["assets"] if a not in rels]
        for f in ("item.txt", "summary.json"):
            if os.path.exists(os.path.join(d, f + BAK)):
                shutil.move(os.path.join(d, f + BAK), os.path.join(d, f))
        prev = os.path.join(d, "item.txt.pre_reicon")
        if os.path.exists(prev + ".pre_wmfix"):
            shutil.move(prev + ".pre_wmfix", prev)
        elif os.path.exists(prev):
            os.remove(prev)
        w["icon_pending"] = [p for p in (w.get("icon_pending") or []) if p not in rels]
        if not w["icon_pending"]:
            w.pop("icon_pending")
        w["asset_bz2"] = json.load(open(os.path.join(d, "summary.json"))).get("asset_bz2", w.get("asset_bz2"))
        w.pop("world_model")
        out.append(dict(defindex=int(w["defindex"]), removed=rel))
    return out


def main(a):
    idle()
    c = Q.cfg()
    if a.live:
        now = dt.datetime.now().time()
        if dt.time(1, 30) <= now <= dt.time(4, 0) and not a.force_window:
            raise SystemExit("--live inside the 01:30-04:00 nightly window - refusing (--force-window)")
        if os.path.exists(os.path.join(Q.STATE_DIR, "apply.lock")):
            raise SystemExit("apply.lock present - an apply may be running; refusing")
    st = Q.load_state(c)
    print("target:", "LIVE tree" if a.live else "sandbox", Q.STATE, Q.QUEUE)
    if a.rollback:
        out = rollback(st, a.ids)
        if out:
            Q.journal(st, "wmfix_rollback", ids=[r["defindex"] for r in out])
            Q.save_state(st)
        print(json.dumps(out, indent=1))
        return out
    import pipeline as P
    pctx = type("C", (), {})()
    import vfs as VFS
    pctx.fs = VFS.VFS()

    def ref_for(w):
        ic = (w.get("base") or {}).get("item_class")
        _, it = read_item(os.path.join(RF.weapon_dir(w), "item.txt"))
        return P.world_reference(pctx, it.get("item_class")) or P.world_reference(pctx, ic)
    out = []
    for w, d, key, it in candidates(st, c, a.ids):
        r = fix_one(ref_for, w, d, key, it, a.dry_run)
        out.append(r)
        print(json.dumps(r))
    if out and not a.dry_run:
        Q.journal(st, "wmfix", ids=[r["defindex"] for r in out])
        Q.save_state(st)
    if a.report:
        json.dump(out, open(a.report, "w"), indent=1)
    print("%s %d weapon(s)" % ("would fix" if a.dry_run else "fixed", len(out)))
    return out


if __name__ == "__main__":
    main(A)
