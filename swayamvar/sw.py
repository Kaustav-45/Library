"""Sita Swayamvar — cinematic stills. Original designs. Blender (bpy) + Cycles CPU.
Usage: python3 sw.py SHOT OUT.png [samples] [scale]
SHOT in: wide, bow, sita, lift, break, garland
"""
import bpy, bmesh, math, random, sys
from mathutils import Vector, Matrix, Quaternion

SHOT = sys.argv[1]; OUT = sys.argv[2]
SAMPLES = int(sys.argv[3]) if len(sys.argv) > 3 else 96
SCALE = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0
random.seed(5)

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
sc.cycles.samples = SAMPLES; sc.cycles.use_denoising = True
sc.cycles.max_bounces = 4; sc.cycles.diffuse_bounces = 2; sc.cycles.glossy_bounces = 2
sc.cycles.transmission_bounces = 2; sc.cycles.transparent_max_bounces = 8
sc.render.resolution_x = int(1920 * SCALE); sc.render.resolution_y = int(804 * SCALE)
sc.view_settings.view_transform = 'AgX'; sc.view_settings.look = 'AgX - Medium High Contrast'
sc.render.filepath = OUT
sc.view_settings.exposure = -0.6

# ---------------- materials ----------------
def pbsdf(name, col, rough=0.5, metal=0.0, sss=0.0, sheen=0.0, emit=None, es=0.0, coat=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs['Base Color'].default_value = (*col, 1)
    b.inputs['Roughness'].default_value = rough; b.inputs['Metallic'].default_value = metal
    if sss:
        b.inputs['Subsurface Weight'].default_value = sss
        b.inputs['Subsurface Radius'].default_value = (0.9, 0.35, 0.2)
        b.inputs['Subsurface Scale'].default_value = 0.012
    if sheen: b.inputs['Sheen Weight'].default_value = sheen; b.inputs['Sheen Tint'].default_value = (1, 0.9, 0.7, 1)
    if coat: b.inputs['Coat Weight'].default_value = coat
    if emit: b.inputs['Emission Color'].default_value = (*emit, 1); b.inputs['Emission Strength'].default_value = es
    return m

def emis(name, col, s):
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; nt.nodes.clear()
    o = nt.nodes.new('ShaderNodeOutputMaterial'); e = nt.nodes.new('ShaderNodeEmission')
    e.inputs[0].default_value = (*col, 1); e.inputs[1].default_value = s
    nt.links.new(e.outputs[0], o.inputs[0]); return m

GOLD = pbsdf("gold", (1.0, 0.72, 0.32), 0.22, 1.0)
GOLD_D = pbsdf("goldd", (0.85, 0.55, 0.22), 0.35, 1.0)
RUBY = pbsdf("ruby", (0.7, 0.02, 0.05), 0.08, coat=1)
EMER = pbsdf("emerald", (0.02, 0.45, 0.2), 0.08, coat=1)
PEARL = pbsdf("pearl", (0.95, 0.93, 0.88), 0.25, sheen=0.4, coat=0.6)
HAIR = pbsdf("hair", (0.015, 0.012, 0.012), 0.35, sheen=0.6)
WHITEH = pbsdf("whitehair", (0.85, 0.84, 0.8), 0.5, sheen=0.5)
EYEW = pbsdf("eyewhite", (0.92, 0.9, 0.88), 0.2)
IRIS = pbsdf("iris", (0.1, 0.05, 0.02), 0.1, coat=1)
KAJAL = pbsdf("kajal", (0.02, 0.015, 0.015), 0.5)
LIPS = pbsdf("lips", (0.55, 0.12, 0.12), 0.35)
LIPS_S = pbsdf("lips_s", (0.75, 0.08, 0.1), 0.25)
TILAK_R = pbsdf("tilakr", (0.85, 0.05, 0.03), 0.4)
TILAK_Y = pbsdf("tilaky", (1.0, 0.7, 0.1), 0.4)

def skin(name, col): return pbsdf(name, col, 0.45, sss=0.25)
def silk(name, col): return pbsdf(name, col, 0.38, sheen=0.6)

# marble floor with veins + inlay grid
def marble():
    m = bpy.data.materials.new("marble"); m.use_nodes = True
    nt = m.node_tree; n = nt.nodes; l = nt.links
    b = n["Principled BSDF"]; b.inputs['Roughness'].default_value = 0.12
    tc = n.new('ShaderNodeTexCoord')
    nz = n.new('ShaderNodeTexNoise'); nz.inputs['Scale'].default_value = 1.2; nz.inputs['Detail'].default_value = 10
    nz.inputs['Distortion'].default_value = 3.0
    rp = n.new('ShaderNodeValToRGB'); cr = rp.color_ramp
    cr.elements[0].position = 0.46; cr.elements[0].color = (0.62, 0.58, 0.55, 1)
    cr.elements[1].position = 0.52; cr.elements[1].color = (0.93, 0.9, 0.85, 1)
    l.new(tc.outputs['Object'], nz.inputs['Vector']); l.new(nz.outputs['Fac'], rp.inputs[0])
    ck = n.new('ShaderNodeTexChecker'); ck.inputs['Scale'].default_value = 0.5 * 2
    ck.inputs['Color1'].default_value = (1, 1, 1, 1); ck.inputs['Color2'].default_value = (0.55, 0.32, 0.25, 1)
    l.new(tc.outputs['Object'], ck.inputs['Vector'])
    mx = n.new('ShaderNodeMix'); mx.data_type = 'RGBA'; mx.blend_type = 'MULTIPLY'; mx.inputs['Factor'].default_value = 1
    l.new(rp.outputs['Color'], mx.inputs[6]); l.new(ck.outputs['Color'], mx.inputs[7])
    l.new(mx.outputs[2], b.inputs['Base Color'])
    return m

SANDSTONE = pbsdf("sandstone", (0.78, 0.45, 0.3), 0.75)
SANDLIGHT = pbsdf("sandlight", (0.92, 0.78, 0.62), 0.7)
WOOD = pbsdf("wood", (0.25, 0.12, 0.06), 0.5)
CARPET = pbsdf("carpet", (0.5, 0.03, 0.05), 0.9, sheen=1.0)
BOWWOOD = pbsdf("bowwood", (0.08, 0.05, 0.04), 0.3, coat=0.8, emit=(1.0, 0.55, 0.15), es=0.0)
MARIGOLD = pbsdf("marigold", (1.0, 0.42, 0.02), 0.7, sheen=0.5)
MARIGOLD_Y = pbsdf("marigoldy", (1.0, 0.7, 0.05), 0.7, sheen=0.5)
JASMINE = pbsdf("jasmine", (0.95, 0.95, 0.9), 0.6, sheen=0.5)
ROSE = pbsdf("rose", (0.7, 0.03, 0.08), 0.6, sheen=0.5)
LEAF = pbsdf("leaf", (0.06, 0.25, 0.05), 0.5)
FLAME = emis("flame", (1.0, 0.55, 0.15), 25)
FLASH = emis("flash", (1.0, 0.85, 0.55), 60)

def link(o, coll=None):
    for c in o.users_collection: c.objects.unlink(o)
    (coll or sc.collection).objects.link(o)

def prim(kind, loc, scale=(1, 1, 1), rot=(0, 0, 0), mat=None, smooth=True, **kw):
    f = {'sphere': bpy.ops.mesh.primitive_uv_sphere_add, 'cyl': bpy.ops.mesh.primitive_cylinder_add,
         'cone': bpy.ops.mesh.primitive_cone_add, 'cube': bpy.ops.mesh.primitive_cube_add,
         'torus': bpy.ops.mesh.primitive_torus_add, 'ico': bpy.ops.mesh.primitive_ico_sphere_add,
         'plane': bpy.ops.mesh.primitive_plane_add}[kind]
    if kind == 'sphere': kw.setdefault('segments', 32); kw.setdefault('ring_count', 16)
    if kind in ('cyl', 'cone'): kw.setdefault('vertices', 32)
    if kind == 'torus': kw.setdefault('major_segments', 48); kw.setdefault('minor_segments', 12)
    f(location=loc, rotation=rot, **kw)
    o = bpy.context.active_object; o.scale = scale
    if mat: o.data.materials.append(mat)
    if smooth and kind not in ('cube', 'plane'):
        for p in o.data.polygons: p.use_smooth = True
    return o

def skin_obj(verts, edges, radii, mat, levels=2):
    me = bpy.data.meshes.new("sk"); me.from_pydata([tuple(v) for v in verts], edges, []); me.update()
    o = bpy.data.objects.new("sk", me); sc.collection.objects.link(o)
    m = o.modifiers.new('skin', 'SKIN'); m.use_smooth_shade = True
    sv = me.skin_vertices[0].data
    for i, r in enumerate(radii):
        sv[i].radius = r if isinstance(r, tuple) else (r, r); sv[i].use_root = (i == 0)
    s = o.modifiers.new('sub', 'SUBSURF'); s.levels = levels; s.render_levels = levels
    o.data.materials.append(mat); return o

def chain(pts, rad, mat, levels=2):
    return skin_obj(pts, [(i, i + 1) for i in range(len(pts) - 1)], rad, mat, levels)

def align_q(a, b):  # rotation taking +Z to direction b-a
    return Vector((0, 0, 1)).rotation_difference((Vector(b) - Vector(a)).normalized())

def ring_on(center, axis, R, r, mat):
    o = prim('torus', center, mat=mat, major_radius=R, minor_radius=r)
    o.rotation_mode = 'QUATERNION'; o.rotation_quaternion = Vector((0, 0, 1)).rotation_difference(Vector(axis).normalized())
    return o

def ik(a, c, l1, l2, pole):
    a, c, pole = Vector(a), Vector(c), Vector(pole)
    d = c - a; dist = min(d.length, l1 + l2 - 1e-3); dn = d.normalized()
    x = (l1 * l1 - l2 * l2 + dist * dist) / (2 * dist); h = math.sqrt(max(l1 * l1 - x * x, 0))
    p = (pole - dn * pole.dot(dn)).normalized()
    return a + dn * x + p * h, a + dn * dist

def flower_mesh(points, mats_cycle, rad=0.035, name="flowers"):
    """One mesh of many icospheres (marigold/jasmine beads), material per bead."""
    me = bpy.data.meshes.new(name); bm = bmesh.new()
    for m in mats_cycle: me.materials.append(m)
    for i, p in enumerate(points):
        r = rad * random.uniform(0.85, 1.15)
        ret = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=r, matrix=Matrix.Translation(p))
        mi = i % len(mats_cycle)
        for f in {f for v in ret['verts'] for f in v.link_faces}: f.material_index = mi; f.smooth = True
    bm.to_mesh(me); bm.free()
    o = bpy.data.objects.new(name, me); sc.collection.objects.link(o)
    d = o.modifiers.new('d', 'DISPLACE'); tx = bpy.data.textures.new("pet", 'CLOUDS'); tx.noise_scale = 0.015
    d.texture = tx; d.strength = rad * 0.35
    return o

def catenary(a, b, sag, n):
    a, b = Vector(a), Vector(b)
    return [a.lerp(b, t) - Vector((0, 0, sag * 4 * t * (1 - t))) for t in [i / (n - 1) for i in range(n)]]

# ---------------- humans ----------------
class H:
    pass

def human(loc, rot, cfg):
    """cfg: skin, gender, outfit colours, pose dict {lhand, rhand, lpalm, rpalm, grip, sit}, headwear."""
    M = Matrix.Translation(Vector(loc)) @ Matrix.Rotation(rot, 4, 'Z')
    R3 = Matrix.Rotation(rot, 3, 'Z')
    T = lambda v: M @ Vector(v)
    TV = lambda v: R3 @ Vector(v)
    h = H(); h.T = T
    S = cfg['skin']; fem = cfg.get('fem', False); sit = cfg.get('sit', False)
    k = cfg.get('scale', 1.0)
    T0 = T
    T = lambda v: T0(Vector(v) * k)
    hip_z = 0.5 if sit else 0.95
    # legs
    for sx in (-1, 1):
        hip = Vector((sx * 0.095, 0, hip_z))
        if sit: knee = Vector((sx * 0.13, -0.45, 0.52)); ank = Vector((sx * 0.13, -0.5, 0.09))
        else:
            ank = Vector((sx * 0.12, -0.0, 0.085)); knee, _ = ik(hip, ank, 0.44, 0.43, (0, -1, 0))
        toe = ank + Vector((sx * 0.01, -0.17, -0.06))
        chain([T(hip), T(hip.lerp(knee, 0.5)), T(knee), T(knee.lerp(ank, 0.5)), T(ank)],
              [0.085 * k, 0.075 * k, 0.055 * k, 0.055 * k, 0.04 * k], S)
        chain([T(ank + Vector((0, 0.03, -0.03))), T(ank.lerp(toe, 0.6)), T(toe)], [(0.035 * k, 0.03 * k), (0.042 * k, 0.025 * k), (0.035 * k, 0.018 * k)], S)
        ring_on(T(ank + Vector((0, 0, 0.01))), TV((0, 0, 1)), 0.045 * k, 0.006 * k, GOLD)  # anklet
        if not fem:  # dhoti: silk legs to mid-calf, wide
            chain([T(hip + Vector((0, 0, 0.1))), T(hip), T(knee + Vector((0, 0, 0.02))), T(knee.lerp(ank, 0.45))],
                  [0.13 * k, 0.12 * k, 0.1 * k, 0.085 * k], cfg['lower'])
    if not fem:
        chain([T((0, 0, hip_z + 0.16)), T((0, 0, hip_z - 0.02))], [(0.185 * k, 0.13 * k), (0.19 * k, 0.13 * k)], cfg['lower'])
        chain([T((0.0, -0.12, hip_z + 0.05)), T((0.0, -0.13 if not sit else -0.4, hip_z - (0.35 if not sit else 0.05)))],
              [(0.06 * k, 0.015 * k), (0.07 * k, 0.012 * k)], cfg['lower'])  # front pleats
        ring_on(T((0, 0, hip_z + 0.15)), TV((0, 0, 1)), 0.165 * k, 0.018 * k, cfg.get('sash', GOLD))  # waist sash
    else:
        # saree skirt with pleats (lathe)
        me = bpy.data.meshes.new("skirt"); bm = bmesh.new(); rings = []
        zs = [hip_z + 0.12 - i * (hip_z + 0.08) / 14 for i in range(15)]
        for j, z in enumerate(zs):
            t = j / 14; rr = []
            for i in range(64):
                a = i / 64 * 2 * math.pi
                rad = (0.15 + 0.2 * t ** 1.3) * (1 + (0.025 + 0.06 * t) * math.sin(a * 14) * (1 if math.sin(a) < 0 else 0.4))
                rr.append(bm.verts.new(T((math.cos(a) * rad, math.sin(a) * rad * 0.85, max(z, 0.01)))))
            rings.append(rr)
        for j in range(14):
            for i in range(64):
                f = bm.faces.new((rings[j][i], rings[j][(i + 1) % 64], rings[j + 1][(i + 1) % 64], rings[j + 1][i])); f.smooth = True
        bm.to_mesh(me); bm.free(); o = bpy.data.objects.new("skirt", me); sc.collection.objects.link(o)
        o.data.materials.append(cfg['lower']); o.modifiers.new('s', 'SOLIDIFY').thickness = 0.008
        for zz, rr_ in ((0.06, 0.345), (0.11, 0.335)):
            ring_on(T((0, 0, zz)), TV((0, 0, 1)), rr_ * k, 0.012 * k, GOLD_D).scale = (1, 0.85, 1)  # zari border
    # torso
    if fem:
        chain([T((0, 0, hip_z + 0.1)), T((0, 0, 1.15)), T((0, 0, 1.22))], [(0.15 * k, 0.11 * k), (0.135 * k, 0.1 * k), (0.15 * k, 0.11 * k)], S)
        chain([T((0, 0, 1.2)), T((0, 0, 1.32)), T((0, 0, 1.42)), T((0, 0, 1.5))],
              [(0.16 * k, 0.12 * k), (0.175 * k, 0.13 * k), (0.17 * k, 0.11 * k), (0.12 * k, 0.08 * k)], cfg['upper'])
        # pallu across chest and over left shoulder, flowing down the back
        chain([T((0.15, -0.08, 1.05)), T((0.05, -0.135, 1.22)), T((-0.08, -0.125, 1.38)), T((-0.16, -0.02, 1.5)),
               T((-0.17, 0.12, 1.4)), T((-0.2, 0.17, 1.05)), T((-0.22, 0.2, 0.65))],
              [(0.1 * k, 0.012 * k), (0.11 * k, 0.012 * k), (0.1 * k, 0.012 * k), (0.07 * k, 0.015 * k), (0.12 * k, 0.012 * k), (0.15 * k, 0.012 * k), (0.17 * k, 0.012 * k)], cfg['lower'])
    else:
        top = cfg.get('top')
        chain([T((0, 0, hip_z + 0.12)), T((0, 0, hip_z + 0.3)), T((0, 0, hip_z + 0.45)), T((0, 0, hip_z + 0.53)), T((0, 0, hip_z + 0.6))],
              [(0.155 * k, 0.11 * k), (0.165 * k, 0.11 * k), (0.2 * k, 0.12 * k), (0.21 * k, 0.12 * k), (0.11 * k, 0.09 * k)], top or S)
        if cfg.get('uttariya'):  # shawl from left shoulder across to right hip
            chain([T((0.17, -0.02, hip_z + 0.56)), T((0.1, -0.13, hip_z + 0.42)), T((-0.06, -0.13, hip_z + 0.25)),
                   T((-0.18, -0.06, hip_z + 0.12)), T((-0.22, 0.02, hip_z - 0.15))],
                  [(0.07 * k, 0.012 * k), (0.08 * k, 0.012 * k), (0.08 * k, 0.012 * k), (0.07 * k, 0.014 * k), (0.06 * k, 0.012 * k)], cfg['uttariya'])
    chest = hip_z + (0.5 if not fem else 0.55 - (0.45 if sit else 0))
    neck_b = Vector((0, 0, (1.5 if not sit else 1.05) if fem else hip_z + 0.6))
    if fem and sit: neck_b = Vector((0, 0, 1.05))
    head_c = neck_b + Vector((0, 0, 0.2))
    chain([T(neck_b - Vector((0, 0, 0.02))), T(neck_b + Vector((0, 0.01, 0.1)))], [0.055 * k, 0.05 * k], S)
    h.neck = T(neck_b + Vector((0, 0, 0.03))); h.head = T(head_c); h.chest = T(neck_b - Vector((0, 0.08, 0.2)))
    # jewellery on chest
    for i, (dz, R_, rr, mat) in enumerate(((0.0, 0.09, 0.012, GOLD), (-0.06, 0.12, 0.009, PEARL), (-0.11, 0.14, 0.01, GOLD))):
        o = ring_on(T(neck_b + Vector((0, -0.01, dz))), TV((0, 0.45 + i * 0.15, 1)), R_ * k, rr * k, mat); o.scale = (1, 0.8, 1)
    prim('sphere', T(neck_b + Vector((0, -0.13, -0.16))), (0.022 * k, 0.012 * k, 0.03 * k), mat=RUBY)
    # arms + hands (IK)
    sh_z = neck_b.z - 0.06
    pose = cfg.get('pose', {})
    for sx, side in ((1, 'l'), (-1, 'r')):
        sh = Vector((sx * 0.19 * (0.9 if fem else 1), 0, sh_z))
        hand = Vector(pose.get(side + 'hand', (sx * 0.24, -0.02, sh_z - 0.58 if not sit else sh_z - 0.4)))
        if sit and side + 'hand' not in pose: hand = Vector((sx * 0.24, -0.35, hip_z + 0.15))
        el, wr = ik(sh, hand, 0.29, 0.26, pose.get(side + 'pole', (sx * 0.4, 0.6, -0.3)))
        mats = cfg.get('sleeve', S)
        chain([T(sh), T(sh.lerp(el, 0.5)), T(el), T(el.lerp(wr, 0.5)), T(wr)],
              [(0.06 * k, 0.06 * k), 0.052 * k, 0.042 * k, 0.04 * k, 0.032 * k], mats)
        if mats is not S:  # short sleeve: skin forearm on top
            chain([T(sh.lerp(el, 0.6)), T(el), T(el.lerp(wr, 0.5)), T(wr)], [0.044 * k, 0.041 * k, 0.04 * k, 0.032 * k], S)
        ring_on(T(sh.lerp(el, 0.45)), TV(el - sh), 0.055 * k, 0.009 * k, GOLD)  # armband
        for b_ in (0.86, 0.92):
            ring_on(T(el.lerp(wr, b_)), TV(wr - el), 0.04 * k, 0.007 * k, GOLD)  # bangles
        fdir = (wr - el).normalized() if side + 'fdir' not in pose else Vector(pose[side + 'fdir']).normalized()
        palm = Vector(pose.get(side + 'palm', (-sx, 0, 0)))
        make_hand(T, TV, wr, fdir, palm, sx, pose.get(side + 'grip', False), S, k)
        setattr(h, side + 'hand', T(wr + fdir * 0.08))
    make_head(T, TV, head_c, cfg, k)
    return h

def make_hand(T, TV, wr, fdir, palm, sx, grip, S, k):
    z = -fdir; x = (palm - z * palm.dot(z)).normalized(); y = z.cross(x)
    B = Matrix((x, y, z)).transposed()
    L = lambda v: T(wr + B @ Vector(v))
    V = [L((0, 0, 0)), L((0, 0, -0.045))]; E = [(0, 1)]; R = [(0.02 * k, 0.032 * k), (0.018 * k, 0.042 * k)]
    for i, yy in enumerate((-0.027, -0.009, 0.009, 0.026)):
        ln = (0.95, 1.0, 0.97, 0.82)[i]
        if grip: pts = [(0.0, yy, -0.085), (0.02, yy, -0.11 * ln), (0.045, yy, -0.11 * ln), (0.05, yy, -0.09 * ln)]
        else: pts = [(0.0, yy, -0.085), (0.008, yy, -0.115 * ln), (0.014, yy, -0.14 * ln), (0.016, yy, -0.16 * ln)]
        b = len(V); V += [L(p) for p in pts]; rr = 0.0095 * k if i < 3 else 0.0082 * k
        R += [rr, rr, rr * 0.93, rr * 0.8]; E += [(1, b)] + [(b + j, b + j + 1) for j in range(3)]
    ts = -sx
    tp = [(0.012, ts * 0.03, -0.02), (0.03, ts * 0.05, -0.045), (0.045, ts * 0.045 if grip else ts * 0.06, -0.068), (0.052, ts * 0.025 if grip else ts * 0.065, -0.085)]
    b = len(V); V += [L(p) for p in tp]; R += [0.014 * k, 0.012 * k, 0.0105 * k, 0.009 * k]
    E += [(1, b)] + [(b + j, b + j + 1) for j in range(3)]
    skin_obj(V, E, R, S)
    ring_on(L((0, 0, -0.088)), B @ Vector((0, 1, 0)), 0.011 * k, 0.003 * k, GOLD)  # finger ring

def make_head(T, TV, c, cfg, k):
    S = cfg['skin']; fem = cfg.get('fem', False)
    P = lambda v: T(c + Vector(v))
    hd = prim('sphere', P((0, 0, 0)), (0.098 * k, 0.108 * k, 0.122 * k), mat=S)
    hd.rotation_euler = (0, 0, cfg_rot(cfg))
    prim('sphere', P((0, -0.035, -0.065)), (0.072 * k, 0.07 * k, 0.06 * k), mat=S)  # jaw
    for sx in (-1, 1):
        prim('sphere', P((sx * 0.072, -0.065, -0.035)), (0.03 * k, 0.03 * k, 0.03 * k), mat=S)  # cheeks
        prim('sphere', P((sx * 0.097, 0.005, -0.005)), (0.012 * k, 0.022 * k, 0.03 * k), mat=S)  # ears
        prim('sphere', P((sx * 0.1, -0.005, -0.045)), (0.01 * k,) * 3, mat=GOLD)  # earring
        prim('cone', P((sx * 0.1, -0.005, -0.075)), (k, k, k), mat=GOLD, radius1=0.016, radius2=0.004, depth=0.03)
        # eyes: almond white, iris, highlight, kajal, brow
        ex = sx * 0.039
        prim('sphere', P((ex, -0.089, 0.012)), (0.024 * k, 0.012 * k, 0.012 * k), mat=EYEW)
        prim('sphere', P((ex - sx * 0.002, -0.0995, 0.011)), (0.0105 * k, 0.004 * k, 0.0105 * k), mat=IRIS)
        prim('sphere', P((ex - sx * 0.005, -0.1035, 0.016)), (0.003 * k, 0.0015 * k, 0.003 * k), mat=EYEW)
        o = prim('sphere', P((ex, -0.098, 0.022)), (0.027 * k, 0.006 * k, 0.0035 * k), mat=KAJAL); o.rotation_euler = (0, sx * -0.12, 0)
        o = prim('sphere', P((ex + sx * 0.004, -0.098, 0.048)), (0.026 * k, 0.006 * k, 0.0045 * k), mat=HAIR if not cfg.get('old') else WHITEH)
        o.rotation_euler = (0, sx * -0.15, 0)
    prim('sphere', P((0, -0.105, -0.018)), (0.013 * k, 0.018 * k, 0.03 * k), mat=S)  # nose
    prim('sphere', P((0, -0.115, -0.036)), (0.014 * k, 0.011 * k, 0.01 * k), mat=S)
    lip = LIPS_S if fem else LIPS
    prim('sphere', P((0, -0.101, -0.063)), (0.024 * k, 0.008 * k, 0.0055 * k), mat=lip)
    prim('sphere', P((0, -0.099, -0.072)), (0.02 * k, 0.008 * k, 0.0065 * k), mat=lip)
    if fem:
        prim('sphere', P((0, -0.104, 0.052)), (0.006 * k, 0.003 * k, 0.006 * k), mat=TILAK_R)  # bindi
    else:
        prim('sphere', P((0, -0.102, 0.065)), (0.005 * k, 0.003 * k, 0.022 * k), mat=TILAK_R)
        for sx in (-1, 1):
            o = prim('sphere', P((sx * 0.01, -0.1, 0.068)), (0.0025 * k, 0.002 * k, 0.02 * k), mat=TILAK_Y); o.rotation_euler = (0, sx * 0.2, 0)
    # hair
    hm = WHITEH if cfg.get('old') else HAIR
    prim('sphere', P((0, 0.012, 0.022)), (0.104 * k, 0.11 * k, 0.118 * k), mat=hm)
    if cfg.get('jata'):
        prim('sphere', P((0, 0.0, 0.14)), (0.06 * k, 0.06 * k, 0.07 * k), mat=pbsdf("jata", (0.35, 0.3, 0.25), 0.8))
        chain([P((0, -0.07, -0.08)), P((0, -0.1, -0.2)), P((0, -0.08, -0.36))], [(0.07 * k, 0.04 * k), (0.06 * k, 0.03 * k), (0.02 * k, 0.015 * k)], WHITEH)
        for sx in (-1, 1): prim('sphere', P((sx * 0.025, -0.1, -0.07)), (0.03 * k, 0.012 * k, 0.012 * k), mat=WHITEH)  # moustache
    if cfg.get('beard'):
        chain([P((0, -0.08, -0.07)), P((0, -0.095, -0.15))], [(0.06 * k, 0.04 * k), (0.03 * k, 0.025 * k)], WHITEH)
    if fem:
        o = prim('sphere', P((0, 0.11, -0.03)), (0.055 * k, 0.045 * k, 0.05 * k), mat=HAIR)  # bun
        ring_on(P((0, 0.12, -0.03)), TV((0, 1, 0.1)), 0.05 * k, 0.012 * k, JASMINE)  # gajra
        chain([P((0, 0.1, -0.06)), P((0, 0.12, -0.25)), P((0, 0.11, -0.5)), P((0, 0.11, -0.75))], [0.03 * k, 0.028 * k, 0.022 * k, 0.012 * k], HAIR)
        prim('sphere', P((0, -0.105, 0.09)), (0.012 * k, 0.005 * k, 0.014 * k), mat=GOLD)  # maang tikka
        chain([P((0, -0.08, 0.13)), P((0, -0.103, 0.1))], [0.0025 * k, 0.0025 * k], GOLD, levels=1)
        prim('sphere', P((0, -0.108, 0.088)), (0.006 * k, 0.003 * k, 0.007 * k), mat=RUBY)
        prim('sphere', P((-0.026, -0.103, -0.028)), (0.004 * k,) * 3, mat=GOLD)  # nose stud
    elif not cfg.get('jata'):
        chain([P((0, 0.07, -0.02)), P((0, 0.1, -0.12)), P((0, 0.08, -0.22))], [(0.1 * k, 0.05 * k), (0.11 * k, 0.04 * k), (0.1 * k, 0.025 * k)], hm)
    crown = cfg.get('crown')
    if crown:
        ring_on(P((0, 0.0, 0.085)), TV((0, -0.25, 1)), 0.1 * k, 0.014 * k, GOLD)
        tall = 0.26 if crown == 'tall' else 0.13
        prim('cone', P((0, 0.01, 0.1 + tall / 2)), (k, k * 0.95, k), mat=GOLD, radius1=0.092, radius2=0.035, depth=tall)
        for i in range(4):
            ring_on(P((0, 0.01, 0.12 + i * tall / 4.5)), TV((0, 0, 1)), (0.088 - i * 0.012) * k, 0.006 * k, GOLD_D)
        prim('sphere', P((0, 0.01, 0.1 + tall + 0.02)), (0.025 * k,) * 3, mat=GOLD)
        prim('cone', P((0, 0.01, 0.1 + tall + 0.06)), (k, k, k), mat=GOLD, radius1=0.012, radius2=0, depth=0.06)
        for i in range(7):
            a = math.radians(-60 + i * 20)
            prim('sphere', P((math.sin(a) * 0.098, -math.cos(a) * 0.098 + 0.01, 0.13)), (0.009 * k,) * 3, mat=RUBY if i % 2 else EMER)
        prim('sphere', P((0, -0.085, 0.2 if crown == 'tall' else 0.16)), (0.022 * k, 0.01 * k, 0.03 * k), mat=RUBY)
    if cfg.get('turban'):
        prim('sphere', P((0, 0.01, 0.08)), (0.115 * k, 0.12 * k, 0.085 * k), mat=cfg['turban'])
        prim('sphere', P((0, -0.09, 0.12)), (0.015 * k, 0.008 * k, 0.02 * k), mat=RUBY)
        prim('cone', P((0.01, -0.07, 0.19)), (k, k, k), (-0.3, 0.1, 0), mat=WHITEH, radius1=0.015, radius2=0.0, depth=0.12)
    if fem and cfg.get('tiara'):
        ring_on(P((0, 0.005, 0.07)), TV((0, -0.5, 1)), 0.1 * k, 0.006 * k, GOLD)

def cfg_rot(cfg): return 0

# ---------------- hall ----------------
def hall(bow_state='rest'):
    fl = prim('plane', (0, 6, 0), (14, 20, 1), mat=marble(), smooth=False)
    prim('cube', (0, 3, 0.006), (1.1, 9, 0.006), mat=CARPET)
    for sx in (-1, 1): prim('cube', (sx * 1.1, 3, 0.008), (0.06, 9, 0.006), mat=GOLD_D)
    # pillars
    for sx in (-1, 1):
        for y in range(-4, 18, 4):
            x = sx * 5.2
            prim('cube', (x, y, 0.3), (0.55, 0.55, 0.3), mat=SANDSTONE)
            prim('cube', (x, y, 0.65), (0.45, 0.45, 0.06), mat=SANDLIGHT)
            o = prim('cyl', (x, y, 3.2), (0.34, 0.34, 2.5), mat=SANDSTONE, vertices=16, depth=2); o.data.polygons.foreach_set('use_smooth', [False] * len(o.data.polygons))
            for z in (1.0, 2.6, 4.2, 5.4): prim('cyl', (x, y, z), (0.37, 0.37, 0.05), mat=GOLD_D, vertices=16, depth=2)
            prim('cone', (x, y, 5.95), mat=SANDLIGHT, radius1=0.36, radius2=0.6, depth=0.5, vertices=16)
            prim('cube', (x, y, 6.3), (0.65, 0.65, 0.12), mat=SANDSTONE)
            # garland swags to next pillar + hanging strands
            if y + 4 < 18:
                pts = catenary((x, y, 5.6), (x, y + 4, 5.6), 0.9, 70)
                flower_mesh(pts, [MARIGOLD, MARIGOLD, MARIGOLD_Y], 0.045)
                for yy in (y + 1.3, y + 2.7):
                    flower_mesh([Vector((x, yy, 5.1 - i * 0.07)) for i in range(18)], [MARIGOLD, JASMINE], 0.035)
    prim('cube', (0, 6, 6.6), (9.5, 13, 0.15), mat=WOOD)
    for y in range(-4, 20, 2): prim('cube', (0, y, 6.4), (9.5, 0.12, 0.1), mat=GOLD_D)
    # side walls with tall arched windows
    for sx in (-1, 1):
        for y in range(-6, 20, 3):
            prim('cube', (sx * 8.5, y, 3.4), (0.3, 0.6, 3.4), mat=SANDLIGHT)
            prim('cube', (sx * 8.5, y + 1.5, 6.0), (0.3, 1.0, 0.9), mat=SANDLIGHT)
            o = prim('cyl', (sx * 8.5, y + 1.5, 5.1), (0.9, 0.9, 0.31), (0, math.radians(90), 0), mat=SANDLIGHT, vertices=32, depth=2)
            o.scale = (0.31, 0.9, 0.9)
    # back wall with big arch showing sunset sky
    for sx in (-1, 1): prim('cube', (sx * 6, 19, 3.4), (3.5, 0.4, 3.4), mat=SANDLIGHT)
    prim('cube', (0, 19, 6.0), (2.6, 0.4, 0.9), mat=SANDLIGHT)
    # Janaka dais and throne
    for i in range(3): prim('cube', (0, 15.5 + i * 0.4, 0.12 + i * 0.24), (3.2 - i * 0.4, 1.6 - i * 0.3, 0.12), mat=SANDLIGHT if i % 2 == 0 else SANDSTONE)
    throne(Vector((0, 16.4, 0.72)), 1.2)
    prim('cyl', (0, 16.4, 3.4), (1.2, 1.2, 0.05), mat=pbsdf("chhatra", (0.95, 0.9, 0.75), 0.6, sheen=0.5), depth=2)
    prim('cyl', (0, 16.6, 2.2), (0.03, 0.03, 1.2), mat=GOLD, depth=2)
    flower_mesh([Vector((math.cos(a) * 1.2, 16.4 + math.sin(a) * 1.2, 3.33)) for a in [i / 60 * 2 * math.pi for i in range(60)]], [PEARL], 0.03)
    # lamps (tall brass diya stands) along carpet
    for sx in (-1, 1):
        for y in (-1, 3, 9, 13):
            x = sx * 2.0
            prim('cyl', (x, y, 0.06), (0.25, 0.25, 0.06), mat=GOLD_D, depth=2)
            prim('cyl', (x, y, 0.75), (0.035, 0.035, 0.7), mat=GOLD_D, depth=2)
            for z, r in ((0.6, 0.12), (1.0, 0.16), (1.4, 0.2)):
                prim('cyl', (x, y, z), (r, r, 0.015), mat=GOLD, depth=2)
                for a in range(0, 360, 60):
                    fx, fy = x + math.cos(math.radians(a)) * r * 0.85, y + math.sin(math.radians(a)) * r * 0.85
                    o = prim('sphere', (fx, fy, z + 0.04), (0.012, 0.012, 0.03), mat=FLAME, segments=8, ring_count=6)
            l = bpy.data.lights.new("lamp", 'POINT'); l.energy = 30; l.color = (1.0, 0.6, 0.3); l.shadow_soft_size = 0.2
            lo = bpy.data.objects.new("lamp", l); lo.location = (x, y, 1.6); sc.collection.objects.link(lo)
    # bow pedestal
    for i in range(3):
        prim('cube', (0, 6.5, 0.1 + i * 0.2), (1.9 - i * 0.2, 0.7 - i * 0.12, 0.1), mat=SANDSTONE if i % 2 == 0 else SANDLIGHT)
        prim('cube', (0, 6.5 - (0.7 - i * 0.12), 0.18 + i * 0.2), (1.9 - i * 0.2, 0.012, 0.012), mat=GOLD)
    flower_mesh([Vector((math.cos(a) * 1.95, 6.5 + math.sin(a) * 0.75, 0.04)) for a in [i / 120 * 2 * math.pi for i in range(120)]], [MARIGOLD, ROSE, JASMINE], 0.04)
    for x in (-1.4, 1.4): prim('cone', (x, 6.5, 0.75), mat=GOLD, radius1=0.12, radius2=0.03, depth=0.12)
    if bow_state == 'rest':
        bow_rest()

def throne(p, s):
    prim('cube', p + Vector((0, 0, 0.25 * s)), (0.45 * s, 0.4 * s, 0.25 * s), mat=GOLD)
    prim('cube', p + Vector((0, 0.36 * s, 0.9 * s)), (0.45 * s, 0.06 * s, 0.6 * s), mat=GOLD)
    prim('sphere', p + Vector((0, 0.36 * s, 1.55 * s)), (0.4 * s, 0.06 * s, 0.3 * s), mat=GOLD)
    prim('cube', p + Vector((0, -0.02, 0.53 * s)), (0.4 * s, 0.35 * s, 0.05 * s), mat=pbsdf("cush", (0.55, 0.02, 0.06), 0.8, sheen=1))
    for sx in (-1, 1):
        prim('cube', p + Vector((sx * 0.45 * s, 0, 0.7 * s)), (0.05 * s, 0.38 * s, 0.05 * s), mat=GOLD)
        prim('sphere', p + Vector((sx * 0.45 * s, -0.38 * s, 0.76 * s)), (0.07 * s,) * 3, mat=GOLD)
    prim('sphere', p + Vector((0, 0.3 * s, 1.55 * s)), (0.05 * s, 0.03 * s, 0.06 * s), mat=RUBY)

def bow_points(center, up, out, L, bend):
    """Recurved bow; returns list of points from bottom tip to top tip."""
    pts = []
    for i in range(25):
        t = i / 24 * 2 - 1
        prof = bend * (abs(t) ** 1.6) - 0.08 * max(0, abs(t) - 0.85) / 0.15 * (1 if abs(t) > 0.85 else 0)
        pts.append(center + up * (t * L / 2) + out * prof)
    return pts

def build_bow(pts, glow=0.5, broken=False):
    n = len(pts); mid = n // 2
    rad = [(0.06 - 0.035 * abs(i - mid) / mid) for i in range(n)]
    rad[mid] = 0.075
    if not broken:
        chain(pts, rad, BOWWOOD)
    else:
        for seg in (pts[:mid - 0], pts[mid + 1:]):
            chain(seg, rad[:len(seg)], BOWWOOD)
    for i in range(2, n - 2, 3):
        d = (pts[min(i + 1, n - 1)] - pts[i - 1])
        ring_on(pts[i], d, rad[i] + 0.008, 0.008, GOLD)
    for i in (0, n - 1):
        prim('cone', pts[i], (1, 1, 1), mat=GOLD, radius1=0.035, radius2=0.0, depth=0.12)
        prim('sphere', pts[i], (0.04,) * 3, mat=RUBY)
    if not broken:
        prim('sphere', pts[mid], (0.09, 0.09, 0.12), mat=GOLD)
    BOWWOOD.node_tree.nodes["Principled BSDF"].inputs['Emission Strength'].default_value = glow

def bow_rest():
    c = Vector((0, 6.5, 0.92)); pts = bow_points(c, Vector((1, 0, 0)), Vector((0, 0.0, 0.0)) + Vector((0, 0.35, 0)), 3.2, 0.35)
    pts = [p + Vector((0, 0, 0.0)) for p in pts]
    build_bow(pts, 0.6)
    chain([pts[0], pts[-1]], [0.006, 0.006], GOLD, levels=1)
    for x in (-0.9, 0.9):
        prim('cube', (x, 6.5, 0.83), (0.1, 0.25, 0.05), mat=GOLD_D)

# ---------------- cast ----------------
SKIN_RAMA = skin("rama", (0.22, 0.32, 0.55))
SKIN_FAIR = skin("fair", (0.85, 0.6, 0.45))
SKIN_WHEAT = skin("wheat", (0.72, 0.48, 0.32))
SKIN_DUSK = skin("dusk", (0.55, 0.35, 0.22))
YELLOW = silk("pitambar", (1.0, 0.68, 0.05))
SAFFRON = silk("saffron", (1.0, 0.38, 0.05))
RED = silk("saree", (0.6, 0.0, 0.03))
MAROON = silk("blouse", (0.35, 0.0, 0.03))
WHITE = silk("white", (0.9, 0.88, 0.82))
PEACH = silk("peach", (1.0, 0.55, 0.35))
TEAL = silk("teal", (0.0, 0.3, 0.32))
PURPLE = silk("purple", (0.25, 0.05, 0.35))
GREEN = silk("green", (0.05, 0.35, 0.1))
PINK = silk("pink", (0.9, 0.25, 0.45))
ROBE = silk("robe", (0.75, 0.25, 0.02))

def rama(loc, rot, pose=None):
    return human(loc, rot, dict(skin=SKIN_RAMA, lower=YELLOW, uttariya=SAFFRON, crown='tall', pose=pose or {}, sash=RED))
def sita(loc, rot, pose=None, sit=False):
    return human(loc, rot, dict(skin=SKIN_FAIR, fem=True, lower=RED, upper=MAROON, tiara=True, pose=pose or {}, scale=0.95))
def lakshmana(loc, rot):
    return human(loc, rot, dict(skin=SKIN_WHEAT, lower=PEACH, uttariya=GREEN, crown='short', scale=0.97))
def vishwamitra(loc, rot):
    return human(loc, rot, dict(skin=SKIN_DUSK, lower=ROBE, top=ROBE, uttariya=SAFFRON, jata=True, old=True))
def janaka(loc, rot, sit=True):
    return human(loc, rot, dict(skin=SKIN_WHEAT, lower=WHITE, top=None, uttariya=pbsdf("jgold", (0.9, 0.7, 0.3), 0.4, sheen=0.5),
                                crown='short', beard=True, sit=sit))
def attendant(loc, rot, col):
    return human(loc, rot, dict(skin=SKIN_WHEAT, fem=True, lower=col, upper=col, scale=0.9))
def king(loc, rot, col, turban):
    human(loc, rot, dict(skin=random.choice((SKIN_WHEAT, SKIN_DUSK, SKIN_FAIR)), lower=col, uttariya=turban, turban=turban, sit=True, scale=1.0))
    o = prim('cube', Vector(loc) + Matrix.Rotation(rot, 3, 'Z') @ Vector((0, 0.08, 0.25)), (0.3, 0.3, 0.25), mat=GOLD_D)
    o.rotation_euler = (0, 0, rot)
    o = prim('cube', Vector(loc) + Matrix.Rotation(rot, 3, 'Z') @ Vector((0, 0.36, 0.75)), (0.3, 0.05, 0.5), mat=GOLD_D)
    o.rotation_euler = (0, 0, rot)

def kings(rows=True):
    cols = [TEAL, PURPLE, GREEN, PINK, WHITE, SAFFRON]
    i = 0
    for sx in (-1, 1):
        for y in (0.5, 3.0, 5.5, 8.0, 10.5):
            king((sx * 3.6, y, 0), math.radians(90 if sx < 0 else -90) + math.pi, cols[i % 6], cols[(i + 2) % 6]); i += 1

def varmala(points):
    return flower_mesh(points, [MARIGOLD, JASMINE, ROSE, JASMINE], 0.03, "varmala")

# ---------------- lighting / world ----------------
def world_and_lights():
    w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True
    nt = w.node_tree; bg = nt.nodes["Background"]
    sky = nt.nodes.new('ShaderNodeTexSky')
    try:
        sky.sky_type = 'NISHITA'; sky.sun_elevation = math.radians(4); sky.sun_rotation = math.radians(160)
        sky.altitude = 100
    except Exception:
        pass
    nt.links.new(sky.outputs[0], bg.inputs[0]); bg.inputs[1].default_value = 0.25
    sun = bpy.data.lights.new("sun", 'SUN'); sun.energy = 2.5; sun.color = (1.0, 0.62, 0.35); sun.angle = math.radians(1.5)
    so = bpy.data.objects.new("sun", sun); sc.collection.objects.link(so)
    so.rotation_euler = (math.radians(74), 0, math.radians(-125))
    for x, y, e in ((0, 4, 110), (0, 12, 90)):
        a = bpy.data.lights.new("fill", 'AREA'); a.energy = e; a.size = 8; a.color = (1.0, 0.78, 0.55)
        ao = bpy.data.objects.new("fill", a); ao.location = (x, y, 6.3); sc.collection.objects.link(ao)
    # fake god rays through side windows
    rm = bpy.data.materials.new("ray"); rm.use_nodes = True; nt = rm.node_tree; n = nt.nodes; n.clear()
    o = n.new('ShaderNodeOutputMaterial'); mx = n.new('ShaderNodeMixShader'); tr = n.new('ShaderNodeBsdfTransparent'); em = n.new('ShaderNodeEmission')
    em.inputs[0].default_value = (1.0, 0.7, 0.4, 1); em.inputs[1].default_value = 1.2
    tc = n.new('ShaderNodeTexCoord'); sp = n.new('ShaderNodeSeparateXYZ'); mp = n.new('ShaderNodeMapRange')
    mp.inputs['From Min'].default_value = 0; mp.inputs['From Max'].default_value = 1; mp.inputs['To Min'].default_value = 0.0; mp.inputs['To Max'].default_value = 0.06
    nt.links.new(tc.outputs['Generated'], sp.inputs[0]); nt.links.new(sp.outputs['Z'], mp.inputs['Value'])
    nt.links.new(mp.outputs[0], mx.inputs[0]); nt.links.new(tr.outputs[0], mx.inputs[1]); nt.links.new(em.outputs[0], mx.inputs[2])
    nt.links.new(mx.outputs[0], o.inputs[0])
    for y in range(-6, 20, 3):
        b = prim('cube', (6.0, y + 1.5 - 1.6, 2.6), (3.4, 0.55, 0.05), mat=rm)
        b.rotation_euler = (0, math.radians(-38), math.radians(-28))
    # dust motes
    dm = emis("dust", (1.0, 0.8, 0.55), 6)
    pts = [Vector((random.uniform(-4, 6), random.uniform(-3, 16), random.uniform(0.5, 5))) for _ in range(220)]
    me = bpy.data.meshes.new("dust"); bm = bmesh.new()
    for p in pts: bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.006, matrix=Matrix.Translation(p))
    bm.to_mesh(me); bm.free(); o = bpy.data.objects.new("dust", me); sc.collection.objects.link(o); me.materials.append(dm)

def camera(loc, tgt, lens, focus=None, fstop=2.8):
    cd = bpy.data.cameras.new("cam"); cd.lens = lens
    c = bpy.data.objects.new("cam", cd); sc.collection.objects.link(c); sc.camera = c
    c.location = loc; c.rotation_euler = (Vector(tgt) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
    if focus is not None:
        cd.dof.use_dof = True; cd.dof.focus_distance = (Vector(focus) - Vector(loc)).length; cd.dof.aperture_fstop = fstop

# ---------------- shots ----------------
world_and_lights()
RAMA_POS = Vector((0.0, 5.55, 0.0))

def lift_pose():
    # Rama faces -x (rot -90°); bow held in left hand extended forward, right hand draws string to chest
    return dict(lhand=(0.16, -0.6, 1.5), lpalm=(-1, 0, 0), lgrip=True, lfdir=(0, 0, 1), lpole=(0.5, 0, -1),
                rhand=(0.1, -0.12, 1.47), rpalm=(1, 0, 0), rgrip=True, rfdir=(0.3, -1, 0), rpole=(-0.3, 0.8, -0.2))

def rama_bow(h, rot, broken=False):
    M = Matrix.Translation(RAMA_POS) @ Matrix.Rotation(rot, 4, 'Z')
    grip = M @ Vector((0.16, -0.66, 1.52)); up = (Matrix.Rotation(rot, 3, 'Z') @ Vector((0, 0, 1)))
    out = Matrix.Rotation(rot, 3, 'Z') @ Vector((0, 1, 0))  # bend back toward Rama
    pts = bow_points(grip, up, out, 2.9, 0.55)
    if not broken:
        build_bow(pts, 1.5)
        draw = M @ Vector((0.16, -0.1, 1.5))
        chain([pts[0], draw, pts[-1]], [0.006, 0.006, 0.006], GOLD, levels=0)
    else:
        mid = len(pts) // 2
        lo = pts[:mid]; hi = pts[mid + 1:]
        piv = grip
        Rl = Matrix.Rotation(math.radians(28), 3, Matrix.Rotation(rot, 3, 'Z') @ Vector((1, 0, 0)))
        Rh = Matrix.Rotation(math.radians(-35), 3, Matrix.Rotation(rot, 3, 'Z') @ Vector((1, 0, 0)))
        lo = [piv + Rl @ (p - piv) + out * -0.25 + up * -0.15 for p in lo]
        hi = [piv + Rh @ (p - piv) + out * -0.3 + up * 0.25 for p in hi]
        build_bow(lo + [lo[-1]] + hi, 6.0, broken=True)
        # splinters
        for i in range(40):
            d = Vector((random.uniform(-1, 1), random.uniform(-1, 1), random.uniform(-0.6, 1))).normalized()
            p = piv + d * random.uniform(0.15, 1.3)
            o = prim('cube', p, (0.008, 0.008, random.uniform(0.03, 0.09)), mat=BOWWOOD if i % 3 else GOLD)
            o.rotation_mode = 'QUATERNION'; o.rotation_quaternion = Vector((0, 0, 1)).rotation_difference(d)
        prim('sphere', piv, (0.18, 0.18, 0.18), mat=FLASH)
        l = bpy.data.lights.new("burst", 'POINT'); l.energy = 4000; l.color = (1, 0.8, 0.5); l.shadow_soft_size = 0.3
        lo_ = bpy.data.objects.new("burst", l); lo_.location = piv; sc.collection.objects.link(lo_)
        ring = ring_on(piv, out, 0.9, 0.015, FLASH)
        # petals raining
        pts2 = [piv + Vector((random.uniform(-3, 3), random.uniform(-3, 3), random.uniform(-1.2, 3))) for _ in range(300)]
        flower_mesh(pts2, [ROSE, MARIGOLD, JASMINE], 0.018, "petals")

if SHOT == 'wide':
    hall('rest'); kings()
    janaka((0, 16.3, 0.72), 0)
    sita((-2.2, 14.6, 0.0), math.radians(20), dict(lhand=(0.12, -0.25, 1.15), rhand=(-0.12, -0.25, 1.15), lgrip=True, rgrip=True))
    varmala(catenary((-2.2 + 0.12, 14.35, 1.13), (-2.2 - 0.12, 14.35, 1.13), 0.25, 50))
    attendant((-2.9, 15.0, 0), math.radians(20), PINK); attendant((-1.5, 15.2, 0), math.radians(10), TEAL)
    rama((1.3, -0.6, 0), math.radians(-10)); lakshmana((2.1, -1.2, 0), math.radians(-15)); vishwamitra((0.6, -1.5, 0), math.radians(-5))
    camera((0, -7.5, 2.6), (0, 8, 1.6), 22)
elif SHOT == 'bow':
    hall('rest'); kings()
    rama((1.3, 2.2, 0), math.radians(-160))
    camera((1.6, 4.6, 0.95), (-0.2, 6.5, 1.0), 40, focus=(0.3, 6.5, 0.95), fstop=2.0)
elif SHOT == 'sita':
    hall('none'); kings()
    janaka((0, 16.3, 0.72), 0)
    s = sita((-2.2, 14.6, 0.0), math.radians(200), dict(lhand=(0.13, -0.28, 1.2), rhand=(-0.13, -0.28, 1.2), lgrip=True, rgrip=True))
    M = Matrix.Translation(Vector((-2.2, 14.6, 0))) @ Matrix.Rotation(math.radians(200), 4, 'Z')
    a, b = M @ Vector((0.11, -0.3, 1.2)), M @ Vector((-0.11, -0.3, 1.2))
    varmala(catenary(a, b, 0.32, 60) + catenary(a + Vector((0, 0, 0.0)), b, 0.12, 30)[1:-1])
    attendant((-2.9, 15.0, 0), math.radians(200), PINK); attendant((-1.5, 15.2, 0), math.radians(190), TEAL)
    hc = M @ Vector((0, 0, 1.69 * 0.95))
    camera(hc + (Matrix.Rotation(math.radians(200), 3, 'Z') @ Vector((0.5, -2.2, -0.15))), hc + Vector((0, 0, -0.12)), 85, focus=hc, fstop=1.8)
elif SHOT in ('lift', 'break'):
    hall('none'); kings()
    rot = math.radians(-90)
    h = rama(RAMA_POS, rot, lift_pose())
    rama_bow(h, rot, broken=(SHOT == 'break'))
    lakshmana((2.4, 2.6, 0), math.radians(-150)); vishwamitra((3.0, 3.4, 0), math.radians(-140))
    janaka((0, 16.3, 0.72), 0)
    sita((-2.2, 14.6, 0.0), math.radians(200))
    if SHOT == 'lift':
        camera((-1.9, 2.3, 0.55), (0.0, 5.6, 1.7), 30, focus=RAMA_POS + Vector((0, 0, 1.6)), fstop=2.8)
    else:
        camera((-2.6, 1.6, 0.9), (0.0, 5.4, 1.6), 26)
elif SHOT == 'garland':
    hall('none'); kings()
    h = rama((0.3, 5.6, 0), math.radians(-90))
    M = Matrix.Translation(Vector((-0.42, 5.6, 0))) @ Matrix.Rotation(math.radians(90), 4, 'Z')
    s = sita((-0.42, 5.6, 0), math.radians(90), dict(lhand=(0.16, -0.38, 1.5), rhand=(-0.16, -0.38, 1.5), lgrip=True, rgrip=True,
                                                     lfdir=(-0.3, -0.6, 0.6), rfdir=(0.3, -0.6, 0.6)))
    # garland draped around Rama's neck, held by Sita
    n = h.neck; loop = []
    for i in range(70):
        a = i / 70 * 2 * math.pi
        loop.append(n + Vector((math.cos(a) * 0.17, math.sin(a) * 0.14, 0.02)) + Vector((-math.cos(a) * 0.0, 0, -0.38 * max(0, -math.cos(a)) ** 1.5)))
    varmala(loop)
    lakshmana((2.0, 3.6, 0), math.radians(-140)); vishwamitra((2.4, 4.6, 0), math.radians(-120))
    camera((-0.05, 3.2, 1.55), (-0.05, 5.6, 1.6), 50, focus=(-0.05, 5.6, 1.6), fstop=2.2)
    # petals in the air
    flower_mesh([Vector((random.uniform(-1.5, 1.5), random.uniform(4.4, 6.5), random.uniform(0.3, 3))) for _ in range(160)], [ROSE, MARIGOLD, JASMINE], 0.016, "petals")

bpy.ops.render.render(write_still=True)
print("done", SHOT)
