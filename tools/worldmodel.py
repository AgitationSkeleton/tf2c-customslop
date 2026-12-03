"""Synthesised third-person / dropped-weapon models for donors that have no usable world model.

Bug 2026-12-02 (user): "the beta 4 ... combat knife for merc doesn't have physics in its dropped
worldmodel and it doesnt properly rig to his hand. this also affects customslop variants like 'sermon'".

TF2 Classic beta 4 shipped several weapons as L4D-style view models only (items_game names a
model_world that was never shipped, e.g. w_paratrooper_knife; the b4 per-class shotguns have none).
A CustomSlop item made from such a donor had model_player only, so TF2C 5205 used the VIEW model as
the world model (measured on the LAN test server, tools/wmtest.py):
  * view models have no collision model (.phy): the dropped tf_dropped_weapon gets no vphysics and
    hangs frozen where its owner died;
  * the view model's mesh is weighted to weapon_bone, which bonemerges onto the player's weapon_bone,
    so it lands in the hand in the VIEW model's weapon_bone frame. For the b4 shotguns that frame
    equals TF2C's w_shotgun (barrel +Z), but the Battle Knife (a Workshop c_model, rigged like
    TF2's Bushwacka/bonesaw: blade +Z) differs from every knife world model (w_knife, tf2cc's
    w_classic_knife: blade +Y), so a Merc / Spy-style knife hold points it 90 degrees off.

synthesize() builds a real world model from the (already mutated + recoloured) view model:
  * the weapon mesh only (weapon_bone and its child bones, minus ejected-shell parts), in the rest
    pose, expressed in the weapon_bone frame, one bone "weapon_bone" at the origin (like TF2C's w_
    models, so it bonemerges onto the player's weapon_bone exactly like stock world models);
  * turned into the stock world model convention of its item class (w_knife for tf_weapon_knife,
    w_shotgun for tf_weapon_shotgun, ...): the donor's long and thin axes (weapon_bone frame,
    snapped to coordinate axes, tip = the far end) are rotated onto the reference model's; no
    rotation when they already agree (the shotguns);
  * the same materials (cdmaterials, skin families) as the view model - no new textures;
  * a convex-hull collision model of that same mesh ($collisionmodel without $concave) with the
    reference world model's mass and surfaceprop (both read from its .phy), so drops get vphysics.
Compiled with studiomdl (Idle priority, no window) in a temporary game dir.
"""
import os
import re
import shutil
import subprocess
import tempfile

import numpy as np

import srcmodel as S

import cspaths as _P  # noqa: E402
STUDIOMDL = _P.opt("studiomdl_exe") or "studiomdl.exe"   # Source SDK 2013 studiomdl (config "studiomdl_exe")
VERSION = 1                     # bump when the output geometry changes (part of retrofit path hashes)
SHELL_RX = re.compile(r"shell|bullet|brass|casing", re.I)
IDLE = 0x00000040
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _subtree(m, root):
    names = [b["name"] for b in m.bones]
    if root not in names:
        return None, set()
    r = names.index(root)
    keep = {r}
    for i, b in enumerate(m.bones):          # parents always precede children in an MDL
        if b["parent"] in keep:
            keep.add(i)
    return r, keep


def weapon_frame(m):
    """Weapon vertices (raw VVD indices), triangles (material slot, (n,3)) and every raw position in
    the weapon_bone rest frame. None if the model has no weapon_bone."""
    r, sub = _subtree(m, "weapon_bone")
    if r is None:
        return None
    W = S.rest_world(m)
    Wi = np.linalg.inv(W[r])
    P = (Wi[:3, :3] @ m.raw_pos.T).T + Wi[:3, 3]
    N = (Wi[:3, :3] @ m.raw_nrm.T).T
    dom = m.raw_bones[np.arange(m.nraw), np.argmax(m.raw_weights * (np.arange(3)[None, :] < m.raw_nb[:, None]), 1)]
    shell = {i for i in sub if SHELL_RX.search(m.bones[i]["name"])}
    ok = np.array([d in sub and d not in shell for d in dom])
    tris = [(mat, t[ok[t].all(1)]) for mat, t in m.tris]
    tris = [(mat, t) for mat, t in tris if len(t)]
    if not tris:
        return None
    return dict(P=P, N=N, tris=tris, used=np.unique(np.concatenate([t.ravel() for _, t in tris])) if tris else np.zeros(0, int))


def axes(P):
    """(long, thin) unit coordinate axes of a point set: long signed towards its far end (the tip;
    the grip is at the bone origin), thin = smallest extent, positive."""
    lo, hi = P.min(0), P.max(0)
    ext = hi - lo
    li, ti = int(np.argmax(ext)), int(np.argmin(ext))
    long_ = np.zeros(3)
    long_[li] = 1.0 if hi[li] >= -lo[li] else -1.0
    thin = np.zeros(3)
    thin[ti] = 1.0
    return long_, thin


def rotation(donor_axes, ref_axes):
    (dl, dt), (rl, rt) = donor_axes, ref_axes
    D = np.stack([dl, dt, np.cross(dl, dt)], 1)
    R = np.stack([rl, rt, np.cross(rl, rt)], 1)
    return R @ D.T


def phy_props(data):
    """(mass, surfaceprop) from a .phy's text section."""
    t = data.decode("latin-1", errors="replace") if data else ""
    m = re.search(r'"totalmass"\s+"([0-9.]+)"', t) or re.search(r'"mass"\s+"([0-9.]+)"', t)
    s = re.search(r'"surfaceprop"\s+"([^"]+)"', t)
    return (float(m.group(1)) if m else 1.0), (s.group(1) if s else "metal")


class Reference:
    """The stock TF2C world model of an item class (base schema), loaded through a VFS."""

    def __init__(self, fs, rel):
        self.rel = rel
        tmp = tempfile.mkdtemp(prefix="cs_wref_")
        try:
            for ext in (".mdl", ".vvd", ".dx90.vtx"):
                d = fs.read(rel[:-4] + ext)
                if d is None:
                    raise FileNotFoundError(rel[:-4] + ext)
                open(os.path.join(tmp, "r" + ext), "wb").write(d)
            m = S.load(os.path.join(tmp, "r.mdl"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        f = weapon_frame(m)
        self.axes = axes(f["P"][f["used"]]) if f is not None and len(f["used"]) else None
        self.mass, self.surfaceprop = phy_props(fs.read(rel[:-4] + ".phy"))


def reference_for(fs, schema_items, prefabs, item_class, eff):
    """First stock item of this item class whose world model exists (eff = labels._eff)."""
    for k, it in schema_items:
        if not k.isdigit() or eff(it, "item_class", prefabs) != item_class:
            continue
        mw = eff(it, "model_world", prefabs)
        if mw and fs.read(mw) is not None:
            try:
                return Reference(fs, mw)
            except FileNotFoundError:
                continue
    return None


def synthesize(v_mdl, out_root, rel, ref=None, mass=None, surfaceprop=None):
    """Write <out_root>/<rel> (.mdl .vvd .dx90.vtx .phy) from the view model v_mdl. Returns an info dict."""
    m = S.load(v_mdl)
    f = weapon_frame(m)
    if f is None or not len(f["used"]):
        raise ValueError("%s: no weapon_bone mesh" % v_mdl)
    P, N = f["P"], f["N"]
    dax = axes(P[f["used"]])
    R = rotation(dax, ref.axes) if ref is not None and ref.axes is not None else np.eye(3)
    P, N = (R @ P.T).T, (R @ N.T).T
    N /= np.maximum(np.linalg.norm(N, axis=1), 1e-9)[:, None]
    mass = mass if mass is not None else (ref.mass if ref is not None else 1.0)
    surfaceprop = surfaceprop or (ref.surfaceprop if ref is not None else "metal")
    fam = m.skins or [list(range(len(m.textures)))]
    slots = sorted({mat for mat, _ in f["tris"]})
    smd = ["version 1", "nodes", '0 "weapon_bone" -1', "end", "skeleton", "time 0", "0 0 0 0 0 0 0", "end", "triangles"]
    for mat, tris in f["tris"]:
        tex = m.textures[fam[0][mat]]
        for tri in tris:
            smd.append(tex)
            for v in tri:
                p, n, uv = P[v], N[v], m.raw_uv[v]
                smd.append("0 %.6f %.6f %.6f %.6f %.6f %.6f %.6f %.6f" % (p[0], p[1], p[2], n[0], n[1], n[2], uv[0], 1.0 - uv[1]))
    smd.append("end")
    name = os.path.basename(rel)[:-4]
    qc = ['$modelname "%s"' % rel[len("models/"):], '$body "body" "ref.smd"', '$surfaceprop "%s"' % surfaceprop,
          *['$cdmaterials "%s"' % c.replace("\\", "/") for c in m.cdmaterials]]
    if len(fam) > 1:
        qc += ['$texturegroup "skinfamilies"', "{"] + \
              ["\t{ %s }" % " ".join('"%s"' % m.textures[row[s]] for s in slots) for row in fam] + ["}"]
    used = f["used"]
    lo, hi = P[used].min(0) - 0.5, P[used].max(0) + 0.5
    # movement hull = the mesh bounds (studiomdl's default hull does not contain the mesh)
    qc += ['$bbox %.2f %.2f %.2f %.2f %.2f %.2f' % (tuple(lo) + tuple(hi)), '$sequence "idle" "idle.smd" fps 30', '$collisionmodel "ref.smd"', "{", "\t$mass %g" % mass, "}"]
    tmp = tempfile.mkdtemp(prefix="cs_wm_")
    try:
        game = os.path.join(tmp, "game")
        os.makedirs(os.path.join(game, "models"))
        open(os.path.join(game, "gameinfo.txt"), "w").write(
            '"GameInfo"\n{\n\tgame "customslop build"\n\tFileSystem\n\t{\n\t\tSteamAppId 243750\n\t\tSearchPaths\n'
            '\t\t{\n\t\t\tgame |gameinfo_path|.\n\t\t}\n\t}\n}\n')
        src = os.path.join(tmp, "src")
        os.makedirs(src)
        open(os.path.join(src, "ref.smd"), "w", newline="\n").write("\n".join(smd) + "\n")
        open(os.path.join(src, "idle.smd"), "w", newline="\n").write(
            'version 1\nnodes\n0 "weapon_bone" -1\nend\nskeleton\ntime 0\n0 0 0 0 0 0 0\nend\n')
        open(os.path.join(src, name + ".qc"), "w", newline="\n").write("\n".join(qc) + "\n")
        r = subprocess.run([STUDIOMDL, "-nop4", "-game", game, os.path.join(src, name + ".qc")],
                           capture_output=True, text=True, cwd=src, creationflags=IDLE | NO_WINDOW)
        out = os.path.join(game, rel[:-4].replace("/", os.sep))
        if r.returncode != 0 or not all(os.path.exists(out + e) for e in (".mdl", ".vvd", ".dx90.vtx", ".phy")):
            raise RuntimeError("studiomdl failed for %s: %s" % (rel, (r.stdout[-1500:] + r.stderr[-500:]).strip()))
        dst = os.path.join(out_root, rel[:-4].replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        for ext in (".mdl", ".vvd", ".dx90.vtx", ".phy"):
            shutil.copyfile(out + ext, dst + ext)
        warn = [l for l in r.stdout.splitlines() if "WARNING" in l or "ERROR" in l]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dict(path=rel, verts=int(len(used)), tris=int(sum(len(t) for _, t in f["tris"])),
                donor_axes=[a.tolist() for a in dax], ref=ref.rel if ref is not None else None,
                ref_axes=[a.tolist() for a in ref.axes] if ref is not None and ref.axes is not None else None,
                rotation=np.round(R, 3).tolist(), rotated=not np.allclose(R, np.eye(3)),
                bounds=[np.round(P[used].min(0), 2).tolist(), np.round(P[used].max(0), 2).tolist()],
                mass=mass, surfaceprop=surfaceprop, studiomdl_warnings=warn[:5])


def check(mdl_path, ref=None):
    """Structural checks of a synthesised world model (on top of validate_model.engine_checks)."""
    m = S.load(mdl_path)
    r = {}
    r["one_bone_weapon_bone"] = (len(m.bones) == 1 and m.bones[0]["name"] == "weapon_bone" and m.bones[0]["parent"] == -1,
                                 ",".join(b["name"] for b in m.bones))
    r["bone_at_origin"] = (bool(np.allclose(S.rest_world(m)[0], np.eye(4), atol=1e-4)), "")
    phy = mdl_path[:-4] + ".phy"
    pd = open(phy, "rb").read() if os.path.exists(phy) else b""
    r["phy_present"] = (len(pd) > 16 and int.from_bytes(pd[0:4], "little") == 16, "%d bytes" % len(pd))
    solids = int.from_bytes(pd[8:12], "little") if len(pd) >= 12 else 0
    r["phy_one_solid"] = (solids == 1, "solids %d" % solids)
    mass, sp = phy_props(pd)
    r["phy_mass_surfaceprop"] = (mass > 0 and bool(sp), "mass %g %s" % (mass, sp))
    if ref is not None and ref.axes is not None:
        got = axes(m.raw_pos)
        r["axes_match_reference"] = (bool(np.allclose(got[0], ref.axes[0])), "long %s vs %s" % (got[0].tolist(), ref.axes[0].tolist()))
    # the grip (weapon_bone origin) must lie inside / near the mesh, as in every stock world model
    lo, hi = m.raw_pos.min(0), m.raw_pos.max(0)
    r["grip_near_mesh"] = (bool(np.all(lo - 4 <= 0) and np.all(hi + 4 >= 0)), "%s..%s" % (np.round(lo, 1).tolist(), np.round(hi, 1).tolist()))
    return {k: (bool(v[0]), v[1]) for k, v in r.items()}
