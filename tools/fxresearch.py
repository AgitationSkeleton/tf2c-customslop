"""Research data for tools/effects.py (read-only on the live install):

  analysis/effects_particles_5205.json  every particle system defined in the PCFs of TF2C's particles_manifest.txt
                                        (what every client loads), plus PCFs that exist but are NOT in the manifest
  analysis/effects_research_5205.json   per effect: attribute class / visuals key / particle names found in the
                                        live server.dll / client.dll strings

  python -I fxresearch.py
"""
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import effects as FX  # noqa: E402
import vfs  # noqa: E402
import cspaths as P  # noqa: E402

BIN = os.path.join(P.server_root() or "", "bin", "x64")   # the TF2 Classified server's game binaries


def pcf_systems(d):
    """Particle system definition names in a binary DMX PCF (encoding binary 2..5)."""
    he = d.index(b"\0")
    ver = int(re.search(rb"binary (\d+)", d[:he]).group(1))
    p, strs = he + 1, []
    if ver >= 2:
        n, p = (struct.unpack_from("<i", d, p)[0], p + 4) if ver >= 4 else (struct.unpack_from("<h", d, p)[0], p + 2)
        for _ in range(n):
            e = d.index(b"\0", p)
            strs.append(d[p:e].decode("latin-1"))
            p = e + 1
    ne = struct.unpack_from("<i", d, p)[0]
    p += 4
    out = []
    for _ in range(ne):
        if ver >= 2:
            ti, p = (struct.unpack_from("<i", d, p)[0], p + 4) if ver >= 4 else (struct.unpack_from("<h", d, p)[0], p + 2)
            typ = strs[ti]
        else:
            e = d.index(b"\0", p)
            typ, p = d[p:e].decode("latin-1"), e + 1
        if ver >= 4:
            name, p = strs[struct.unpack_from("<i", d, p)[0]], p + 4
        else:
            e = d.index(b"\0", p)
            name, p = d[p:e].decode("latin-1"), e + 1
        p += 16
        if typ == "DmeParticleSystemDefinition":
            out.append(name)
    return out


def strings(path, n=5):
    b = open(path, "rb").read()
    return {x.decode("latin-1") for x in re.findall(rb"[\x20-\x7e]{%d,}" % n, b)}


def main():
    fs = vfs.VFS()
    man = fs.read("particles/particles_manifest.txt").decode("latin-1")
    listed = [x.lower().lstrip("!") for x in re.findall(r'"file"\s+"([^"]+)"', man)]
    allp = set()
    for kind, s in fs.src:
        if kind == "vpk":
            allp |= {p for p in s.ents if p.startswith("particles/") and p.endswith(".pcf")}
    systems, unlisted = set(), {}
    for p in sorted(allp):
        try:
            ss = pcf_systems(fs.read(p))
        except Exception:
            continue
        if p in listed:
            systems.update(ss)
        elif "_dx8" not in p and "_dx9" not in p:
            unlisted[p] = ss
    json.dump(dict(manifest_source=fs.where("particles/particles_manifest.txt"), manifest_pcfs=listed,
                   manifest_systems=sorted(systems), unlisted_pcfs=unlisted),
              open(os.path.join(ROOT, "analysis", "effects_particles_5205.json"), "w"), indent=0)
    srv, cli = strings(os.path.join(BIN, "server.dll")), strings(os.path.join(BIN, "client.dll"))
    low = {s.lower() for s in systems}
    rows = {}
    for e in FX.EFFECTS:
        k = FX.CLS.get(e.get("name")) if e["kind"] == "attr" else e["vkey"]
        r = dict(kind=e["kind"], handle=k, in_server=k in srv, in_client=k in cli, side=e["side"],
                 holiday=bool(e.get("holiday")))
        if isinstance(e["values"][0][0], str):
            vals = [v for v, _, _ in e["values"]]
            if e["key"] == "tracer":
                r["particles_ok"] = {v: all(("%s_%s%s" % (v, t, c)).lower() in low for t in ("red", "blue", "green", "yellow")
                                            for c in ("", "_crit")) for v in vals}
            else:
                r["particles_ok"] = {v: v.lower() in low for v in vals}
        rows[e["key"]] = r
    for nm in ("halloween_explosion", "halloween_rockettrail", "halloween_player_death", "halloween_player_death_blue",
               "halloween_burningplayer_flyingbits", "flamethrower_halloween_new_flame", "halloween_boss_foot_impact",
               "halloween_boss_foot_impact_customcolor", "burningplayer_flyingbits", "community_sparkle",
               "rocket_trail_classic", "rocket_explosion_classic"):
        rows.setdefault("_particles", {})[nm] = dict(in_manifest=nm.lower() in low,
                                                     in_server_dll=nm in srv, in_client_dll=nm in cli)
    json.dump(rows, open(os.path.join(ROOT, "analysis", "effects_research_5205.json"), "w"), indent=1)
    bad = [(k, r) for k, r in rows.items() if not k.startswith("_") and (not (r["in_server"] or r["in_client"])
                                                                      or not all(r.get("particles_ok", {0: 1}).values()))]
    print(json.dumps(rows["_particles"], indent=1))
    print("problems:", bad or "none")
    print("classic_rocket_trail.pcf in manifest:", "particles/classic_rocket_trail.pcf" in listed,
          "systems:", unlisted.get("particles/classic_rocket_trail.pcf"))


if __name__ == "__main__":
    main()
