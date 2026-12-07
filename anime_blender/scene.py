"""Anime-style 3 s power-up test in Blender (Cycles CPU, toon emission shading + Freestyle outlines).
Usage: python3 scene.py OUTDIR START END [W H]
"""
import bpy, math, random, sys, os
from mathutils import Vector

OUT = sys.argv[1]; F0 = int(sys.argv[2]); F1 = int(sys.argv[3])
W = int(sys.argv[4]) if len(sys.argv) > 4 else 1080
H = int(sys.argv[5]) if len(sys.argv) > 5 else 1920
FPS = 24; NF = 72
os.makedirs(OUT, exist_ok=True)
random.seed(7)

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = 'CYCLES'
sc.cycles.device = 'CPU'
sc.cycles.samples = 6
sc.cycles.use_denoising = False
sc.cycles.max_bounces = 0
sc.cycles.transparent_max_bounces = 8
sc.render.resolution_x = W; sc.render.resolution_y = H
sc.render.fps = FPS
sc.render.use_freestyle = True
sc.render.line_thickness_mode = 'ABSOLUTE'
sc.render.line_thickness = 2.4 * W / 1080
sc.view_settings.view_transform = 'Standard'
sc.render.image_settings.file_format = 'PNG'

world = bpy.data.worlds.new("w"); sc.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.05, 0.02, 0.08, 1)

LINES = bpy.data.collections.new("Lines"); sc.collection.children.link(LINES)
NOLINE = bpy.data.collections.new("NoLines"); sc.collection.children.link(NOLINE)

LIGHT = Vector((0.55, -0.7, 0.55)).normalized()
RIM_NODES = []

def toon(name, base, shadow=None, hi=None):
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; n = nt.nodes; l = nt.links; n.clear()
    out = n.new('ShaderNodeOutputMaterial')
    geo = n.new('ShaderNodeNewGeometry')
    dot = n.new('ShaderNodeVectorMath'); dot.operation = 'DOT_PRODUCT'
    dot.inputs[1].default_value = LIGHT
    l.new(geo.outputs['Normal'], dot.inputs[0])
    ramp = n.new('ShaderNodeValToRGB'); cr = ramp.color_ramp
    cr.interpolation = 'CONSTANT'
    sh = shadow or tuple(c * 0.55 for c in base[:3])
    sh = (sh[0] * 0.85, sh[1] * 0.8, min(1, sh[2] * 1.15 + 0.03))  # purple-ish shadows
    hl = hi or tuple(min(1, c * 1.18 + 0.04) for c in base[:3])
    cr.elements[0].position = 0.0; cr.elements[0].color = (*sh, 1)
    cr.elements[1].position = 0.12; cr.elements[1].color = (*base[:3], 1)
    e = cr.elements.new(0.82); e.color = (*hl, 1)
    l.new(dot.outputs['Value'], ramp.inputs[0])
    # rim light from behind (sunset / aura)
    lw = n.new('ShaderNodeLayerWeight'); lw.inputs[0].default_value = 0.2
    rr = n.new('ShaderNodeValToRGB'); rr.color_ramp.interpolation = 'CONSTANT'
    rr.color_ramp.elements[0].color = (0, 0, 0, 1)
    rr.color_ramp.elements[1].position = 0.62; rr.color_ramp.elements[1].color = (1, 1, 1, 1)
    l.new(lw.outputs['Facing'], rr.inputs[0])
    rimc = n.new('ShaderNodeMix'); rimc.data_type = 'RGBA'; rimc.blend_type = 'MULTIPLY'
    rimc.inputs['Factor'].default_value = 1.0
    l.new(rr.outputs['Color'], rimc.inputs[6])
    rimc.inputs[7].default_value = (1.0, 0.55, 0.25, 1)
    add = n.new('ShaderNodeMix'); add.data_type = 'RGBA'; add.blend_type = 'ADD'
    add.inputs['Factor'].default_value = 0.35
    l.new(ramp.outputs['Color'], add.inputs[6]); l.new(rimc.outputs[2], add.inputs[7])
    em = n.new('ShaderNodeEmission'); em.inputs['Strength'].default_value = 1.0
    l.new(add.outputs[2], em.inputs['Color'])
    l.new(em.outputs[0], out.inputs['Surface'])
    RIM_NODES.append((rimc, add))
    return m

def flat(name, col, strength=1.0):
    m = bpy.data.materials.new(name); m.use_nodes = True
    n = m.node_tree.nodes; n.clear()
    out = n.new('ShaderNodeOutputMaterial'); em = n.new('ShaderNodeEmission')
    em.inputs['Color'].default_value = (*col, 1); em.inputs['Strength'].default_value = strength
    m.node_tree.links.new(em.outputs[0], out.inputs['Surface'])
    return m, em

def link(obj, coll):
    for c in obj.users_collection: c.objects.unlink(obj)
    coll.objects.link(obj)

def prim(kind, loc, scale=(1, 1, 1), rot=(0, 0, 0), mat=None, coll=None, smooth=True, **kw):
    f = {'sphere': bpy.ops.mesh.primitive_uv_sphere_add, 'cyl': bpy.ops.mesh.primitive_cylinder_add,
         'cone': bpy.ops.mesh.primitive_cone_add, 'cube': bpy.ops.mesh.primitive_cube_add,
         'torus': bpy.ops.mesh.primitive_torus_add, 'ico': bpy.ops.mesh.primitive_ico_sphere_add,
         'plane': bpy.ops.mesh.primitive_plane_add, 'circle': bpy.ops.mesh.primitive_circle_add}[kind]
    if kind == 'sphere': kw.setdefault('segments', 40); kw.setdefault('ring_count', 24)
    if kind in ('cyl', 'cone'): kw.setdefault('vertices', 32)
    f(location=loc, rotation=rot, **kw)
    o = bpy.context.active_object; o.scale = scale
    if mat: o.data.materials.append(mat)
    if smooth and kind not in ('cube', 'plane'): bpy.ops.object.shade_smooth()
    link(o, coll or LINES)
    return o

# ---------------- materials ----------------
SKIN = toon("skin", (1.0, 0.80, 0.68))
HAIR = toon("hair", (0.10, 0.62, 0.78))
JACKET = toon("jacket", (0.12, 0.14, 0.32))
SHIRT = toon("shirt", (0.95, 0.95, 1.0))
SCARF = toon("scarf", (0.90, 0.16, 0.18))
PANTS = toon("pants", (0.20, 0.20, 0.26))
GOLD = toon("trim", (1.0, 0.78, 0.25))
EYEW, _ = flat("eyewhite", (1, 1, 1))
IRIS, IRIS_EM = flat("iris", (0.05, 0.45, 0.65))
PUPIL, _ = flat("pupil", (0.02, 0.06, 0.15))
SHINE, _ = flat("shine", (1, 1, 1), 1.5)
DARK, _ = flat("dark", (0.10, 0.05, 0.10))
MOUTH, _ = flat("mouth", (0.55, 0.15, 0.2))
BLUSH, _ = flat("blush", (1.0, 0.55, 0.55))

# ---------------- character "Ren" (original) ----------------
CH = bpy.data.objects.new("char", None); sc.collection.objects.link(CH)
def P(o): o.parent = CH; return o

def skin_obj(name, verts, edges, radii, mat, coll=None, levels=2, parent=None):
    me = bpy.data.meshes.new(name); me.from_pydata(verts, edges, []); me.update()
    o = bpy.data.objects.new(name, me); (coll or LINES).objects.link(o)
    m = o.modifiers.new('skin', 'SKIN'); m.use_smooth_shade = True
    sv = me.skin_vertices[0].data
    for i, r in enumerate(radii):
        sv[i].radius = r if isinstance(r, tuple) else (r, r)
        sv[i].use_root = (i == 0)
    sd = o.modifiers.new('sub', 'SUBSURF'); sd.levels = levels; sd.render_levels = levels
    o.data.materials.append(mat)
    o.parent = parent or CH
    return o

def chain(pts, rad, mat, **kw):
    return skin_obj("chain", pts, [(i, i + 1) for i in range(len(pts) - 1)], rad, mat, **kw)

# --- legs: pelvis → hip → thigh → knee → calf → ankle (slight power stance) ---
for sx in (-1, 1):  # each leg its own chain (no branch node → no hull artifacts)
    chain([(sx * 0.1, 0, 0.97), (sx * 0.13, -0.005, 0.8), (sx * 0.16, -0.03, 0.62), (sx * 0.18, -0.05, 0.5),
           (sx * 0.19, -0.02, 0.38), (sx * 0.2, 0.0, 0.22), (sx * 0.2, 0.01, 0.1)],
          [(0.125, 0.12), (0.12, 0.115), (0.1, 0.1), (0.083, 0.085), (0.088, 0.09), (0.072, 0.074), (0.08, 0.08)], PANTS)
chain([(0, 0, 1.02), (0, 0, 0.9)], [(0.19, 0.13), (0.19, 0.125)], PANTS)  # hips
# --- sneakers: chain heel→toe + white sole ---
SHOE = toon("shoe", (0.85, 0.2, 0.2)); SOLE = toon("sole", (0.97, 0.97, 0.97))
for sx in (-1, 1):
    chain([(sx * 0.2, 0.06, 0.075), (sx * 0.2, 0.0, 0.08), (sx * 0.205, -0.08, 0.065), (sx * 0.205, -0.15, 0.05)],
          [(0.055, 0.06), (0.065, 0.07), (0.065, 0.055), (0.05, 0.04)], SHOE)
    chain([(sx * 0.2, 0.09, 0.022), (sx * 0.205, -0.19, 0.022)], [(0.06, 0.018), (0.055, 0.018)], SOLE, levels=1)
    chain([(sx * 0.2, 0.01, 0.13), (sx * 0.2, -0.02, 0.135)], [(0.075, 0.03), (0.07, 0.03)], SOLE, levels=1)  # sock cuff
# --- torso (jacket) ---
skin_obj("torso", [(0, 0, 0.98), (0, 0, 1.12), (0, 0, 1.3), (0, 0, 1.43), (0, 0, 1.52)],
         [(0, 1), (1, 2), (2, 3), (3, 4)],
         [(0.18, 0.13), (0.16, 0.115), (0.2, 0.13), (0.21, 0.125), (0.09, 0.08)], JACKET)
P(prim('cube', (0, -0.135, 1.2), (0.055, 0.012, 0.25), (math.radians(-3), 0, 0), mat=SHIRT))
P(prim('cube', (0, -0.15, 1.2), (0.008, 0.008, 0.25), (math.radians(-3), 0, 0), mat=GOLD, coll=NOLINE))
P(prim('cube', (0, -0.11, 0.98), (0.2, 0.06, 0.03), mat=DARK))  # belt
P(prim('cube', (0, -0.165, 0.98), (0.035, 0.01, 0.028), mat=GOLD))
P(prim('cyl', (0, 0, 1.6), (0.065, 0.06, 0.08), mat=SKIN, depth=2))

# --- hands: clenched fist built from finger chains (right-hand local frame, x>0 side) ---
def fist(sx, parent):
    """Wrist at origin, hand points down (-z), back of hand faces outward (+x*sx), thumb forward (-y)."""
    V = [(0, 0, 0), (0, 0, -0.045)]; E = [(0, 1)]; R = [(0.032, 0.038), (0.03, 0.05)]
    for k, y in enumerate((-0.03, -0.01, 0.01, 0.03)):
        ln = 1 - abs(k - 1.2) * 0.06
        pts = [(0.012, y, -0.09), (-0.012, y, -0.118 * ln), (-0.04, y, -0.115 * ln), (-0.048, y, -0.09 * ln)]
        b = len(V); V += pts
        rr = 0.0125 if k < 3 else 0.0105
        R += [rr * 1.05, rr, rr * 0.95, rr * 0.85]
        E += [(1, b)] + [(b + i, b + i + 1) for i in range(3)]
    b = len(V)  # thumb: base on palm side, wraps across the front of the fingers
    V += [(-0.015, -0.035, -0.02), (-0.035, -0.05, -0.055), (-0.05, -0.04, -0.08), (-0.052, -0.02, -0.092)]
    R += [0.018, 0.015, 0.0125, 0.011]
    E += [(1, b)] + [(b + i, b + i + 1) for i in range(3)]
    V = [(x * sx, y, z) for (x, y, z) in V]
    return skin_obj("fist", V, E, R, SKIN, parent=parent)

# --- arms: shoulder → elbow → wrist, sleeve cuff, fist ---
ARMS = []
for sx in (-1, 1):
    a = bpy.data.objects.new("shoulder", None); sc.collection.objects.link(a)
    a.parent = CH; a.location = (sx * 0.22, 0, 1.45)
    chain([(0, 0, 0), (sx * 0.05, 0.0, -0.14), (sx * 0.08, 0.03, -0.29), (sx * 0.1, 0.0, -0.44), (sx * 0.11, -0.03, -0.5)],
          [(0.085, 0.08), (0.07, 0.07), (0.06, 0.062), (0.055, 0.055), (0.062, 0.062)], JACKET, parent=a)
    cuff = prim('cyl', (sx * 0.112, -0.035, -0.52), (0.058, 0.058, 0.018), (0.05, sx * -0.15, 0), mat=GOLD, depth=2); cuff.parent = a
    h = fist(sx, a); h.location = (sx * 0.115, -0.04, -0.525); h.rotation_euler = (0.1, sx * -0.12, sx * 0.5); h.scale = (1.35, 1.35, 1.35)
    a.rotation_euler = (0, sx * 0.12, 0)
    ARMS.append((a, sx))

HEAD = bpy.data.objects.new("head", None); sc.collection.objects.link(HEAD)
HEAD.parent = CH; HEAD.location = (0, 0, 1.86); HEAD.scale = (1.12, 1.12, 1.12)
def Hd(o): o.parent = HEAD; return o
Hd(prim('sphere', (0, 0, 0), (0.29, 0.27, 0.31), mat=SKIN))
Hd(prim('sphere', (0, -0.1, -0.15), (0.17, 0.15, 0.13), mat=SKIN))  # jaw/chin
EYES = []
for sx in (-1, 1):
    e = bpy.data.objects.new("eye", None); sc.collection.objects.link(e)
    e.parent = HEAD; e.location = (sx * 0.105, -0.235, -0.03); e.rotation_euler = (0, 0, sx * -0.38)
    w = prim('sphere', (0, 0, 0), (0.075, 0.03, 0.095), mat=EYEW); w.parent = e
    i = prim('sphere', (sx * -0.008, -0.016, -0.008), (0.056, 0.022, 0.078), mat=IRIS, coll=NOLINE); i.parent = e
    p = prim('sphere', (sx * -0.008, -0.03, -0.012), (0.026, 0.012, 0.04), mat=PUPIL, coll=NOLINE); p.parent = e
    s1 = prim('sphere', (sx * 0.018, -0.042, 0.03), (0.018, 0.008, 0.022), mat=SHINE, coll=NOLINE); s1.parent = e
    s2 = prim('sphere', (sx * -0.025, -0.04, -0.045), (0.009, 0.006, 0.009), mat=SHINE, coll=NOLINE); s2.parent = e
    lid = prim('cube', (0, -0.012, 0.09), (0.085, 0.03, 0.012), mat=DARK); lid.parent = e
    lid.rotation_euler = (0, sx * -0.25, 0)
    brow = prim('cube', (sx * 0.005, -0.03, 0.15), (0.055, 0.01, 0.0065), mat=DARK); brow.parent = e
    brow.rotation_euler = (0, sx * 0.28, 0)
    Hd(prim('sphere', (sx * 0.16, -0.21, -0.12), (0.04, 0.01, 0.018), mat=BLUSH, coll=NOLINE))
    EYES.append((e, w, i, p, s1, s2, brow, sx))
MOUTH_O = Hd(prim('sphere', (0, -0.262, -0.17), (0.035, 0.012, 0.012), mat=MOUTH, coll=NOLINE))
Hd(prim('cone', (0, -0.275, -0.07), (0.6, 1, 1), (math.radians(80), 0, 0), mat=SKIN, radius1=0.022, radius2=0.0, depth=0.05))  # nose

# hair: cap + spikes
Hd(prim('sphere', (0, 0.04, 0.07), (0.31, 0.3, 0.29), mat=HAIR))
SPIKES = []
def spike(loc, direction, length, rad):
    d = Vector(direction).normalized()
    q = Vector((0, 0, 1)).rotation_difference(d)
    o = prim('cone', (0, 0, 0), mat=HAIR, radius1=rad, radius2=0.0, depth=length, vertices=12, smooth=False)
    o.rotation_mode = 'QUATERNION'; o.rotation_quaternion = q
    o.location = Vector(loc) + d * length * 0.5
    o.parent = HEAD
    SPIKES.append((o, Vector(o.location), q.copy(), random.random() * 6.28))
for i in range(9):
    a = math.radians(-100 + i * 25)
    spike((math.sin(a) * 0.18, 0.12 + math.cos(a) * 0.05, 0.22), (math.sin(a) * 0.9, 0.5, 0.75), 0.38 + random.random() * 0.12, 0.11)
for i in range(7):
    a = math.radians(-70 + i * 23)
    spike((math.sin(a) * 0.22, 0.2, 0.0 + abs(math.sin(a)) * 0.05), (math.sin(a) * 1.1, 0.9, -0.2), 0.32, 0.1)
for x, l in ((-0.17, 0.2), (-0.08, 0.24), (0.02, 0.22), (0.12, 0.23), (0.2, 0.18)):
    spike((x, -0.2, 0.22), (x * 0.6, -0.5, -1), l, 0.06)  # fringe
for sx in (-1, 1):
    spike((sx * 0.27, -0.06, 0.08), (sx * 0.25, -0.15, -1), 0.3, 0.06)  # sideburns

# scarf
P(prim('torus', (0, 0, 1.52), (1, 0.9, 0.7), mat=SCARF, major_radius=0.16, minor_radius=0.07))
SCARF_T = []
for k in range(2):
    s = prim('cube', (0.08 + k * 0.06, 0.15, 1.45), (0.06, 0.012, 0.22), mat=SCARF)
    SCARF_T.append((s, k)); s.parent = CH

# ---------------- environment ----------------
sky_m = bpy.data.materials.new("sky"); sky_m.use_nodes = True
n = sky_m.node_tree.nodes; n.clear(); lk = sky_m.node_tree.links
o = n.new('ShaderNodeOutputMaterial'); em = n.new('ShaderNodeEmission'); tc = n.new('ShaderNodeTexCoord')
sep = n.new('ShaderNodeSeparateXYZ'); rp = n.new('ShaderNodeValToRGB')
lk.new(tc.outputs['Generated'], sep.inputs[0]); lk.new(sep.outputs['Y'], rp.inputs[0])
cr = rp.color_ramp
cr.elements[0].position = 0.38; cr.elements[0].color = (1.0, 0.55, 0.2, 1)
cr.elements[1].position = 0.75; cr.elements[1].color = (0.18, 0.08, 0.35, 1)
cr.elements.new(0.5).color = (0.95, 0.3, 0.38, 1)
lk.new(rp.outputs['Color'], em.inputs['Color']); lk.new(em.outputs[0], o.inputs['Surface'])
prim('plane', (0, 40, 8), (60, 40, 1), (math.radians(90), 0, 0), mat=sky_m, coll=NOLINE)
SUN, SUN_EM = flat("sun", (1.0, 0.85, 0.55), 1.6)
prim('circle', (2.5, 39, 2.5), (5, 5, 5), (math.radians(90), 0, 0), mat=SUN, coll=NOLINE, fill_type='NGON', vertices=64)
HILL, _ = flat("hill", (0.22, 0.09, 0.28))
HILL2, _ = flat("hill2", (0.34, 0.14, 0.36))
for x, r, m in ((-14, 9, HILL2), (6, 11, HILL2), (16, 8, HILL2)):
    prim('sphere', (x, 30, -r * 0.55), (r, 3, r), mat=m, coll=NOLINE)
for x, r in ((-8, 7), (9, 7.5)):
    prim('sphere', (x, 18, -r * 0.6), (r, 3, r), mat=HILL, coll=NOLINE)
# ground: patchy toon greens (noise) so gaps between blades read as field, not flat colour
gm = bpy.data.materials.new("ground"); gm.use_nodes = True
gn = gm.node_tree.nodes; gn.clear(); gl = gm.node_tree.links
go = gn.new('ShaderNodeOutputMaterial'); ge_ = gn.new('ShaderNodeEmission')
tc2 = gn.new('ShaderNodeTexCoord'); nz = gn.new('ShaderNodeTexNoise'); nz.inputs['Scale'].default_value = 0.35
nz.inputs['Detail'].default_value = 3
gr = gn.new('ShaderNodeValToRGB'); gr.color_ramp.interpolation = 'CONSTANT'
gr.color_ramp.elements[0].color = (0.13, 0.30, 0.15, 1); gr.color_ramp.elements[1].position = 0.5
gr.color_ramp.elements[1].color = (0.20, 0.42, 0.20, 1)
gl.new(tc2.outputs['Object'], nz.inputs['Vector']); gl.new(nz.outputs['Fac'], gr.inputs[0])
gl.new(gr.outputs['Color'], ge_.inputs['Color']); gl.new(ge_.outputs[0], go.inputs['Surface'])
prim('cyl', (0, 0, -0.5), (30, 30, 0.5), mat=gm, coll=NOLINE, depth=2, vertices=96)

# grass field: ~60k curved tapered blades, root→tip colour gradient, per-blade hue jitter, wind via vertex update
import numpy as np
rng = np.random.default_rng(11)
NB = 60000
u = rng.random(NB)
gx = rng.uniform(-5.5, 5.5, NB)
gy = -3.8 + (u ** 1.6) * 14.0          # denser near camera
keep = (np.abs(gx) < 2.2 + (gy + 3.8) * 0.45)
gx, gy = gx[keep], gy[keep]; NB = len(gx)
rc = np.hypot(gx, gy)
hgt = rng.uniform(0.07, 0.22, NB) * (1 + 0.5 * np.clip((gy + 1) / 8, 0, 1))
hgt *= np.where(rc < 0.45, 0.35, 1.0)  # trampled around the feet
wid = rng.uniform(0.008, 0.016, NB)
yaw = rng.uniform(0, np.pi, NB)
lean = rng.uniform(-0.6, 0.6, NB); leanyaw = rng.uniform(0, 2 * np.pi, NB)
SEG = [0.0, 0.35, 0.7]; TW = [1.0, 0.75, 0.45]
nv_b = 2 * len(SEG) + 1
verts = np.zeros((NB, nv_b, 3), np.float32); hrel = np.zeros((NB, nv_b), np.float32)
ca, sa = np.cos(yaw), np.sin(yaw)
lx, ly = np.cos(leanyaw), np.sin(leanyaw)
for j, (hz, tw) in enumerate(zip(SEG + [1.0], TW + [0])):
    bend = lean * hz * hz * hgt
    cx_ = gx + lx * bend; cy_ = gy + ly * bend; cz = hgt * hz * (1 - 0.15 * lean ** 2)
    if j < len(SEG):
        for sgn, k in ((-1, 2 * j), (1, 2 * j + 1)):
            verts[:, k, 0] = cx_ + sgn * ca * wid * tw; verts[:, k, 1] = cy_ + sgn * sa * wid * tw; verts[:, k, 2] = cz
            hrel[:, k] = hz
    else:
        verts[:, -1, 0] = cx_; verts[:, -1, 1] = cy_; verts[:, -1, 2] = cz; hrel[:, -1] = 1
faces = []
for j in range(len(SEG) - 1):
    faces.append((2 * j, 2 * j + 1, 2 * j + 3, 2 * j + 2))
faces.append((2 * (len(SEG) - 1), 2 * (len(SEG) - 1) + 1, nv_b - 1))
off = (np.arange(NB) * nv_b)[:, None]
allf = [tuple(int(o_) + i for i in f) for o_ in off[:, 0] for f in faces]
gme = bpy.data.meshes.new("grass")
gme.vertices.add(NB * nv_b); gme.vertices.foreach_set('co', verts.reshape(-1))
gme.loops.add(sum(len(f) for f in allf)); gme.polygons.add(len(allf))
loop_start = np.cumsum([0] + [len(f) for f in allf[:-1]]); gme.polygons.foreach_set('loop_start', loop_start)
gme.loops.foreach_set('vertex_index', np.array([i for f in allf for i in f], np.int32))
gme.update(calc_edges=True)
# colours: root dark → tip light yellow-green, hue jitter per blade, warm sunset kiss on tips
jit = rng.uniform(-1, 1, NB)[:, None]
root = np.array([0.05, 0.16, 0.07]); tip = np.array([0.42, 0.72, 0.28]); warm = np.array([0.95, 0.72, 0.35])
col = root[None, None] + (tip - root)[None, None] * (hrel[..., None] ** 0.8)
col = col * (1 + 0.18 * jit[..., None]) + np.array([0.06, -0.02, -0.03]) * jit[..., None]
col = col * (1 - 0.25 * hrel[..., None] ** 3) + warm * 0.25 * hrel[..., None] ** 3
far = np.clip((gy - 2) / 9, 0, 1)[:, None, None]          # aerial perspective toward sunset haze
col = col * (1 - 0.45 * far) + np.array([0.55, 0.38, 0.45]) * 0.45 * far
ca_ = gme.color_attributes.new('gcol', 'FLOAT_COLOR', 'POINT')
rgba = np.concatenate([col.reshape(-1, 3), np.ones((NB * nv_b, 1))], 1).astype(np.float32)
ca_.data.foreach_set('color', rgba.reshape(-1))
GM = bpy.data.materials.new("grassm"); GM.use_nodes = True
nn = GM.node_tree.nodes; nn.clear(); ll = GM.node_tree.links
oo = nn.new('ShaderNodeOutputMaterial'); ee = nn.new('ShaderNodeEmission'); at = nn.new('ShaderNodeAttribute')
at.attribute_name = 'gcol'; ll.new(at.outputs['Color'], ee.inputs['Color']); ll.new(ee.outputs[0], oo.inputs['Surface'])
gme.materials.append(GM)
GRASS_O = bpy.data.objects.new("grass", gme); NOLINE.objects.link(GRASS_O)
G_BASE = verts.reshape(-1, 3).copy(); G_H = (hrel.reshape(-1) ** 2) * np.repeat(hgt, nv_b)
G_PH = np.repeat(gx * 1.3 + gy * 0.7, nv_b)
rdir = np.stack([gx, gy], 1) / np.maximum(rc, 0.1)[:, None]; G_RD = np.repeat(rdir, nv_b, 0)
G_FALL = np.repeat(np.exp(-rc / 1.6), nv_b)

def wind(t, power, burst_k):
    sway = (0.25 + 0.15 * np.sin(t * 2.1 + G_PH)) * np.sin(t * 3.3 + G_PH * 0.9) * G_H
    push = (0.9 * power * G_FALL + 1.6 * burst_k * G_FALL) * G_H * (1 + 0.2 * np.sin(t * 20 + G_PH * 3))
    co = G_BASE.copy()
    co[:, 0] += sway * 0.8 + push * G_RD[:, 0] * 3
    co[:, 1] += sway * 0.4 + push * G_RD[:, 1] * 3
    co[:, 2] -= (np.abs(push) * 1.2) * (G_H > 0)
    gme.vertices.foreach_set('co', co.reshape(-1)); gme.update()
# a few tiny wild flowers
FL1, _ = flat("fl1", (1.0, 0.95, 0.85)); FL2, _ = flat("fl2", (1.0, 0.85, 0.3))
for i in range(120):
    x = random.uniform(-3, 3); y = random.uniform(-2.5, 6)
    if math.hypot(x, y) < 0.6: continue
    prim('ico', (x, y, random.uniform(0.08, 0.17)), mat=random.choice((FL1, FL2)), coll=NOLINE, subdivisions=1, radius=0.012)

# ---------------- effects ----------------
aura_m = bpy.data.materials.new("aura"); aura_m.use_nodes = True
an = aura_m.node_tree.nodes; an.clear(); al = aura_m.node_tree.links
ao = an.new('ShaderNodeOutputMaterial'); mix = an.new('ShaderNodeMixShader')
tr = an.new('ShaderNodeBsdfTransparent'); aem = an.new('ShaderNodeEmission')
aem.inputs['Color'].default_value = (1.0, 0.82, 0.3, 1)
lw = an.new('ShaderNodeLayerWeight'); lw.inputs[0].default_value = 0.5
pw = an.new('ShaderNodeMath'); pw.operation = 'POWER'; pw.inputs[1].default_value = 3.0
al.new(lw.outputs['Facing'], pw.inputs[0])
mr = an.new('ShaderNodeMath'); mr.operation = 'MULTIPLY'
al.new(pw.outputs[0], mr.inputs[0])
al.new(mr.outputs[0], mix.inputs[0]); al.new(tr.outputs[0], mix.inputs[1]); al.new(aem.outputs[0], mix.inputs[2])
al.new(mix.outputs[0], ao.inputs['Surface'])
aura_m.blend_method = 'BLEND' if hasattr(aura_m, 'blend_method') else None
AURA = []
for k in range(2):
    a = prim('sphere', (0, 0, 1.1), (1, 1, 1), mat=aura_m, coll=NOLINE)
    AURA.append(a)
AURA_AMT = mr; AURA_EM = aem

RING, RING_EM = flat("ring", (1.0, 0.85, 0.4), 3.0)
RING_O = prim('torus', (0, 0, 0.02), mat=RING, coll=NOLINE, major_radius=1.0, minor_radius=0.03)

SPARK, _ = flat("spark", (1.0, 0.9, 0.5), 4.0)
SPARKS = []
for i in range(55):
    s = prim('ico', (0, 0, -5), mat=SPARK, coll=NOLINE, subdivisions=1, radius=1)
    SPARKS.append((s, random.random() * 6.28, 0.45 + random.random() * 0.9, random.random(), 0.6 + random.random()))
ROCK = toon("rock", (0.45, 0.38, 0.42))
ROCKS = []
for i in range(9):
    a = random.random() * 6.28; r = 0.7 + random.random() * 1.1
    s = prim('ico', (math.cos(a) * r, math.sin(a) * r, 0), mat=ROCK, subdivisions=1, smooth=False, radius=0.05 + random.random() * 0.07)
    s.scale = (random.uniform(0.7, 1.3), random.uniform(0.7, 1.3), random.uniform(0.5, 0.9))
    s.modifiers.new('d', 'DISPLACE').strength = 0.02
    ROCKS.append((s, a, r, random.random() * 0.5, random.random()))
PETAL, _ = flat("petal", (1.0, 0.72, 0.82))
PETALS = []
for i in range(45):
    p = prim('sphere', (0, 0, 0), (0.035, 0.012, 0.022), mat=PETAL, coll=NOLINE, segments=10, ring_count=6)
    PETALS.append((p, random.uniform(-2.2, 2.2), random.uniform(-2.0, 1.5), random.random(), random.random() * 6.28))

# ---------------- freestyle ----------------
vl = sc.view_layers[0]; fs = vl.freestyle_settings
for ls in list(fs.linesets): fs.linesets.remove(ls)
ls = fs.linesets.new("ink")
ls.select_by_collection = True; ls.collection = LINES
ls.select_silhouette = True; ls.select_border = True; ls.select_crease = True
fs.crease_angle = math.radians(120)
ls.linestyle.color = (0.08, 0.04, 0.12)
ls.linestyle.thickness = 1.0

# ---------------- camera ----------------
camd = bpy.data.cameras.new("cam"); camd.lens = 40
CAM = bpy.data.objects.new("cam", camd); sc.collection.objects.link(CAM); sc.camera = CAM

def ease(x): x = max(0, min(1, x)); return x * x * (3 - 2 * x)

def setup(f):
    t = f / FPS
    p = ease((f - 4) / 26)               # build-up 0→1 (frames 4–30)
    burst = f >= 34                      # full power after the flash
    power = 0.35 * p + (0.65 if burst else 0)
    # camera: push in, then pull back + shake on burst
    if not burst:
        k = ease(f / 34)
        d, h, tz = 4.6 - 1.6 * k, 1.55 + 0.15 * k, 1.35 + 0.35 * k
    else:
        k = ease((f - 34) / 20)
        d, h, tz = 3.2 + 1.8 * k, 1.75 - 0.55 * k, 1.75 - 0.45 * k
    sh = (0.012 + 0.03 * power) if f > 8 else 0
    rnd = random.Random(f)
    ang = math.radians(-8 + (f / NF) * 10)
    CAM.location = (math.sin(ang) * d + rnd.uniform(-sh, sh), -math.cos(ang) * d, h + rnd.uniform(-sh, sh))
    tgt = Vector((0, 0, tz)); dirv = tgt - Vector(CAM.location)
    CAM.rotation_euler = dirv.to_track_quat('-Z', 'Y').to_euler()
    # eyes: closed until f30, then snap open & glow
    open_ = 0.08 if f < 28 else min(1, 0.08 + (f - 28) / 3)
    for (e, w, i, pp, s1, s2, brow, sx) in EYES:
        e.scale = (1.3, 1.3, 1.3 * open_)
        brow.location.z = 0.15 - (0.025 if f >= 28 else 0)
        brow.rotation_euler = (0, sx * (0.28 + (0.18 if f >= 28 else 0)), 0)
    if f >= 30:
        IRIS_EM.inputs['Color'].default_value = (1.0, 0.75, 0.15, 1); IRIS_EM.inputs['Strength'].default_value = 2.2
    else:
        IRIS_EM.inputs['Color'].default_value = (0.05, 0.45, 0.65, 1); IRIS_EM.inputs['Strength'].default_value = 1.0
    MOUTH_O.scale = (0.035, 0.012, 0.012 if f < 34 else 0.04)
    # hair lifts with power
    for (o, base, q, ph) in SPIKES:
        lift = power * 0.06
        o.location = base + Vector((0, 0, lift * (0.5 + 0.5 * math.sin(t * 30 + ph))))
    for (o, k) in SCARF_T:
        sw = math.sin(t * 14 + k) * (0.2 + power)
        o.rotation_euler = (math.radians(-20 - 60 * power) + 0.2 * sw, 0, 0.3 * sw)
        o.location = (0.08 + k * 0.06, 0.17 + 0.2 * power, 1.42 + 0.1 * power)
    for (a, sx) in ARMS:
        a.rotation_euler = (0, sx * (0.12 + 0.1 * power), 0)
    wind(t, power, ease((f - 34) / 8) * (1 - ease((f - 50) / 22)) if burst else 0)
    CH.location.z = 0.0 + (0.04 * math.sin(t * 40) * power * 0.3)
    # rim colour shifts to gold with power
    for (rimc, add) in RIM_NODES:
        rimc.inputs[7].default_value = (1.0, 0.55 + 0.3 * power, 0.25 + 0.15 * power, 1)
        add.inputs['Factor'].default_value = 0.3 + 0.5 * power
    # aura shells
    for k, a in enumerate(AURA):
        pul = 1 + 0.06 * math.sin(t * 28 + k * 2)
        s = (0.05 + power * (0.8 + k * 0.25)) * pul
        a.scale = (s * 0.85, s * 0.75, s * 1.55)
        a.location = (0, 0, 1.05 + 0.1 * k)
        a.hide_render = power < 0.05
    AURA_AMT.inputs[1].default_value = 0.2 + 0.4 * power
    AURA_EM.inputs['Strength'].default_value = 1.2 + 1.3 * power
    RING_O.scale = [0.3 + 2.2 * power + (0.8 * ease((f - 34) / 10) if burst else 0)] * 2 + [1]
    RING_EM.inputs['Strength'].default_value = 3 * power
    RING_O.hide_render = power < 0.3
    for (s, a, r, ph, sp) in SPARKS:
        cyc = (t * sp * (0.6 + power * 1.6) + ph) % 1.0
        s.location = (math.cos(a + t) * r, math.sin(a + t) * r, cyc * 3.0)
        sz = 0.012 * power * (1 - cyc) * 1.6
        s.scale = (sz, sz, sz * 3)
        s.hide_render = sz < 0.001
    for (s, a, r, ph, sp) in ROCKS:
        z = 0.06 + max(0, power - 0.15) * (0.6 + ph * 1.4) + 0.05 * math.sin(t * 5 + a)
        s.location = (math.cos(a) * r, math.sin(a) * r, z)
        s.rotation_euler = (t * 2 + a, t * 1.5, 0)
    for (pt, x, y, ph, rs) in PETALS:
        z = 3.2 - ((t * 0.5 + ph * 3.2) % 3.4)
        blow = power * 1.2 * (t - 1.2) if burst else 0
        rr = Vector((x, y, 0)); rr.normalize()
        pt.location = (x + 0.15 * math.sin(t * 2 + rs) + rr.x * blow, y + rr.y * blow, z + blow * 0.3)
        pt.rotation_euler = (t * 3 + rs, t * 2, rs)

for f in range(F0, F1):
    setup(f)
    sc.frame_set(f)
    sc.render.filepath = os.path.join(OUT, f"f{f:04d}.png")
    bpy.ops.render.render(write_still=True)
    print("frame", f, flush=True)
