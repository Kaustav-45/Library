#!/usr/bin/env python3
"""Make a faceless, narrated YouTube Short from a JSON script.

usage: python make_short.py scripts/great_emu_war.json out.mp4 [--scale 2]

--scale 2 (default) renders 4K 2160x3840; --scale 1 renders 1080x1920.

Everything runs offline: the voice is espeak-ng (with an MBROLA voice when
installed), the visuals are drawn with Pillow and the video is encoded with ffmpeg.
Each scene in the JSON has: say (narration), kicker, big, sub and visual.
"""
import json, math, os, random, re, subprocess, sys, tempfile
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS, SR = 1080, 1920, 30, 44100
GAP = 0.35                       # pause after each scene, seconds
# W x H is the 1080x1920 design space the visuals are drawn in. FW x FH is the output frame:
# the same for vertical Shorts, 1920x1080 for the "wide" layout (visual left, headline right).
FW, FH = W, H
LAYOUT = dict(vox=0, voy=0, tx=W / 2, ky=190, by=390, sy=560, cx=W / 2, cy=1470, cw=930, cn=4, cap=92,
              glow=(0.5, 0.53, 0.48, 0.2), grain=7.0, crf=18)

def set_layout(name, spec):
    global FW, FH
    if name == 'wide':
        FW, FH = 1920, 1080
        LAYOUT.update(vox=30, voy=-490, tx=1510, ky=250, by=440, sy=600, cx=960, cy=975, cw=1500, cn=7, cap=74,
                      glow=(0.3, 0.5, 0.3, 0.42))
    LAYOUT['fast'] = spec.get('style') == 'fast'
    if LAYOUT['fast']:                              # big pop-in captions at the top, no headline clutter
        LAYOUT.update(cy=500, cap=132, cw=980, cn=3, voy=150)
    LAYOUT['grain'] = spec.get('grain', LAYOUT['grain']); LAYOUT['crf'] = spec.get('crf', LAYOUT['crf'])
    LAYOUT['safe'] = spec.get('safe', False)       # gentler zoom, labels kept above the Shorts UI
    # captions: 'lower' puts smaller captions in the lower-middle safe zone (above the Shorts title/buttons,
    # off faces), and moves banners, map labels and counters up top so the picture stays clear
    LAYOUT['lower'] = spec.get('captions') == 'lower'
    if LAYOUT['lower'] and LAYOUT['fast']:
        LAYOUT.update(cy=1190, cap=96, cw=900, cn=4)
    LAYOUT['maxrate'] = spec.get('maxrate')        # e.g. "5800k" caps the video bitrate (and so the file size)
HERE = os.path.dirname(os.path.abspath(__file__))
BG0, BG1 = (27, 22, 17), (48, 37, 26)
CREAM, GOLD, RED, INK = (243, 230, 200), (242, 177, 52), (217, 72, 59), (20, 16, 12)
EMU_C, EMU_D = (92, 74, 58), (60, 47, 37)
LINE, LIQ, STEEL = (90, 72, 52), (176, 104, 34), (120, 138, 158)   # ground line, liquid, metal
GLOW = None                                                         # optional soft light behind the visuals
POP = [(255, 71, 133), (71, 214, 255), (255, 160, 60), (140, 255, 170), (190, 130, 255)]   # bright colours for figures

def set_palette(pal):
    """Override colours from the script's "palette": bg0, bg1, text, headline, accent, ink, line, liquid, steel."""
    global BG0, BG1, CREAM, GOLD, RED, INK, LINE, LIQ, STEEL, GLOW, POP, BG2, BOKEH
    t = lambda k, d: tuple(pal.get(k, d))
    BG2 = tuple(pal['bg2']) if 'bg2' in pal else None          # optional second colour for a diagonal gradient
    BOKEH = [tuple(c) for c in pal.get('bokeh', [])]            # optional drifting soft lights behind the scene
    BG0, BG1, CREAM, GOLD, RED = t('bg0', BG0), t('bg1', BG1), t('text', CREAM), t('headline', GOLD), t('accent', RED)
    INK, LINE, LIQ, STEEL = t('ink', INK), t('line', LINE), t('liquid', LIQ), t('steel', STEEL)
    GLOW = tuple(pal['glow']) if 'glow' in pal else None
    POP = [tuple(c) for c in pal.get('pop', POP)]

BG2, BOKEH = None, []
DEFAULT_PAL = dict(bg0=BG0, bg1=BG1, text=CREAM, headline=GOLD, accent=RED, ink=INK, line=LINE, liquid=LIQ, steel=STEEL, pop=POP)

def scene_palette(spec, sc):
    """The full palette for a scene: defaults, then the script's palette, then the scene's own."""
    return {**DEFAULT_PAL, **spec.get('palette', {}), **sc.get('palette', {})}

S = 2   # render scale: layout is in 1080x1920 units, output is (1080*S)x(1920*S); 2 = 4K

class SD:
    """ImageDraw wrapper: takes coordinates in 1080x1920 layout units, draws at S times the size."""
    def __init__(self, d, ox=0, oy=0): self.d, self.ox, self.oy = d, ox, oy
    def p(self, xy):
        ox, oy = self.ox, self.oy
        if xy and isinstance(xy[0], (tuple, list)): return [((v[0] + ox) * S, (v[1] + oy) * S) for v in xy]
        return [(v + (oy if i % 2 else ox)) * S for i, v in enumerate(xy)]
    @staticmethod
    def w(width): return max(1, round(width * S))
    def line(self, xy, fill=None, width=1, joint=None): self.d.line(self.p(xy), fill=fill, width=self.w(width), joint=joint)
    def ellipse(self, xy, fill=None, outline=None, width=1): self.d.ellipse(self.p(xy), fill=fill, outline=outline, width=self.w(width))
    def rectangle(self, xy, fill=None, outline=None, width=1): self.d.rectangle(self.p(xy), fill=fill, outline=outline, width=self.w(width))
    def polygon(self, xy, fill=None, outline=None, width=1): self.d.polygon(self.p(xy), fill=fill, outline=outline, width=self.w(width))
    def pieslice(self, xy, a, b, fill=None): self.d.pieslice(self.p(xy), a, b, fill=fill)
    def arc(self, xy, a, b, fill=None, width=1): self.d.arc(self.p(xy), a, b, fill=fill, width=self.w(width))
    def rounded_rectangle(self, xy, radius=0, fill=None, outline=None, width=1):
        self.d.rounded_rectangle(self.p(xy), radius * S, fill=fill, outline=outline, width=self.w(width))
    def text(self, xy, s, font=None, fill=None, anchor=None, stroke_width=0, stroke_fill=None):
        self.d.text(((xy[0] + self.ox) * S, (xy[1] + self.oy) * S), s, font=font, fill=fill, anchor=anchor, stroke_width=round(stroke_width * S), stroke_fill=stroke_fill)
    def textlength(self, s, font=None): return self.d.textlength(s, font=font) / S

_fonts = {}
def font(name, size):
    key = (name, int(size), S)
    if key not in _fonts:
        path = {'anton': 'fonts/Anton-Regular.ttf', 'inter': 'fonts/Inter.ttf', 'serif': 'fonts/LiberationSerif-BoldItalic.ttf'}[name]
        f = ImageFont.truetype(os.path.join(HERE, path), max(1, int(size * S)))
        if name == 'inter':
            try: f.set_variation_by_axes([700])
            except Exception: pass
        _fonts[key] = f
    return _fonts[key]

def ease(t): t = min(max(t, 0.0), 1.0); return 1 - (1 - t) ** 3
def back(t):
    if t <= 0: return 0.0
    t = min(t, 1.0); c = 1.70158
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2

# ---------- audio ----------
def load_wav(path, with_start=False):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-'],
                         capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.float32).copy()
    nz = np.where(np.abs(a) > 0.01)[0]          # trim silence at both ends
    st = max(nz[0] - 800, 0) if len(nz) else 0
    out = a[st: nz[-1] + 1600] if len(nz) else a
    return (out, st / SR) if with_start else out

_kokoro = None
PRON = {}       # word -> respelling used only for the voice (captions keep the real spelling)
SMOOTH = False  # speak whole sentences (natural intonation) instead of clause by clause

def _speech_bounds(a, sr):
    env = envelope(a, int(sr * 0.01)); th = max(env.max() * 0.04, 1e-4); idx = np.where(env > th)[0]
    return (idx[0], idx[-1] + 1) if len(idx) else (0, len(a))

def _pauses(a, sr, k):
    """The k longest silent gaps (>=70 ms) inside speech, as sample midpoints in order."""
    env = envelope(a, int(sr * 0.012)); th = env.max() * 0.035; quiet = env < th
    s0, s1 = _speech_bounds(a, sr); gaps = []; i = s0
    while i < s1:
        if quiet[i]:
            j = i
            while j < s1 and quiet[j]: j += 1
            if j - i >= int(sr * 0.07): gaps.append((j - i, (i + j) // 2))
            i = j
        else: i += 1
    return sorted(m for _, m in sorted(gaps, reverse=True)[:k]) if len(gaps) >= k else None

_ONES = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
_TENS = 'x x twenty thirty forty fifty sixty seventy eighty ninety'.split()
def _two(n):
    if n < 20: return _ONES[n]
    return _TENS[n // 10] + ('' if n % 10 == 0 else '-' + _ONES[n % 10])
def say_years(txt):
    """Read years the way people say them: 1928 -> nineteen twenty-eight, 1920s -> nineteen twenties, 1905 -> nineteen oh five."""
    def year(m):
        hi, lo, plural = int(m.group(1)), int(m.group(2)), m.group(3)
        if plural:
            if lo == 0: return _two(hi) + ' hundreds'
            t = _two(lo); return _two(hi) + ' ' + (t[:-1] + 'ies' if t.endswith('y') else t + 's')
        if lo == 0: return _two(hi) + ' hundred'
        return _two(hi) + ' ' + ('oh ' + _ONES[lo] if lo < 10 else _two(lo))
    return re.sub(r"\b(1[0-9])([0-9]{2})(s?)\b(?![,.]?\d)", year, txt)

def tts(text, voice, speed, path):
    """voice "kokoro:<name>" uses the Kokoro neural voice (natural sounding, speed is a
    multiplier like 1.0); any other voice name uses espeak-ng (speed in words per minute)."""
    global _kokoro
    if voice.startswith('kokoro:'):
        if _kokoro is None:
            from kokoro_onnx import Kokoro
            d = os.environ.get('KOKORO_DIR', '/root/tts')
            _kokoro = Kokoro(os.path.join(d, 'kokoro-v1.0.onnx'), os.path.join(d, 'voices-v1.0.bin'))
        import soundfile as sf
        v = voice.split(':', 1)[1]
        spoken = lambda txt: say_years(re.sub(r"[A-Za-z']+", lambda m: PRON.get(m.group(0), m.group(0)), txt))
        say = lambda txt: _kokoro.create(spoken(txt), voice=v, speed=float(speed), lang='en-us')[0]
        if SMOOTH:
            # Whole sentences keep a natural melody. Word times come from each word's own length,
            # anchored to the real pauses the voice makes at commas.
            sr = 24000; sents = [c for c in re.split(r'(?<=[.?!])\s+', text.strip()) if c]
            parts, times, pos = [], [], 0
            for si, sent in enumerate(sents):
                a = say(sent).astype(np.float32); b0, b1 = _speech_bounds(a, sr)
                a = a[max(0, b0 - int(sr * 0.02)):b1 + int(sr * 0.06)]; off = min(b0, int(sr * 0.02))
                f = int(sr * 0.012); a[:f] *= np.linspace(0, 1, f); a[-f * 3:] *= np.linspace(1, 0, f * 3)
                ws = sent.split(); wl = np.array([len(say(w)) for w in ws], float)
                breaks = [j for j, w in enumerate(ws[:-1]) if w[-1] in ',;:']
                cuts = _pauses(a, sr, len(breaks)) if breaks else []
                groups = [(0, len(ws))] if not cuts else list(zip([0] + [j + 1 for j in breaks], [j + 1 for j in breaks] + [len(ws)]))
                seg_edges = [0] + (cuts or []) + [len(a)]
                for (g0, g1), (e0, e1) in zip(groups, zip(seg_edges, seg_edges[1:])):
                    s0, s1 = _speech_bounds(a[e0:e1], sr); s0 += e0; s1 += e0
                    w_ = wl[g0:g1] / wl[g0:g1].sum() * (s1 - s0); ed = s0 + np.concatenate([[0], np.cumsum(w_)])
                    times += [((pos + ed[j]) / sr, (pos + ed[j + 1]) / sr) for j in range(g1 - g0)]
                parts.append(a); pos += len(a)
                if si < len(sents) - 1:
                    pause = int(sr * 0.26); parts.append(np.zeros(pause, np.float32)); pos += pause
            sf.write(path, np.concatenate(parts), sr)
            return times
        # Speak clause by clause so every pause is known, and time each word inside a clause by
        # how long that word takes on its own. This keeps the captions in step with the voice.
        clauses = [c for c in re.split(r'(?<=[,.;:?!])\s+', text.strip()) if c]
        parts, times, pos, sr = [], [], 0, 24000
        for ci, c in enumerate(clauses):
            a = say(c); parts.append(a)
            ws = c.split(); wl = np.array([len(say(w)) for w in ws], float); wl = wl / wl.sum() * len(a)
            edges = pos + np.concatenate([[0], np.cumsum(wl)])
            times += [(edges[j] / sr, edges[j + 1] / sr) for j in range(len(ws))]
            pos += len(a)
            if ci < len(clauses) - 1:
                pause = int(sr * (0.28 if c[-1] in '.?!' else 0.12)); parts.append(np.zeros(pause, np.float32)); pos += pause
        sf.write(path, np.concatenate(parts), sr)
        return times
    # -g adds a short gap between words, which makes the synthetic voice easier to follow
    try:
        subprocess.run(['espeak-ng', '-v', voice, '-s', str(speed), '-g', '3', '-w', path, text], check=True, capture_output=True)
    except subprocess.CalledProcessError:   # MBROLA voice missing: fall back to the plain voice
        subprocess.run(['espeak-ng', '-v', 'en-us', '-s', str(speed), '-g', '3', '-w', path, text], check=True)

# speech clean-up: the robotic voice needs strong EQ; the neural voice only a gentle polish
VOICE_FX_ROBOT = ('highpass=f=100,equalizer=f=250:t=q:w=1:g=-3,equalizer=f=2800:t=q:w=1.2:g=5,'
                  'equalizer=f=5500:t=q:w=1:g=3,acompressor=threshold=-20dB:ratio=3:attack=5:release=80:makeup=2')
VOICE_FX_NEURAL = ('highpass=f=80,equalizer=f=3500:t=q:w=1.5:g=1.5,'
                   'acompressor=threshold=-18dB:ratio=2:attack=10:release=150:makeup=1.5')

def envelope(a, win):
    """Moving average of |a| over win samples (fast, via cumulative sum)."""
    c = np.concatenate([[0], np.cumsum(np.abs(a), dtype=np.float64)])
    h = win // 2; i = np.arange(len(a))
    lo, hi = np.clip(i - h, 0, len(a)), np.clip(i + h, 0, len(a))
    return ((c[hi] - c[lo]) / np.maximum(hi - lo, 1)).astype(np.float32)

def music_bed(n):
    t = np.arange(n) / SR
    out = np.zeros(n, np.float32)
    for f, a in [(55, .5), (82.4, .35), (110, .3), (130.8, .18), (164.8, .12)]:
        lfo = 0.6 + 0.4 * np.sin(2 * math.pi * (0.07 + f / 4000) * t + f)
        out += (a * lfo * np.sin(2 * math.pi * f * t)).astype(np.float32)
    pulse = (np.sin(2 * math.pi * 1.0 * t) > 0.97).astype(np.float32)          # soft heartbeat
    kick = np.convolve(pulse, np.exp(-np.arange(4000) / 600) * np.sin(2 * math.pi * 50 * np.arange(4000) / SR), 'same')
    out = out / np.abs(out).max() * 0.035 + kick.astype(np.float32) * 0.02
    fade = np.minimum(1, np.minimum(t / 1.5, (t[-1] - t) / 1.5))
    return out * fade

def whoosh(n_len=int(0.35 * SR)):
    rng = np.random.default_rng(3)
    x = rng.standard_normal(n_len).astype(np.float32)
    x = np.convolve(x, np.ones(30) / 30, 'same')
    env = np.sin(np.linspace(0, math.pi, n_len)) ** 2
    return x * env * 0.08

# ---------- drawing helpers ----------
def base_frames(k=6):
    """Background gradient + vignette + film grain, pre-rendered at full output size."""
    RW, RH = FW * S, FH * S
    y = np.linspace(0, 1, RH)[:, None, None]
    img = (np.array(BG0) * (1 - y) + np.array(BG1) * y) * np.ones((1, RW, 1))
    if BG2:                                     # diagonal blend toward a second colour (bottom right)
        xx_ = np.linspace(0, 1, RW)[None, :, None]; diag = np.clip((xx_ + y) / 2, 0, 1) ** 1.6
        img = img * (1 - 0.75 * diag) + np.array(BG2) * 0.75 * diag
    yy, xx = np.mgrid[0:RH, 0:RW]
    v = 1 - 0.55 * (((xx - RW / 2) / (RW * 0.75)) ** 2 + ((yy - RH / 2) / (RH * 0.62)) ** 2)
    img = (img * np.clip(v, 0.25, 1)[:, :, None]).astype(np.float32)
    if GLOW:                                    # soft coloured light behind the visual area
        gx, gy, gw, gh = LAYOUT['glow']
        gl = np.exp(-(((xx - RW * gx) / (RW * gw)) ** 2 + ((yy - RH * gy) / (RH * gh)) ** 2))
        img += (np.array(GLOW, np.float32) * 0.42) * gl[:, :, None].astype(np.float32)
    rng = np.random.default_rng(1); g = 2 * S
    out = []
    for _ in range(k):
        n = rng.normal(0, LAYOUT['grain'], (RH // g, RW // g, 1)).astype(np.float32).repeat(g, 0).repeat(g, 1)
        out.append(Image.fromarray(np.clip(img + n, 0, 255).astype(np.uint8)).convert('RGBA'))
    return out

def text_c(d, xy, s, f, fill, anchor='mm', stroke=0, sfill=None):
    d.text(xy, s, font=f, fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=sfill or INK)

def emu(d, x, y, s, phase=0.0, face=1, col=EMU_C, run=False):
    """A simple emu silhouette standing on (x, y), about 300*s px tall."""
    f = face
    bob = math.sin(phase * 2 * math.pi) * 6 * s * (1.6 if run else 1)
    by = y - 150 * s + bob
    # legs
    for k in (0, 0.5):
        a = math.sin((phase + k) * 2 * math.pi) * (0.55 if run else 0.25)
        hx, hy = x, by + 30 * s
        kx, ky = hx + math.sin(a) * 60 * s, hy + math.cos(a) * 60 * s
        fx, fy = kx - f * 18 * s + math.sin(a * 0.6) * 25 * s, y
        d.line([(hx, hy), (kx, ky), (fx, fy)], fill=EMU_D, width=max(2, int(9 * s)), joint='curve')
        d.line([(fx, fy), (fx + f * 22 * s, fy)], fill=EMU_D, width=max(2, int(6 * s)))
    # body + tail feathers
    d.ellipse([x - 95 * s, by - 55 * s, x + 95 * s, by + 50 * s], fill=col)
    for i in range(5):
        tx = x - f * (80 + i * 6) * s
        d.line([(tx, by - 30 * s + i * 14 * s), (tx - f * 35 * s, by - 10 * s + i * 16 * s)], fill=EMU_D, width=max(2, int(7 * s)))
    # neck and head
    nb = (x + f * 70 * s, by - 25 * s)
    nm = (x + f * 95 * s, by - 95 * s)
    hd = (x + f * 88 * s, by - 160 * s + bob * 0.3)
    d.line([nb, nm, hd], fill=col, width=max(3, int(22 * s)), joint='curve')
    d.ellipse([hd[0] - 20 * s, hd[1] - 18 * s, hd[0] + 20 * s, hd[1] + 18 * s], fill=EMU_D)
    d.polygon([(hd[0] + f * 14 * s, hd[1] - 6 * s), (hd[0] + f * 46 * s, hd[1] + 2 * s), (hd[0] + f * 14 * s, hd[1] + 8 * s)], fill=(200, 160, 110))
    d.ellipse([hd[0] + f * 4 * s - 5 * s, hd[1] - 8 * s, hd[0] + f * 4 * s + 5 * s, hd[1] + 2 * s], fill=CREAM)

def bullet(d, x, y, s, col=GOLD):
    d.rounded_rectangle([x - 10 * s, y - 10 * s, x + 10 * s, y + 34 * s], 3 * s, fill=(184, 115, 51))
    d.pieslice([x - 10 * s, y - 32 * s, x + 10 * s, y + 12 * s], 180, 360, fill=col)
    d.rectangle([x - 10 * s, y - 11 * s, x + 10 * s, y - 9 * s], fill=col)

def gun(d, x, y, s, col=(70, 70, 70)):
    d.rounded_rectangle([x - 200 * s, y - 30 * s, x + 120 * s, y + 30 * s], 10 * s, fill=col)    # body
    d.rectangle([x + 120 * s, y - 12 * s, x + 330 * s, y + 12 * s], fill=col)                   # barrel
    d.ellipse([x - 60 * s, y - 110 * s, x + 60 * s, y - 50 * s], fill=(90, 90, 90))            # pan magazine
    d.line([(x - 40 * s, y + 30 * s), (x - 120 * s, y + 160 * s)], fill=col, width=int(16 * s))  # legs
    d.line([(x + 60 * s, y + 30 * s), (x + 140 * s, y + 160 * s)], fill=col, width=int(16 * s))
    d.polygon([(x - 200 * s, y - 20 * s), (x - 320 * s, y + 10 * s), (x - 320 * s, y + 50 * s), (x - 200 * s, y + 30 * s)], fill=(110, 80, 50))

def shade(c, k): return tuple(max(0, min(255, int(v * k))) for v in c)

def tank(d, x, ground, w, h, level=1.0, shake=0.0, crack=0.0):
    """A riveted storage tank standing on the ground; level 0..1 is how full it is."""
    x += shake
    x0, x1, y0 = x - w / 2, x + w / 2, ground - h
    d.ellipse([x0, y0 - 40, x1, y0 + 40], fill=shade(STEEL, 1.15))
    d.rectangle([x0, y0, x1, ground], fill=STEEL)
    ly = ground - (h - 20) * level
    d.rectangle([x0 + 14, ly, x1 - 14, ground - 8], fill=LIQ)
    for i in range(1, 5):
        yy = y0 + h * i / 5
        d.line([(x0, yy), (x1, yy)], fill=shade(STEEL, 0.7), width=5)
        for k in range(9):
            rx = x0 + 20 + k * (w - 40) / 8
            d.ellipse([rx - 4, yy - 16, rx + 4, yy - 8], fill=shade(STEEL, 0.6))
    if crack > 0:
        rng = random.Random(5); pts = [(x + 20, y0 + 30)]
        for i in range(int(9 * crack)):
            px, py = pts[-1]; pts.append((px + rng.uniform(-45, 45), py + h / 10))
        if len(pts) > 1:
            d.line(pts, fill=INK, width=9, joint='curve'); d.line(pts, fill=LIQ, width=4, joint='curve')

def buildings(d, x0, ground, n=5, seed=2, scale=1.0, tilt=0.0):
    rng = random.Random(seed); x = x0
    for i in range(n):
        bw, bh = rng.uniform(90, 140) * scale, rng.uniform(170, 330) * scale
        col = shade(STEEL, rng.uniform(0.35, 0.55)); lean = tilt * (i + 1) * 9
        d.polygon([(x, ground), (x + lean, ground - bh), (x + bw + lean, ground - bh), (x + bw, ground)], fill=col)
        for r in range(int(bh // 60)):
            for c in range(int(bw // 40)):
                wx, wy = x + 14 + c * 40 + lean * (r * 60 + 40) / bh, ground - bh + 22 + r * 60
                d.rectangle([wx, wy, wx + 16, wy + 26], fill=shade(GOLD, 0.85) if rng.random() > 0.35 else shade(col, 0.6))
        x += bw + 10 * scale

def wave(d, front, ground, height, t, left=-100):
    """A wall of liquid from the left edge up to x=front, with a curling crest."""
    pts = [(left, ground)]
    for i in range(41):
        u = i / 40; x = left + (front - left) * u
        y = ground - height * (0.45 + 0.55 * u ** 1.6) + math.sin(u * 9 + t * 5) * 14
        pts.append((x, y))
    pts += [(front + 70, ground - height * 0.55), (front + 40, ground - height * 0.15), (front + 90, ground)]
    d.polygon(pts, fill=LIQ)
    d.line(pts[1:42], fill=shade(LIQ, 1.45), width=10, joint='curve')
    for i in range(6):
        bx = left + (front - left) * ((i * 0.17 + t * 0.2) % 1); by = ground - height * 0.2 - (i * 37 % 90)
        d.ellipse([bx - 12, by - 12, bx + 12, by + 12], fill=shade(LIQ, 1.3))

def person(d, x, y, s, col):
    d.ellipse([x - 13 * s, y - 62 * s, x + 13 * s, y - 36 * s], fill=col)
    d.rounded_rectangle([x - 18 * s, y - 32 * s, x + 18 * s, y + 22 * s], 12 * s, fill=col)

def mix(a, b, k): return tuple(int(a[i] * (1 - k) + b[i] * k) for i in range(3))

def dancer(d, x, y, s, phase, col, style=0):
    """A dancing figure with feet near (x, y); phase animates the limbs."""
    w = max(2, int(13 * s)); a = phase * 2 * math.pi
    hop = abs(math.sin(a)) * 26 * s; sway = math.sin(a) * 16 * s
    hip = (x + sway * 0.4, y - 120 * s - hop); sh = (x + sway, y - 235 * s - hop)
    for k, sg in ((0, -1), (math.pi, 1)):                                   # legs
        kick = math.sin(a + k) * 0.5 + 0.5
        knee = (hip[0] + sg * (22 + 30 * kick) * s, hip[1] + (62 - 14 * kick) * s)
        foot = (knee[0] + sg * (8 + 34 * kick) * s, y - 46 * kick * s - hop * 0.2)
        d.line([hip, knee, foot], fill=col, width=w, joint='curve')
    if style % 2:                                                           # a skirt on every other dancer
        d.polygon([(sh[0] - 22 * s, sh[1] + 60 * s), (hip[0] - 62 * s, hip[1] + 46 * s), (hip[0] + 62 * s, hip[1] + 46 * s), (sh[0] + 22 * s, sh[1] + 60 * s)], fill=col)
    d.line([hip, sh], fill=col, width=int(w * 2.1))
    for sg, off in ((-1, 0.0), (1, 1.4)):                                   # arms
        up = math.sin(a * 2 + off + style)
        el = (sh[0] + sg * 52 * s, sh[1] - (10 + 34 * up) * s)
        hand = (el[0] + sg * (22 + 14 * up) * s, el[1] - (48 + 22 * up) * s)
        d.line([(sh[0], sh[1] + 8 * s), el, hand], fill=col, width=w, joint='curve')
    hx, hy = sh[0] + sway * 0.3, sh[1] - 44 * s
    d.ellipse([hx - 27 * s, hy - 27 * s, hx + 27 * s, hy + 27 * s], fill=col)

def note(d, x, y, s, col):
    d.ellipse([x - 16 * s, y - 11 * s, x + 12 * s, y + 13 * s], fill=col)
    d.line([(x + 9 * s, y), (x + 9 * s, y - 74 * s)], fill=col, width=max(2, int(7 * s)))
    d.line([(x + 9 * s, y - 72 * s), (x + 44 * s, y - 54 * s)], fill=col, width=max(2, int(11 * s)))

def notes(d, t, x0, x1, y0, y1, n=7):
    rng = random.Random(11)
    for i in range(n):
        u = (t * rng.uniform(0.18, 0.32) + rng.random()) % 1
        x = x0 + (x1 - x0) * rng.random() + math.sin(t * 2 + i) * 22
        note(d, x, y1 - (y1 - y0) * u, rng.uniform(0.6, 1.0), mix(POP[i % len(POP)], BG1, 0.55 * u))

def sparkles(d, t, n=26):
    """Slow drifting dots of light across the visual area."""
    rng = random.Random(21)
    for i in range(n):
        x = rng.uniform(40, W - 40) + math.sin(t * 0.8 + i) * 18
        y = VY1 + 60 - ((t * rng.uniform(22, 60) + rng.uniform(0, 800)) % 800)
        r = rng.uniform(3, 9); tw = 0.5 + 0.5 * math.sin(t * 3 + i * 1.7)
        c = mix(BG1, POP[i % len(POP)], 0.25 + 0.45 * tw)
        d.ellipse([x - r, y - r, x + r, y + r], fill=c)

# ----- drawings for the long-form "wide" stories -----
FIRE, HOT, ASH, SNOW, LEAF = (255, 120, 30), (255, 214, 90), (86, 80, 90), (236, 244, 250), (92, 150, 90)

def volcano(d, cx, ground, w=760, h=500, top=0.13, shake=0.0, crater=False):
    cx += shake; col = STEEL; ty = ground - h
    d.polygon([(cx - w / 2, ground), (cx - w * top, ty), (cx + w * top, ty), (cx + w / 2, ground)], fill=col)
    d.polygon([(cx - w * top, ty), (cx - w * 0.03, ty + h * 0.42), (cx + w * top * 0.5, ty)], fill=shade(col, 0.78))
    d.polygon([(cx + w * top, ty), (cx + w * 0.2, ty + h * 0.5), (cx + w * 0.33, ty + h * 0.52), (cx + w / 2, ground), (cx + w * 0.3, ground)], fill=shade(col, 0.86))
    if crater: d.ellipse([cx - w * top, ty - 16, cx + w * top, ty + 22], fill=shade(col, 0.5))
    return ty

def plume(d, cx, y0, t, power=1.0, n=34):
    rng = random.Random(4); puffs = []
    for i in range(n):
        age = (t * 0.33 + i / n) % 1
        x = cx + math.sin(i * 12.9 + t * 0.6) * age * 240 * power + rng.uniform(-30, 30) * age
        puffs.append((age, x, y0 - age * 540 * power, (26 + age * 115) * power))
    for age, x, y, r in sorted(puffs, reverse=True):
        col = mix(HOT, FIRE, min(1, age * 5)) if age < 0.2 else mix(FIRE, ASH, min(1, (age - 0.2) * 2.4))
        d.ellipse([x - r, y - r, x + r, y + r], fill=col)

def rocks(d, cx, y0, t, n=14, power=1.0):
    rng = random.Random(8)
    for i in range(n):
        ph = (t * 0.7 + i / n) % 1; vx = rng.uniform(-420, 420) * power
        x, y = cx + vx * ph, y0 - (900 * ph - 1000 * ph * ph) * power; r = rng.uniform(6, 13)
        d.ellipse([x - r, y - r, x + r, y + r], fill=mix(HOT, FIRE, ph))

def lava(d, cx, ty, ground, w, t):
    for i, (dx, ln) in enumerate(((-0.07, 0.75), (0.05, 0.95), (0.11, 0.6), (-0.02, 0.5))):
        k = ease(t / 2.5 - i * 0.15) * ln; x0 = cx + dx * w
        pts = [(x0 + math.sin(j * 1.3 + i) * 12 + dx * w * j * 0.45, ty + (ground - ty) * k * j / 6) for j in range(7)]
        d.line(pts, fill=FIRE, width=16, joint='curve'); d.line(pts, fill=HOT, width=6, joint='curve')

def sea(d, ground, h=40): d.rectangle([0, ground, W, ground + h], fill=LIQ)

def flake(d, x, y, r, col):
    for a in (0, 60, 120):
        dx, dy = math.cos(math.radians(a)) * r, math.sin(math.radians(a)) * r
        d.line([(x - dx, y - dy), (x + dx, y + dy)], fill=col, width=3)

def snowfall(d, t, n=60, col=None, dots=False, top=None, bottom=None):
    rng = random.Random(31); top = VY0 - 20 if top is None else top; bottom = VY1 if bottom is None else bottom
    for i in range(n):
        x = (rng.uniform(0, W) + math.sin(t * 1.3 + i) * 26) % W
        y = top + (t * rng.uniform(70, 150) + rng.uniform(0, bottom - top)) % (bottom - top)
        r = rng.uniform(5, 11)
        if dots: d.ellipse([x - r * 0.6, y - r * 0.6, x + r * 0.6, y + r * 0.6], fill=col or ASH)
        else: flake(d, x, y, r, col or SNOW)

def rain(d, t, n=70, top=None, bottom=None, col=(130, 160, 200)):
    rng = random.Random(41); top = VY0 - 20 if top is None else top; bottom = VY1 - 40 if bottom is None else bottom
    for i in range(n):
        x = rng.uniform(-80, W); y = top + (t * rng.uniform(700, 1000) + rng.uniform(0, 700)) % (bottom - top)
        d.line([(x, y), (x - 14, y + 46)], fill=col, width=3)

def bolt(d, x, y, s, col=None):
    pts = [(x, y), (x - 50 * s, y + 130 * s), (x + 10 * s, y + 130 * s), (x - 60 * s, y + 290 * s), (x + 70 * s, y + 95 * s), (x + 10 * s, y + 95 * s), (x + 50 * s, y)]
    d.polygon(pts, fill=col or HOT)

def house(d, x, ground, w, h, col, roof, lit=True, snow=0.0):
    d.rectangle([x, ground - h, x + w, ground], fill=col)
    d.polygon([(x - 16, ground - h), (x + w / 2, ground - h - w * 0.42), (x + w + 16, ground - h)], fill=roof)
    if snow > 0:
        d.polygon([(x - 16, ground - h), (x + w / 2, ground - h - w * 0.42), (x + w + 16, ground - h), (x + w / 2, ground - h - w * 0.42 + 26 * snow + 14)], fill=SNOW)
    for i in range(max(1, int(w // 90))):
        wx = x + 26 + i * 90
        d.rectangle([wx, ground - h + 34, wx + 40, ground - h + 86], fill=HOT if lit else shade(col, 0.6))
    d.rectangle([x + w / 2 - 20, ground - 70, x + w / 2 + 20, ground], fill=shade(col, 0.55))

def tree(d, x, ground, s, bare=True, col=None):
    col = col or shade(STEEL, 0.6)
    d.line([(x, ground), (x, ground - 150 * s)], fill=col, width=max(3, int(12 * s)))
    if bare:
        for a, ln, yy in ((-50, 80, 90), (50, 70, 110), (-35, 60, 140), (40, 55, 150)):
            d.line([(x, ground - yy * s), (x + math.sin(math.radians(a)) * ln * s, ground - yy * s - math.cos(math.radians(a)) * ln * s)], fill=col, width=max(2, int(7 * s)))
    else:
        d.ellipse([x - 70 * s, ground - 270 * s, x + 70 * s, ground - 120 * s], fill=LEAF)

def cal_card(d, x, y, month, year, col, s=1.0):
    wd, hg = 135 * s, 160 * s
    d.rounded_rectangle([x - wd, y - hg, x + wd, y + hg], 26 * s, fill=CREAM)
    d.rounded_rectangle([x - wd, y - hg, x + wd, y - hg + 96 * s], 26 * s, fill=col)
    d.rectangle([x - wd, y - hg + 60 * s, x + wd, y - hg + 96 * s], fill=col)
    text_c(d, (x, y - hg + 50 * s), str(year), font('inter', 40 * s), INK)
    text_c(d, (x, y + 50 * s), month, font('anton', 130 * s), INK)

def ghost(d, x, y, s, col=None):
    col = col or SNOW
    d.pieslice([x - 40 * s, y - 50 * s, x + 40 * s, y + 30 * s], 180, 360, fill=col)
    d.rectangle([x - 40 * s, y - 10 * s, x + 40 * s, y + 46 * s], fill=col)
    for i in range(3):
        d.ellipse([x - 40 * s + i * 27 * s, y + 32 * s, x - 14 * s + i * 27 * s, y + 58 * s], fill=col)
    for sx in (-14, 14):
        d.ellipse([x + sx * s - 7 * s, y - 18 * s, x + sx * s + 7 * s, y - 2 * s], fill=INK)

def bat(d, x, y, s, flap, col=None):
    col = col or INK; up = math.sin(flap) * 34 * s
    d.ellipse([x - 13 * s, y - 16 * s, x + 13 * s, y + 20 * s], fill=col)
    for sg in (-1, 1):
        d.polygon([(x, y - 6 * s), (x + sg * 50 * s, y - 30 * s - up), (x + sg * 100 * s, y - up * 0.4), (x + sg * 74 * s, y + 10 * s - up * 0.2),
                   (x + sg * 54 * s, y - 2 * s), (x + sg * 34 * s, y + 16 * s), (x + sg * 16 * s, y + 4 * s)], fill=col)
        d.polygon([(x + sg * 4 * s, y - 14 * s), (x + sg * 12 * s, y - 32 * s), (x + sg * 14 * s, y - 12 * s)], fill=col)

def wheel(d, x, y, r, rot, col):
    d.ellipse([x - r, y - r, x + r, y + r], outline=col, width=9)
    for k in range(6):
        a = rot + k * math.pi / 3
        d.line([(x, y), (x + math.cos(a) * r, y + math.sin(a) * r)], fill=col, width=4)

def wagon(d, x, ground, s, t):
    r = 38 * s; by = ground - r - 8 * s
    d.rectangle([x - 90 * s, by - 44 * s, x + 90 * s, by], fill=(132, 92, 58))
    d.pieslice([x - 96 * s, by - 150 * s, x + 96 * s, by + 60 * s], 180, 360, fill=CREAM)
    for wx in (-58, 58): wheel(d, x + wx * s, ground - r, r, t * 4, (70, 50, 36))
    d.line([(x + 90 * s, by - 16 * s), (x + 170 * s, by - 6 * s)], fill=(70, 50, 36), width=max(2, int(7 * s)))

def draisine(d, x, ground, t, col):
    r = 72; wy = ground - r; rot = t * 3.4
    wheel(d, x - 120, wy, r, rot, CREAM); wheel(d, x + 120, wy, r, rot, CREAM)
    d.line([(x - 120, wy), (x - 30, wy - 70), (x + 96, wy - 70), (x + 120, wy)], fill=(150, 104, 62), width=16, joint='curve')
    d.line([(x + 96, wy - 70), (x + 86, wy - 150), (x + 50, wy - 160)], fill=(150, 104, 62), width=10, joint='curve')
    hip = (x - 20, wy - 86); sh = (x + 14, wy - 200)
    for k in (0, math.pi):
        sw = math.sin(t * 6 + k)
        knee = (hip[0] + 26 + sw * 30, hip[1] + 64); foot = (knee[0] - 10 + sw * 44, ground - (12 if sw > 0 else 0) - max(0, -sw) * 30)
        d.line([hip, knee, foot], fill=col, width=15, joint='curve')
    d.line([hip, sh], fill=col, width=28)
    d.line([sh, (x + 46, wy - 176), (x + 60, wy - 156)], fill=col, width=13, joint='curve')
    d.ellipse([sh[0] - 4, sh[1] - 66, sh[0] + 52, sh[1] - 10], fill=col)
    d.rectangle([sh[0] - 8, sh[1] - 92, sh[0] + 56, sh[1] - 62], fill=INK); d.rectangle([sh[0] - 22, sh[1] - 66, sh[0] + 70, sh[1] - 56], fill=INK)   # top hat

# ----- drawings for the "sense of time" facts -----
SAND, STONE = (232, 190, 110), (206, 186, 156)

def pyramid(d, cx, ground, w, h, k=1.0, col=None, n=9):
    """A stepped pyramid built row by row; k 0..1 is how much of it stands."""
    col = col or SAND
    for i in range(n):
        if i / n >= k: break
        y0, y1 = ground - h * i / n, ground - h * (i + 1) / n
        a, b = w / 2 * (1 - i / n), w / 2 * (1 - (i + 1) / n)
        d.polygon([(cx - a, y0), (cx - b, y1), (cx, y1), (cx, y0)], fill=col)
        d.polygon([(cx, y0), (cx, y1), (cx + b, y1), (cx + a, y0)], fill=shade(col, 0.72))
        d.line([(cx - a, y0), (cx + a, y0)], fill=shade(col, 0.55), width=3)

def queen(d, x, y, s):
    """A simple Egyptian queen: gold striped headdress, collar and robe. (x, y) is the feet."""
    hy = y - 250 * s
    d.polygon([(x - 62 * s, hy - 40 * s), (x + 62 * s, hy - 40 * s), (x + 78 * s, hy + 110 * s), (x - 78 * s, hy + 110 * s)], fill=GOLD)
    for i in range(5):
        yy = hy - 26 * s + i * 30 * s
        d.line([(x - (64 + i * 3) * s, yy), (x + (64 + i * 3) * s, yy)], fill=(30, 90, 150), width=max(2, int(9 * s)))
    d.ellipse([x - 42 * s, hy - 34 * s, x + 42 * s, hy + 56 * s], fill=(204, 148, 100))
    d.rounded_rectangle([x - 66 * s, hy + 80 * s, x + 66 * s, y], 26 * s, fill=CREAM)
    d.pieslice([x - 66 * s, hy + 40 * s, x + 66 * s, hy + 150 * s], 0, 180, fill=GOLD)
    d.ellipse([x - 9 * s, hy - 62 * s, x + 9 * s, hy - 36 * s], fill=RED)

def mammoth(d, x, ground, s, t):
    """A woolly mammoth facing right, feet on the ground at x."""
    fur, dark = (128, 82, 50), (92, 58, 36); bob = math.sin(t * 3) * 6 * s
    for i, lx in enumerate((-120, -60, 60, 120)):
        sw = math.sin(t * 3 + i * 1.6) * 16 * s
        d.rounded_rectangle([x + lx * s - 26 * s + sw, ground - 150 * s, x + lx * s + 26 * s + sw, ground], 16 * s, fill=dark if i % 2 else fur)
    d.ellipse([x - 190 * s, ground - 330 * s + bob, x + 150 * s, ground - 90 * s + bob], fill=fur)
    d.ellipse([x + 20 * s, ground - 390 * s + bob, x + 200 * s, ground - 190 * s + bob], fill=fur)          # shoulder hump
    hx, hy = x + 215 * s, ground - 290 * s + bob
    d.ellipse([hx - 80 * s, hy - 90 * s, hx + 70 * s, hy + 80 * s], fill=fur)                              # head
    d.ellipse([hx - 60 * s, hy - 120 * s, hx + 30 * s, hy - 50 * s], fill=fur)
    d.ellipse([hx - 78 * s, hy - 40 * s, hx - 20 * s, hy + 50 * s], fill=dark)                              # ear
    tr = [(hx + 50 * s, hy + 20 * s), (hx + 78 * s, hy + 120 * s), (hx + 70 * s, hy + 210 * s + math.sin(t * 2) * 10 * s), (hx + 110 * s, hy + 240 * s + math.sin(t * 2) * 14 * s)]
    d.line(tr, fill=fur, width=max(4, int(38 * s)), joint='curve')
    d.arc([hx - 10 * s, hy - 40 * s, hx + 230 * s, hy + 170 * s], 20, 165, fill=SNOW, width=max(3, int(17 * s)))   # tusk
    d.ellipse([hx + 14 * s, hy - 26 * s, hx + 30 * s, hy - 10 * s], fill=INK)
    for i in range(9):                                                                                    # shaggy belly
        fx = x - 150 * s + i * 34 * s
        d.polygon([(fx, ground - 120 * s + bob), (fx + 34 * s, ground - 120 * s + bob), (fx + 17 * s, ground - 78 * s + bob)], fill=dark)
    d.line([(x - 185 * s, ground - 230 * s + bob), (x - 215 * s, ground - 150 * s + bob)], fill=dark, width=max(3, int(11 * s)))

def lander(d, x, ground, s):
    d.line([(x - 60 * s, ground - 70 * s), (x - 110 * s, ground)], fill=STEEL, width=max(3, int(9 * s))); d.line([(x + 60 * s, ground - 70 * s), (x + 110 * s, ground)], fill=STEEL, width=max(3, int(9 * s)))
    for fx in (-110, 110): d.ellipse([x + fx * s - 22 * s, ground - 8 * s, x + fx * s + 22 * s, ground + 8 * s], fill=STEEL)
    d.rectangle([x - 78 * s, ground - 130 * s, x + 78 * s, ground - 62 * s], fill=(214, 168, 62))
    d.polygon([(x - 54 * s, ground - 130 * s), (x - 36 * s, ground - 220 * s), (x + 36 * s, ground - 220 * s), (x + 54 * s, ground - 130 * s)], fill=shade(STONE, 0.9))
    d.rectangle([x - 14 * s, ground - 196 * s, x + 14 * s, ground - 160 * s], fill=INK)
    d.line([(x + 30 * s, ground - 220 * s), (x + 70 * s, ground - 270 * s)], fill=STEEL, width=max(2, int(6 * s))); d.ellipse([x + 54 * s, ground - 296 * s, x + 98 * s, ground - 252 * s], fill=CREAM)

def tower(d, x, ground, w=230, h=430):
    """A gothic college tower."""
    c = STONE
    d.rectangle([x - w / 2, ground - h, x + w / 2, ground], fill=c)
    d.rectangle([x, ground - h, x + w / 2, ground], fill=shade(c, 0.86))
    for i in range(7):
        bx = x - w / 2 + i * w / 6.5
        if i % 2 == 0: d.rectangle([bx, ground - h - 26, bx + w / 13 * 1.6, ground - h], fill=c)
    for sx in (-w / 2, w / 2):
        d.polygon([(sx + x - 16, ground - h), (sx + x, ground - h - 120), (sx + x + 16, ground - h)], fill=shade(c, 0.8))
    for row in range(3):
        for col_ in (-1, 1):
            wx, wy = x + col_ * w * 0.22, ground - h + 60 + row * 118
            d.rectangle([wx - 20, wy + 20, wx + 20, wy + 80], fill=(60, 80, 110)); d.pieslice([wx - 20, wy, wx + 20, wy + 40], 180, 360, fill=(60, 80, 110))
    d.rectangle([x - 30, ground - 76, x + 30, ground], fill=(96, 62, 40)); d.pieslice([x - 30, ground - 106, x + 30, ground - 46], 180, 360, fill=(96, 62, 40))

def temple(d, x, ground, w=400, h=330):
    """A stepped Mesoamerican temple with a central stair and a shrine on top."""
    c = (196, 112, 72); n = 5
    for i in range(n):
        a = w / 2 * (1 - i * 0.16); y0, y1 = ground - h * 0.8 * i / n, ground - h * 0.8 * (i + 1) / n
        d.rectangle([x - a, y1, x + a, y0], fill=c if i % 2 == 0 else shade(c, 0.88))
    d.polygon([(x - 46, ground), (x - 30, ground - h * 0.8), (x + 30, ground - h * 0.8), (x + 46, ground)], fill=shade(c, 0.7))
    for i in range(12): d.line([(x - 44 + i * 0.4, ground - i * h * 0.8 / 12), (x + 44 - i * 0.4, ground - i * h * 0.8 / 12)], fill=shade(c, 0.5), width=3)
    d.rectangle([x - 62, ground - h, x + 62, ground - h * 0.8], fill=shade(c, 0.8)); d.rectangle([x - 18, ground - h + 16, x + 18, ground - h * 0.8], fill=INK)
    d.rectangle([x - 74, ground - h - 16, x + 74, ground - h], fill=GOLD)

def hourglass(d, cx, cy, hw, hh, t, period=6.0):
    k = (t / period) % 1
    d.rounded_rectangle([cx - hw - 26, cy - hh - 30, cx + hw + 26, cy - hh], 12, fill=GOLD); d.rounded_rectangle([cx - hw - 26, cy + hh, cx + hw + 26, cy + hh + 30], 12, fill=GOLD)
    glass = mix(BG1, CREAM, 0.22)
    d.polygon([(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + 14, cy), (cx - 14, cy)], fill=glass); d.polygon([(cx - 14, cy), (cx + 14, cy), (cx + hw, cy + hh), (cx - hw, cy + hh)], fill=glass)
    a = (1 - k) ** 0.5; ty = cy - hh * a                                             # sand left in the top
    d.polygon([(cx - (hw - 8) * a - 6, ty), (cx + (hw - 8) * a + 6, ty), (cx + 10, cy - 4), (cx - 10, cy - 4)], fill=SAND)
    b = k ** 0.5; by = cy + hh - 6                                                   # pile at the bottom
    d.polygon([(cx - (hw - 10) * b - 8, by), (cx + (hw - 10) * b + 8, by), (cx, by - hh * 0.72 * b)], fill=SAND)
    d.line([(cx, cy - 4), (cx, by)], fill=SAND, width=7)
    for sx in (-1, 1): d.line([(cx + sx * (hw + 10), cy - hh), (cx + sx * (hw + 10), cy + hh)], fill=shade(GOLD, 0.8), width=10)

# ----- silhouette drawings for the jungle soldier story -----
SIL = (14, 8, 22)

def sun_disc(d, x, y, r, col=(255, 214, 120)):
    d.ellipse([x - r * 1.18, y - r * 1.18, x + r * 1.18, y + r * 1.18], fill=mix(BG1, col, 0.35))
    d.ellipse([x - r, y - r, x + r, y + r], fill=col)

def palm(d, x, ground, s, lean=0.3, t=0.0, col=None):
    col = col or SIL
    pts = [(x + lean * (j / 6) ** 2 * 260 * s, ground - j * 78 * s) for j in range(7)]
    d.line(pts, fill=col, width=max(3, int(24 * s)), joint='curve')
    xt, yt = pts[-1]
    for i, a in enumerate((-172, -140, -108, -74, -40, -8, 24, 156)):
        a = math.radians(a + math.sin(t * 1.3 + i) * 4); L = 250 * s
        fr = [(xt + math.cos(a) * L * k / 6, yt + math.sin(a) * L * k / 6 + (k / 6) ** 2 * 120 * s) for k in range(7)]
        d.line(fr, fill=col, width=max(2, int(15 * s)), joint='curve')
        for k in range(1, 7):                                           # leaflets hanging off the frond
            fx, fy = fr[k]; d.line([(fx, fy), (fx - math.cos(a) * 14 * s, fy + 44 * s * (1 - k / 9))], fill=col, width=max(2, int(7 * s)))

def jungle_floor(d, ground, col=None, seed=5):
    col = col or SIL; rng = random.Random(seed)
    pts = [(0, ground + 44)] + [(x, ground - 14 - rng.uniform(0, 26)) for x in range(0, W + 1, 54)] + [(W, ground + 44)]
    d.polygon(pts, fill=col)
    for i in range(60):
        gx = rng.uniform(0, W); h = rng.uniform(26, 74)
        d.polygon([(gx - 7, ground - 12), (gx + rng.uniform(-18, 18), ground - 12 - h), (gx + 7, ground - 12)], fill=col)

def soldier(d, x, ground, s, pose='stand', f=1, q=1.0, col=None, rifle=True, cap=True, pack=True):
    """A silhouette soldier, feet at (x, ground). f = 1 faces right, -1 left. q < 1 crouches."""
    col = col or SIL; Y = lambda v: ground - v * s * q
    for sg in (-1, 1): d.line([(x, Y(160)), (x + sg * (30 + (1 - q) * 70) * s, Y(78)), (x + sg * 30 * s, ground)], fill=col, width=max(3, int(30 * s)), joint='curve')
    if pack: d.rounded_rectangle([x - f * 70 * s if f > 0 else x + 30 * s, Y(290), x - f * 30 * s if f > 0 else x + 70 * s, Y(170)], 10 * s, fill=col)
    d.rounded_rectangle([x - 38 * s, Y(300), x + 38 * s, Y(140)], 16 * s, fill=col)
    hy = Y(342); d.ellipse([x - 34 * s, hy - 34 * s, x + 34 * s, hy + 34 * s], fill=col)
    if cap:
        d.pieslice([x - 38 * s, hy - 46 * s, x + 38 * s, hy + 20 * s], 180, 360, fill=col)
        d.rectangle([x, hy - 16 * s, x + f * 58 * s, hy - 6 * s] if f > 0 else [x - 58 * s, hy - 16 * s, x, hy - 6 * s], fill=col)
        d.polygon([(x - f * 34 * s, hy - 10 * s), (x - f * 44 * s, hy + 40 * s), (x - f * 20 * s, hy + 30 * s)], fill=col)
    sh = (x + f * 30 * s, Y(280))
    if pose == 'salute': d.line([sh, (x + f * 84 * s, Y(300)), (x + f * 34 * s, hy - 8 * s)], fill=col, width=max(3, int(20 * s)), joint='curve')
    elif pose == 'point': d.line([sh, (x + f * 150 * s, Y(300))], fill=col, width=max(3, int(20 * s)))
    elif pose == 'offer': d.line([sh, (x + f * 110 * s, Y(230))], fill=col, width=max(3, int(20 * s)))
    else: d.line([sh, (x + f * 44 * s, Y(170))], fill=col, width=max(3, int(20 * s)))
    if rifle: d.line([(x - f * 14 * s, Y(120)), (x - f * 60 * s, Y(440))], fill=col, width=max(3, int(11 * s)))

def paper(d, x, y, w, h, ang, col):
    c, s_ = math.cos(ang), math.sin(ang)
    d.polygon([(x + (dx * c - dy * s_), y + (dx * s_ + dy * c)) for dx, dy in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))], fill=col)

# ----- channel trailer drawings -----
def cabinet(d, cx, ground, t, open_k, labels):
    """A tall archive cabinet; the middle drawer slides out and labelled files rise from it."""
    w, h = 380, 440; x0, x1, top = cx - w / 2, cx + w / 2, ground - h
    wood, dark = shade(GOLD, 0.55), shade(GOLD, 0.38)
    d.rounded_rectangle([x0, top, x1, ground], 18, fill=wood)
    d.rectangle([x1 - 60, top + 10, x1 - 10, ground], fill=dark)
    for i in range(3):
        y0 = top + 24 + i * 138; off = open_k * 150 if i == 1 else 0
        d.rounded_rectangle([x0 + 24 + off * 0.1, y0, x1 - 24 + off * 0.1, y0 + 116], 12, fill=shade(GOLD, 0.7))
        d.rounded_rectangle([cx - 60, y0 + 46, cx + 60, y0 + 70], 12, fill=CREAM)
        if i == 1 and open_k > 0:                                       # drawer front pulled toward us
            d.rounded_rectangle([x0 - 26 * open_k, y0 + 116, x1 + 26 * open_k, y0 + 116 + 60 * open_k], 10, fill=shade(GOLD, 0.82))
    for j, lab in enumerate(labels):
        p = back((t - 0.6 - j * 0.32) / 0.45)
        if p <= 0.02: continue
        a = math.radians(-168 + j * (156 / max(1, len(labels) - 1)))
        fx = cx + math.cos(a) * 400 * min(p, 1.05); fy = top + 60 + math.sin(a) * 150 * min(p, 1.05) + math.sin(t * 2 + j) * 10
        col = POP[j % len(POP)]
        d.rounded_rectangle([fx - 84, fy - 54, fx + 84, fy + 54], 12, fill=col)
        d.rounded_rectangle([fx - 84, fy - 74, fx - 18, fy - 44], 10, fill=col)
        text_c(d, (fx, fy + 4), lab, font('anton', 58), INK)

def mini_icon(d, kind, x, y, s, t):
    if kind == 'emu': emu(d, x, y + 60 * s, 0.38 * s, t, face=1)
    elif kind == 'dancer': dancer(d, x, y + 70 * s, 0.42 * s, t * 1.4, POP[0], style=1)
    elif kind == 'palm': palm(d, x, y + 80 * s, 0.32 * s, 0.3, t, col=INK)
    elif kind == 'volcano':
        ty = volcano(d, x, y + 60 * s, w=170 * s, h=120 * s); d.ellipse([x - 22 * s, ty - 50 * s, x + 22 * s, ty - 6 * s], fill=FIRE)
    elif kind == 'wave': wave(d, x + 70 * s, y + 60 * s, 90 * s, t, left=x - 90 * s)
    elif kind == 'pyramid': pyramid(d, x, y + 60 * s, 170 * s, 120 * s)

# ----- ocean liner drawings (Violet Jessop story) -----
LIGHT, FUNNEL = (255, 222, 140), (214, 170, 96)

def liner(d, x, wl, s, tilt=0.0, hull=None, lights=True, funnels=4, band=None, cross=False, deck=None):
    """An ocean liner side view, bow to the right, waterline centre at (x, wl). tilt > 0 dips the bow."""
    hull = hull or INK; deck = deck or mix(hull, CREAM, 0.25)
    c, sn = math.cos(tilt), math.sin(tilt)
    R = lambda px, py: (x + (px * c - py * sn) * s, wl + (px * sn + py * c) * s)
    poly = lambda pts, col: d.polygon([R(px, py) for px, py in pts], fill=col)
    poly([(-330, 0), (320, 0), (385, -112), (-345, -112), (-362, -64)], hull)
    if band: poly([(-340, -40), (355, -40), (364, -56), (-350, -56)], band)
    poly([(-300, -112), (300, -112), (300, -150), (-300, -150)], deck)
    poly([(-240, -150), (220, -150), (220, -186), (-240, -186)], mix(deck, CREAM, 0.3))
    for i in range(funnels):
        fx = -170 + i * (360 / max(1, funnels - 1)) if funnels > 1 else 0
        poly([(fx - 24, -186), (fx + 24, -186), (fx + 30, -318), (fx - 18, -318)], FUNNEL)
        poly([(fx - 20, -296), (fx + 29, -296), (fx + 30, -318), (fx - 18, -318)], INK)
    d.line([R(-300, -150), R(-280, -380)], fill=mix(hull, CREAM, 0.4), width=max(2, int(5 * s)))
    d.line([R(280, -150), R(300, -380)], fill=mix(hull, CREAM, 0.4), width=max(2, int(5 * s)))
    if cross:
        for cxp in (-170, 160):
            poly([(cxp - 10, -96), (cxp + 10, -96), (cxp + 10, -22), (cxp - 10, -22)], (214, 40, 46))
            poly([(cxp - 36, -69), (cxp + 36, -69), (cxp + 36, -49), (cxp - 36, -49)], (214, 40, 46))
    if lights:
        for row in (-82, -130, -168):
            for i in range(-10, 11):
                px = i * 29
                if abs(px) > (300 if row < -100 else 320) or (row == -168 and abs(px + 10) > 215): continue
                if (i * 7 + row) % 5 == 0: continue
                cx_, cy_ = R(px, row); r = 3.5 * s
                d.ellipse([cx_ - r, cy_ - r, cx_ + r, cy_ + r], fill=LIGHT)

def warship(d, x, wl, s):
    col = STEEL; R = lambda px, py: (x + px * s, wl + py * s)
    d.polygon([R(-280, 0), R(230, 0), R(300, 18), R(262, -88), R(-292, -88)], fill=col)
    d.polygon([R(-160, -88), R(120, -88), R(110, -140), R(-150, -140)], fill=shade(col, 1.15))
    for fx in (-90, 10): d.polygon([R(fx - 20, -140), R(fx + 20, -140), R(fx + 18, -250), R(fx - 18, -250)], fill=shade(col, 0.8))
    d.line([R(80, -140), R(90, -330)], fill=shade(col, 0.8), width=max(2, int(6 * s)))

def water(d, y, t, dark=False):
    """The sea from y down, with moving wave lines."""
    d.rectangle([0, y, W, VY1 + 60], fill=shade(LIQ, 0.6) if dark else LIQ)
    for i in range(7):
        yy = y + 16 + i * 30; off = math.sin(t * 1.3 + i * 1.7) * 40
        for k in range(5):
            x0 = (k * 260 + off + i * 90) % (W + 200) - 120
            d.line([(x0, yy), (x0 + 120, yy)], fill=mix(LIQ, CREAM, 0.25 - i * 0.025), width=5)

def moon(d, x, y, r):
    d.ellipse([x - r * 1.6, y - r * 1.6, x + r * 1.6, y + r * 1.6], fill=mix(BG1, CREAM, 0.12))
    d.ellipse([x - r, y - r, x + r, y + r], fill=CREAM)
    d.ellipse([x - r * 0.4, y - r * 0.3, x - r * 0.1, y], fill=mix(CREAM, STEEL, 0.25))

def iceberg(d, x, wl, s):
    ice, sh = (226, 242, 255), (150, 196, 236)
    d.polygon([(x - 160 * s, wl), (x - 110 * s, wl - 150 * s), (x - 40 * s, wl - 230 * s), (x + 10 * s, wl - 330 * s), (x + 70 * s, wl - 210 * s), (x + 150 * s, wl - 120 * s), (x + 190 * s, wl)], fill=ice)
    d.polygon([(x + 10 * s, wl - 330 * s), (x + 70 * s, wl - 210 * s), (x + 150 * s, wl - 120 * s), (x + 190 * s, wl), (x + 40 * s, wl)], fill=sh)

def lifeboat(d, x, wl, s, t, baby=True):
    b = math.sin(t * 1.8) * 6 * s; r = math.sin(t * 1.4) * 0.04
    for i, px in enumerate((-110, -55, 0, 55, 110)):
        hx = x + px * s; hy = wl - 70 * s + b + px * r * s
        d.ellipse([hx - 18 * s, hy - 52 * s, hx + 18 * s, hy - 16 * s], fill=INK)
        d.rounded_rectangle([hx - 22 * s, hy - 18 * s, hx + 22 * s, hy + 30 * s], 10 * s, fill=INK)
        if baby and i == 2: d.ellipse([hx - 30 * s, hy - 8 * s, hx + 6 * s, hy + 16 * s], fill=CREAM)
    d.polygon([(x - 190 * s, wl - 60 * s + b), (x + 190 * s, wl - 60 * s + b), (x + 150 * s, wl + 6 * s + b), (x - 150 * s, wl + 6 * s + b)], fill=(150, 104, 62))
    d.line([(x - 190 * s, wl - 60 * s + b), (x + 190 * s, wl - 60 * s + b)], fill=(190, 140, 90), width=max(2, int(8 * s)))
    d.line([(x + 40 * s, wl - 50 * s + b), (x + 220 * s, wl + 30 * s + b)], fill=(130, 90, 54), width=max(2, int(8 * s)))

def propeller(d, cx, cy, r, ang):
    for k in range(3):
        a = ang + k * 2 * math.pi / 3
        p1 = (cx + math.cos(a - 0.35) * r * 0.25, cy + math.sin(a - 0.35) * r * 0.25)
        p2 = (cx + math.cos(a - 0.2) * r, cy + math.sin(a - 0.2) * r)
        p3 = (cx + math.cos(a + 0.25) * r * 0.95, cy + math.sin(a + 0.25) * r * 0.95)
        p4 = (cx + math.cos(a + 0.4) * r * 0.25, cy + math.sin(a + 0.4) * r * 0.25)
        d.polygon([p1, p2, p3, p4], fill=FUNNEL)
    d.ellipse([cx - r * 0.2, cy - r * 0.2, cx + r * 0.2, cy + r * 0.2], fill=shade(FUNNEL, 0.7))

def bubbles(d, t, x0, x1, y0, y1, n=24, seed=3):
    rng = random.Random(seed)
    for i in range(n):
        x = rng.uniform(x0, x1) + math.sin(t * 2 + i) * 14; y = y1 - (t * rng.uniform(60, 140) + rng.uniform(0, y1 - y0)) % (y1 - y0)
        r = rng.uniform(5, 16); d.ellipse([x - r, y - r, x + r, y + r], outline=mix(LIQ, CREAM, 0.5), width=3)

# ----- "on this day" drawings -----
def tear_calendar(d, cx, cy, s, month, day, sub='', tear=0.0, nxt=None):
    """A tear-off desk calendar. tear 0..1 peels the top page off to reveal nxt."""
    w, h = 300 * s, 360 * s
    d.rounded_rectangle([cx - w + 14 * s, cy - h + 20 * s, cx + w + 14 * s, cy + h + 20 * s], 26 * s, fill=shade(BG0, 0.7))
    def page(dd, num, col=CREAM):
        d.rounded_rectangle([cx - w, cy - h, cx + w, cy + h], 26 * s, fill=col)
        d.rounded_rectangle([cx - w, cy - h, cx + w, cy - h + 150 * s], 26 * s, fill=RED); d.rectangle([cx - w, cy - h + 100 * s, cx + w, cy - h + 150 * s], fill=RED)
        text_c(d, (cx, cy - h + 78 * s), month, font('anton', 92 * s), CREAM)
        text_c(d, (cx, cy + 50 * s), str(num), font('anton', 330 * s), INK)
        if sub: text_c(d, (cx, cy + h - 56 * s), sub, font('inter', 40 * s), shade(INK, 2.4))
    page(d, nxt if (tear > 0 and nxt is not None) else day)
    if 0 < tear < 1 and nxt is not None:                                   # the old page falls away
        k = ease(tear); pw, ph = w * (1 - 0.45 * k), h * (1 - 0.45 * k)
        px, py = cx + 420 * k * s, cy + 200 * k * s; a = 0.9 * k
        c_, s_ = math.cos(a), math.sin(a)
        pts = [(px + (dx * c_ - dy * s_), py + (dx * s_ + dy * c_)) for dx, dy in ((-pw, -ph), (pw, -ph), (pw, ph), (-pw, ph))]
        d.polygon(pts, fill=mix(CREAM, BG1, 0.25 * k))
        mx, my = px - (0 * c_ - 40 * s_), py + (0 * s_ + 40 * c_)
        text_c(d, (mx, my), str(day), font('anton', 300 * s * (1 - 0.45 * k)), mix(INK, BG1, 0.5 * k))
    for rx in (-150, 0, 150):                                               # binder rings
        d.rounded_rectangle([cx + rx * s - 14 * s, cy - h - 40 * s, cx + rx * s + 14 * s, cy - h + 30 * s], 12 * s, fill=STEEL)

def crown(d, cx, cy, s, t):
    g, dk = GOLD, shade(GOLD, 0.72)
    for i in range(12):                                                     # light rays
        a = i * math.pi / 6 + t * 0.25
        d.polygon([(cx, cy), (cx + math.cos(a - 0.08) * 420 * s, cy + math.sin(a - 0.08) * 420 * s), (cx + math.cos(a + 0.08) * 420 * s, cy + math.sin(a + 0.08) * 420 * s)], fill=mix(BG1, GOLD, 0.18))
    d.rounded_rectangle([cx - 260 * s, cy + 120 * s, cx + 260 * s, cy + 190 * s], 30 * s, fill=RED)        # cushion
    d.polygon([(cx - 210 * s, cy + 120 * s), (cx - 240 * s, cy - 130 * s), (cx - 120 * s, cy - 10 * s), (cx, cy - 200 * s), (cx + 120 * s, cy - 10 * s), (cx + 240 * s, cy - 130 * s), (cx + 210 * s, cy + 120 * s)], fill=g)
    d.rectangle([cx - 210 * s, cy + 50 * s, cx + 210 * s, cy + 120 * s], fill=dk)
    for jx, col in ((-120, RED), (0, (60, 140, 230)), (120, RED)): d.ellipse([cx + jx * s - 22 * s, cy + 63 * s, cx + jx * s + 22 * s, cy + 107 * s], fill=col)
    for tx, ty in ((-240, -130), (0, -200), (240, -130)): d.ellipse([tx * s + cx - 22 * s, ty * s + cy - 22 * s, tx * s + cx + 22 * s, ty * s + cy + 22 * s], fill=CREAM)

def wooden_mouse(d, cx, ground, s, t):
    wd, dk = (176, 116, 62), (130, 82, 42)
    d.rounded_rectangle([cx - 200 * s, ground - 210 * s, cx + 200 * s, ground], 30 * s, fill=wd)
    for i in range(5): d.line([(cx - 180 * s, ground - (40 + i * 34) * s), (cx + 180 * s, ground - (46 + i * 34) * s)], fill=dk, width=max(2, int(4 * s)))
    d.rounded_rectangle([cx + 70 * s, ground - 250 * s, cx + 150 * s, ground - 206 * s], 10 * s, fill=RED)   # the button
    d.ellipse([cx - 150 * s, ground - 30 * s, cx - 90 * s, ground + 30 * s], fill=INK); d.ellipse([cx + 90 * s, ground - 30 * s, cx + 150 * s, ground + 30 * s], fill=INK)
    cord = [(cx - 200 * s, ground - 120 * s), (cx - 290 * s, ground - 150 * s), (cx - 330 * s, ground - 300 * s), (cx - 300 * s, ground - 440 * s)]
    d.line(cord, fill=INK, width=max(3, int(12 * s)), joint='curve')

def monitor(d, cx, cy, s, t):
    d.rounded_rectangle([cx - 220 * s, cy - 170 * s, cx + 220 * s, cy + 150 * s], 30 * s, fill=(196, 186, 160))
    d.rounded_rectangle([cx - 180 * s, cy - 136 * s, cx + 180 * s, cy + 110 * s], 20 * s, fill=(20, 40, 30))
    for i in range(4): d.line([(cx - 150 * s, cy - 100 * s + i * 40 * s), (cx + (60 if i % 2 else 120) * s, cy - 100 * s + i * 40 * s)], fill=(80, 220, 120), width=max(2, int(6 * s)))
    ax, ay = cx + math.sin(t * 1.3) * 110 * s, cy + math.cos(t * 1.7) * 60 * s                 # cursor
    d.polygon([(ax, ay), (ax, ay + 50 * s), (ax + 14 * s, ay + 38 * s), (ax + 26 * s, ay + 60 * s), (ax + 36 * s, ay + 54 * s), (ax + 24 * s, ay + 34 * s), (ax + 40 * s, ay + 34 * s)], fill=CREAM)
    d.rectangle([cx - 60 * s, cy + 150 * s, cx + 60 * s, cy + 200 * s], fill=(170, 160, 136))

def lunar_rover(d, x, ground, s, t):
    body = (150, 156, 170)
    for wx in (-120, -40, 40, 120):
        r = 34 * s; d.ellipse([x + wx * s - r, ground - 2 * r, x + wx * s + r, ground], fill=INK)
        a = t * 3 + wx; d.line([(x + wx * s, ground - r), (x + wx * s + math.cos(a) * r, ground - r + math.sin(a) * r)], fill=STEEL, width=max(2, int(5 * s)))
    d.pieslice([x - 170 * s, ground - 210 * s, x + 170 * s, ground - 30 * s], 0, 180, fill=body)
    d.rectangle([x - 170 * s, ground - 124 * s, x + 170 * s, ground - 110 * s], fill=shade(body, 0.7))
    d.polygon([(x - 170 * s, ground - 124 * s), (x - 200 * s, ground - 230 * s), (x + 140 * s, ground - 300 * s), (x + 170 * s, ground - 124 * s)], fill=(60, 90, 160))  # open lid / solar panel
    for i in range(1, 5): d.line([(x - 170 * s + i * 66 * s, ground - 124 * s), (x - 200 * s + i * 68 * s, ground - 230 * s - i * 14 * s)], fill=(40, 60, 110), width=max(2, int(4 * s)))
    d.line([(x + 120 * s, ground - 140 * s), (x + 150 * s, ground - 360 * s)], fill=STEEL, width=max(2, int(5 * s)))
    d.ellipse([x + 186 * s, ground - 150 * s, x + 214 * s, ground - 122 * s], fill=LIGHT)

def candle(d, x, y, s, t, i=0):
    d.rectangle([x - 7 * s, y - 40 * s, x + 7 * s, y], fill=CREAM)
    fk = 1 + 0.25 * math.sin(t * 13 + i * 2)
    d.ellipse([x - 9 * s, y - 70 * s * fk, x + 9 * s, y - 38 * s], fill=HOT)

# ----- Apollo 11 drawings -----
MOONC = (176, 172, 166)

def moon_ground(d, ground, top=150):
    d.polygon([(x_, ground - top + 850 * (1 - math.sqrt(max(0, 1 - ((x_ - W / 2) / (W / 2 + 260)) ** 2)))) for x_ in range(-260, W + 261, 30)] + [(W + 260, ground + 40), (-260, ground + 40)], fill=MOONC)
    for cx_, cy_, r in ((160, ground - 40, 60), (700, ground - 90, 40), (930, ground - 20, 80), (420, ground - 10, 34)):
        d.ellipse([cx_ - r, cy_ - r * 0.36, cx_ + r, cy_ + r * 0.36], fill=shade(MOONC, 0.75))

def earth(d, x, y, r):
    d.ellipse([x - r, y - r, x + r, y + r], fill=(44, 110, 190))
    for bx, by, bw, bh in ((-0.3, -0.3, 0.7, 0.55), (0.35, 0.25, 0.55, 0.65), (-0.4, 0.4, 0.45, 0.3)):
        d.ellipse([x + bx * r - bw * r / 2, y + by * r - bh * r / 2, x + bx * r + bw * r / 2, y + by * r + bh * r / 2], fill=(110, 180, 110))
    d.ellipse([x - r * 0.5, y - r * 0.85, x + r * 0.2, y - r * 0.6], fill=(236, 244, 255))

def big_moon(d, x, y, r):
    d.ellipse([x - r, y - r, x + r, y + r], fill=MOONC)
    for bx, by, br in ((-0.35, -0.2, 0.22), (0.25, 0.3, 0.16), (0.3, -0.4, 0.12), (-0.1, 0.5, 0.1), (0.5, 0.0, 0.08)):
        d.ellipse([x + bx * r - br * r, y + by * r - br * r, x + bx * r + br * r, y + by * r + br * r], fill=shade(MOONC, 0.8))

def saturn_v(d, x, base, s, flame=0.0, t=0.0):
    W_, B = (240, 242, 248), INK
    if flame > 0:
        fk = 1 + 0.15 * math.sin(t * 30)
        d.polygon([(x - 46 * s, base), (x, base + 300 * s * flame * fk), (x + 46 * s, base)], fill=(255, 150, 40))
        d.polygon([(x - 26 * s, base), (x, base + 180 * s * flame * fk), (x + 26 * s, base)], fill=(255, 236, 160))
    d.rectangle([x - 50 * s, base - 300 * s, x + 50 * s, base], fill=W_)
    for yy in (-60, -150, -240): d.rectangle([x - 50 * s, base + (yy - 18) * s, x + 50 * s, base + yy * s], fill=B)
    for sg in (-1, 1): d.polygon([(x + sg * 50 * s, base - 60 * s), (x + sg * 86 * s, base), (x + sg * 50 * s, base)], fill=B)
    d.polygon([(x - 50 * s, base - 300 * s), (x - 38 * s, base - 350 * s), (x + 38 * s, base - 350 * s), (x + 50 * s, base - 300 * s)], fill=W_)
    d.rectangle([x - 38 * s, base - 470 * s, x + 38 * s, base - 350 * s], fill=W_); d.rectangle([x - 38 * s, base - 410 * s, x + 38 * s, base - 396 * s], fill=B)
    d.polygon([(x - 38 * s, base - 470 * s), (x - 22 * s, base - 520 * s), (x + 22 * s, base - 520 * s), (x + 38 * s, base - 470 * s)], fill=W_)
    d.polygon([(x - 22 * s, base - 520 * s), (x, base - 580 * s), (x + 22 * s, base - 520 * s)], fill=(200, 204, 214))
    d.line([(x, base - 580 * s), (x, base - 630 * s)], fill=(200, 204, 214), width=max(2, int(5 * s)))

def puff_cloud(d, x, y, t, n=16, spread=380, col=(220, 222, 230)):
    rng = random.Random(14)
    for i in range(n):
        a = rng.uniform(math.pi * 0.95, math.pi * 2.05); age = (t * 0.6 + i / n) % 1
        r = 40 + age * 90; px = x + math.cos(a) * spread * age; py = y + math.sin(a) * 60 * age - 20
        d.ellipse([px - r, py - r * 0.7, px + r, py + r * 0.7], fill=mix(col, BG1, age * 0.6))

def ascent_stage(d, x, base, s):
    c = (200, 204, 214)
    d.polygon([(x - 70 * s, base), (x - 80 * s, base - 70 * s), (x - 40 * s, base - 120 * s), (x + 50 * s, base - 120 * s), (x + 80 * s, base - 70 * s), (x + 70 * s, base)], fill=c)
    d.polygon([(x - 30 * s, base - 80 * s), (x - 6 * s, base - 100 * s), (x - 6 * s, base - 60 * s)], fill=INK)
    d.line([(x + 40 * s, base - 120 * s), (x + 60 * s, base - 180 * s)], fill=c, width=max(2, int(5 * s))); d.ellipse([x + 46 * s, base - 206 * s, x + 80 * s, base - 172 * s], fill=CREAM)

def descent_stage(d, x, ground, s):
    d.line([(x - 70 * s, ground - 70 * s), (x - 120 * s, ground)], fill=STEEL, width=max(3, int(9 * s))); d.line([(x + 70 * s, ground - 70 * s), (x + 120 * s, ground)], fill=STEEL, width=max(3, int(9 * s)))
    for fx in (-120, 120): d.ellipse([x + fx * s - 24 * s, ground - 8 * s, x + fx * s + 24 * s, ground + 8 * s], fill=STEEL)
    d.polygon([(x - 90 * s, ground - 140 * s), (x + 90 * s, ground - 140 * s), (x + 100 * s, ground - 66 * s), (x - 100 * s, ground - 66 * s)], fill=(214, 168, 62))
    for i in range(5): d.line([(x - 84 * s + i * 42 * s, ground - 136 * s), (x - 92 * s + i * 46 * s, ground - 70 * s)], fill=(180, 136, 40), width=max(2, int(3 * s)))

def capsule(d, x, y, s):
    d.polygon([(x - 70 * s, y), (x - 26 * s, y - 100 * s), (x + 26 * s, y - 100 * s), (x + 70 * s, y)], fill=(210, 214, 222))
    d.rounded_rectangle([x - 74 * s, y - 6 * s, x + 74 * s, y + 18 * s], 8 * s, fill=(120, 96, 70))
    d.ellipse([x - 12 * s, y - 70 * s, x + 12 * s, y - 46 * s], fill=INK)

def chutes(d, x, y, s, t):
    for i, dx in enumerate((-150, 0, 150)):
        cx_, cy_ = x + dx * s, y - 330 * s + abs(dx) * 0.25 * s + math.sin(t * 2 + i) * 6 * s
        d.line([(cx_ - 110 * s, cy_), (x, y - 100 * s)], fill=CREAM, width=max(1, int(3 * s))); d.line([(cx_ + 110 * s, cy_), (x, y - 100 * s)], fill=CREAM, width=max(1, int(3 * s)))
        for k in range(4):
            d.pieslice([cx_ - 110 * s, cy_ - 90 * s, cx_ + 110 * s, cy_ + 90 * s], 180 + k * 45, 180 + (k + 1) * 45, fill=(226, 60, 50) if k % 2 == 0 else (245, 245, 245))

def boot_print(d, x, y, s, a=0.0):
    c_, s_ = math.cos(a), math.sin(a); R = lambda px, py: (x + px * c_ * s - py * s_ * s, y + px * s_ * s + py * c_ * s)
    d.polygon([R(px, py) for px, py in ((-40, -160), (40, -160), (66, -110), (70, -20), (52, 40), (56, 130), (-56, 130), (-52, 40), (-70, -20), (-66, -110))], fill=shade(MOONC, 0.68))
    d.line([R(-56, 50), R(56, 50)], fill=shade(MOONC, 0.9), width=max(2, int(12 * s)))
    for k in range(9):
        yy = -130 + k * 30; d.line([R(-50, yy), R(50, yy)], fill=shade(MOONC, 0.52), width=max(2, int(8 * s)))

# ----- Zanzibar war drawings -----
WALL = (238, 232, 218)

def palace(d, cx, ground, s, damage=0.0, flag=1.0, t=0.0):
    """A white seafront palace with arcades and a central tower. damage 0..1 knocks it about."""
    w, h = 520 * s, 230 * s; x0, x1 = cx - w / 2, cx + w / 2
    d.rectangle([x0, ground - h, x1, ground], fill=WALL)
    d.rectangle([cx - 70 * s, ground - h - 170 * s, cx + 70 * s, ground - h], fill=WALL)
    d.polygon([(cx - 84 * s, ground - h - 170 * s), (cx, ground - h - 240 * s), (cx + 84 * s, ground - h - 170 * s)], fill=shade(WALL, 0.85))
    for row in range(2):
        for i in range(9):
            ax = x0 + 32 * s + i * 54 * s; ay = ground - h + 34 * s + row * 104 * s
            d.rectangle([ax, ay + 26 * s, ax + 30 * s, ay + 80 * s], fill=shade(WALL, 0.55))
            d.pieslice([ax, ay + 8 * s, ax + 30 * s, ay + 44 * s], 180, 360, fill=shade(WALL, 0.55))
    d.rectangle([x0, ground - h, x1, ground - h + 16 * s], fill=shade(WALL, 0.8))
    pole_top = ground - h - 240 * s - 150 * s
    d.line([(cx, ground - h - 240 * s), (cx, pole_top)], fill=INK, width=max(2, int(6 * s)))
    if flag > 0:
        fy = pole_top + (1 - flag) * 130 * s; wv = math.sin(t * 6) * 8 * s
        d.polygon([(cx, fy), (cx + 120 * s, fy + 10 * s + wv), (cx + 120 * s, fy + 70 * s + wv), (cx, fy + 60 * s)], fill=(206, 32, 42))
    if damage > 0:
        rng = random.Random(3)
        for i in range(int(14 * damage)):
            hx, hy = rng.uniform(x0 + 20 * s, x1 - 20 * s), rng.uniform(ground - h - 120 * s, ground - 30 * s)
            r = rng.uniform(18, 46) * s; d.ellipse([hx - r, hy - r * 0.8, hx + r, hy + r * 0.8], fill=shade(INK, 1.6))
        k = min(1, damage * 1.3)
        d.polygon([(x1 - 140 * s, ground - h), (x1 + 4, ground - h), (x1 + 4, ground - h + 160 * s * k), (x1 - 60 * s, ground - h + 60 * s * k)], fill=BG1 if False else shade(INK, 1.2))

def clock_face(d, cx, cy, r, hours, minutes, ring=None):
    d.ellipse([cx - r - 16, cy - r - 16, cx + r + 16, cy + r + 16], fill=ring or GOLD)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=CREAM)
    for i in range(12):
        a = math.radians(i * 30 - 90); L = 30 if i % 3 == 0 else 16
        d.line([(cx + math.cos(a) * (r - L - 8), cy + math.sin(a) * (r - L - 8)), (cx + math.cos(a) * (r - 8), cy + math.sin(a) * (r - 8))], fill=INK, width=8 if i % 3 == 0 else 5)
    ha = math.radians((hours % 12 + minutes / 60) * 30 - 90); ma = math.radians(minutes * 6 - 90)
    d.line([(cx, cy), (cx + math.cos(ha) * r * 0.52, cy + math.sin(ha) * r * 0.52)], fill=INK, width=16)
    d.line([(cx, cy), (cx + math.cos(ma) * r * 0.8, cy + math.sin(ma) * r * 0.8)], fill=RED, width=10)
    d.ellipse([cx - 16, cy - 16, cx + 16, cy + 16], fill=INK)

def shell_arcs(d, t, xs, x1, y1, n=6):
    """Shells flying from ships at xs (x, y) toward (x1, y1)."""
    for i in range(n):
        x0, y0 = xs[i % len(xs)]; u = (t * 0.9 + i / n) % 1
        x = x0 + (x1 - x0) * u; y = y0 + (y1 - y0) * u - math.sin(u * math.pi) * 260
        for k in range(4):
            uu = max(0, u - k * 0.03); xx = x0 + (x1 - x0) * uu; yy = y0 + (y1 - y0) * uu - math.sin(uu * math.pi) * 260
            r = 10 - k * 2; d.ellipse([xx - r, yy - r, xx + r, yy + r], fill=mix(HOT, BG1, k * 0.25))
        if u < 0.08:
            r = 40 * (1 - u / 0.08); d.ellipse([x0 - r, y0 - r, x0 + r, y0 + r], fill=HOT)

# ----- Kodak story drawings -----
FILMC, BLACK = (60, 40, 30), (20, 14, 12)

def film_strip(d, y, h, t, speed=120, frames=None):
    """A horizontal strip of film scrolling left, with sprocket holes and little picture frames."""
    d.rectangle([0, y - h / 2, W, y + h / 2], fill=FILMC)
    off = (t * speed) % 60
    for i in range(-1, W // 60 + 2):
        x = i * 60 - off
        d.rounded_rectangle([x + 14, y - h / 2 + 10, x + 40, y - h / 2 + 30], 5, fill=BG0); d.rounded_rectangle([x + 14, y + h / 2 - 30, x + 40, y + h / 2 - 10], 5, fill=BG0)
    off2 = (t * speed) % 240
    for i in range(-1, W // 240 + 2):
        x = i * 240 - off2 + 20; col = (frames or POP)[(i + int(t * speed // 240)) % len(frames or POP)]
        d.rectangle([x, y - h / 2 + 44, x + 200, y + h / 2 - 44], fill=mix(col, FILMC, 0.25))
        d.pieslice([x + 30, y + 10, x + 170, y + h / 2 - 20], 180, 360, fill=mix(col, BLACK, 0.4))
        d.ellipse([x + 140, y - h / 2 + 60, x + 176, y - h / 2 + 96], fill=mix(col, CREAM, 0.6))

def film_canister(d, x, y, s):
    d.rounded_rectangle([x - 70 * s, y - 110 * s, x + 70 * s, y + 110 * s], 18 * s, fill=GOLD)
    d.rectangle([x - 70 * s, y - 30 * s, x + 70 * s, y + 30 * s], fill=RED)
    d.rectangle([x - 40 * s, y - 136 * s, x + 40 * s, y - 110 * s], fill=BLACK); d.rectangle([x - 40 * s, y + 110 * s, x + 40 * s, y + 136 * s], fill=BLACK)
    d.polygon([(x + 70 * s, y - 60 * s), (x + 150 * s, y - 50 * s), (x + 150 * s, y + 40 * s), (x + 70 * s, y + 50 * s)], fill=FILMC)

def proto_camera(d, cx, cy, s, t, flash=False):
    """The 1975 prototype: a boxy 'toaster' with a lens, a cassette deck and loose wires."""
    body = (196, 190, 176)
    d.rounded_rectangle([cx - 230 * s, cy - 150 * s, cx + 230 * s, cy + 150 * s], 22 * s, fill=body)
    d.rectangle([cx - 230 * s, cy - 150 * s, cx + 230 * s, cy - 110 * s], fill=shade(body, 0.8))
    d.ellipse([cx - 220 * s, cy - 90 * s, cx - 40 * s, cy + 90 * s], fill=BLACK); d.ellipse([cx - 180 * s, cy - 50 * s, cx - 80 * s, cy + 50 * s], fill=(50, 60, 90))
    d.ellipse([cx - 160 * s, cy - 36 * s, cx - 126 * s, cy - 2 * s], fill=(160, 180, 230))
    d.rounded_rectangle([cx + 10 * s, cy - 70 * s, cx + 200 * s, cy + 40 * s], 10 * s, fill=BLACK)              # cassette window
    for k in (-1, 1):
        rx = cx + 105 * s + k * 50 * s; a = t * 4
        d.ellipse([rx - 26 * s, cy - 41 * s, rx + 26 * s, cy + 11 * s], fill=CREAM)
        d.line([(rx, cy - 15 * s), (rx + math.cos(a) * 22 * s, cy - 15 * s + math.sin(a) * 22 * s)], fill=BLACK, width=max(2, int(5 * s)))
    for i in range(4): d.ellipse([cx + 20 * s + i * 44 * s, cy + 70 * s, cx + 46 * s + i * 44 * s, cy + 96 * s], fill=(RED if i == 0 else shade(body, 0.6)))
    wires = [(cx + 230 * s, cy + 60 * s), (cx + 300 * s, cy + 90 * s), (cx + 290 * s, cy + 190 * s), (cx + 360 * s, cy + 220 * s)]
    d.line(wires, fill=RED, width=max(2, int(7 * s)), joint='curve')
    if flash:
        d.ellipse([cx - 300 * s, cy - 170 * s, cx + 40 * s, cy + 170 * s], fill=mix(CREAM, BG1, 0.3))

def boss(d, x, ground, s, col):
    person(d, x, ground, s, col)
    d.polygon([(x - 8 * s, ground - 30 * s), (x + 8 * s, ground - 30 * s), (x + 4 * s, ground + 6 * s), (x - 4 * s, ground + 6 * s)], fill=RED)   # a tie

def bubble(d, x, y, w, h, text, size, col=None):
    col = col or CREAM
    d.rounded_rectangle([x - w / 2, y - h / 2, x + w / 2, y + h / 2], 28, fill=col)
    d.polygon([(x - 40, y + h / 2 - 4), (x - 90, y + h / 2 + 60), (x + 10, y + h / 2 - 4)], fill=col)
    lines_ = text.split('|')
    for i, ln in enumerate(lines_):
        text_c(d, (x, y + (i - (len(lines_) - 1) / 2) * size * 1.1), ln, font('anton', size), INK)

def phone(d, x, y, s, col=None, screen=None, cam=True):
    col = col or BLACK
    d.rounded_rectangle([x - 70 * s, y - 140 * s, x + 70 * s, y + 140 * s], 22 * s, fill=col)
    d.rounded_rectangle([x - 60 * s, y - 120 * s, x + 60 * s, y + 116 * s], 12 * s, fill=screen or mix(POP[2 % len(POP)], CREAM, 0.3))
    if cam:
        d.rounded_rectangle([x - 34 * s, y - 40 * s, x + 34 * s, y + 20 * s], 10 * s, outline=CREAM, width=max(2, int(5 * s)))
        d.ellipse([x - 16 * s, y - 26 * s, x + 16 * s, y + 6 * s], outline=CREAM, width=max(2, int(5 * s)))

def bulb(d, cx, cy, s, t):
    glow = 0.5 + 0.5 * math.sin(t * 3)
    for k in range(3):
        r = (190 + k * 50) * s; d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=mix(BG1, GOLD, 0.12 + 0.06 * glow - 0.04 * k))
    d.ellipse([cx - 140 * s, cy - 150 * s, cx + 140 * s, cy + 130 * s], fill=GOLD)
    d.polygon([(cx - 70 * s, cy + 110 * s), (cx + 70 * s, cy + 110 * s), (cx + 56 * s, cy + 190 * s), (cx - 56 * s, cy + 190 * s)], fill=GOLD)
    for i in range(3): d.rounded_rectangle([cx - 62 * s, cy + 190 * s + i * 30 * s, cx + 62 * s, cy + 214 * s + i * 30 * s], 10 * s, fill=(170, 166, 160))
    d.line([(cx - 40 * s, cy + 100 * s), (cx - 20 * s, cy - 10 * s), (cx, cy + 40 * s), (cx + 20 * s, cy - 10 * s), (cx + 40 * s, cy + 100 * s)], fill=shade(GOLD, 0.6), width=max(2, int(8 * s)), joint='curve')

# ----- con man (Eiffel Tower) drawings -----
def eiffel(d, cx, ground, s, col=None, gap=None):
    """The Eiffel Tower lit at night, feet on the ground at cx. gap is the colour seen through the arch."""
    col = col or mix(GOLD, INK, 0.4); gap = gap or mix(BG1, GOLD, 0.12); h = 620 * s
    L = lambda u: 190 * s * (1 - u) ** 2.2 + 14 * s          # half-width at height fraction u
    pts_l = [(cx - L(u), ground - h * u) for u in [i / 20 for i in range(21)]]
    pts_r = [(cx + L(u), ground - h * u) for u in [i / 20 for i in range(21)]][::-1]
    d.polygon(pts_l + pts_r, fill=col)
    d.pieslice([cx - 110 * s, ground - 150 * s, cx + 110 * s, ground + 70 * s], 180, 360, fill=gap)     # the arch between the legs
    for u in (0.24, 0.5):
        y = ground - h * u; w_ = L(u) + 30 * s
        d.rectangle([cx - w_, y - 14 * s, cx + w_, y + 8 * s], fill=col)
    for i in range(14):                                                        # lattice lines
        u = 0.04 + i * 0.066; y = ground - h * u
        d.line([(cx - L(u), y), (cx + L(u + 0.066), y - h * 0.066)], fill=mix(col, BG0, 0.5), width=max(1, int(3 * s)))
        d.line([(cx + L(u), y), (cx - L(u + 0.066), y - h * 0.066)], fill=mix(col, BG0, 0.5), width=max(1, int(3 * s)))
    d.line([(cx, ground - h), (cx, ground - h - 60 * s)], fill=col, width=max(2, int(6 * s)))

def tag(d, x, y, text, t, s=1.0):
    sw = math.sin(t * 2.2) * 8
    d.line([(x, y - 70 * s), (x + sw, y)], fill=CREAM, width=4)
    d.rounded_rectangle([x - 120 * s + sw, y, x + 120 * s + sw, y + 90 * s], 14, fill=RED)
    d.ellipse([x - 10 + sw, y + 10, x + 10 + sw, y + 30], fill=BG0)
    text_c(d, (x + sw, y + 52 * s), text, font('anton', 60 * s), CREAM)

def conman(d, x, ground, s, t, col=None):
    col = col or INK
    d.pieslice([x - 150 * s, ground - 330 * s, x + 150 * s, ground + 30 * s], 180, 360, fill=col)                  # shoulders / coat
    d.polygon([(x - 30 * s, ground - 330 * s + 160 * s), (x, ground - 100 * s), (x + 30 * s, ground - 170 * s)], fill=CREAM)   # shirt
    d.polygon([(x - 8 * s, ground - 160 * s), (x + 8 * s, ground - 160 * s), (x + 4 * s, ground - 100 * s), (x - 4 * s, ground - 100 * s)], fill=RED)   # tie
    hy = ground - 300 * s
    d.ellipse([x - 62 * s, hy - 80 * s, x + 62 * s, hy + 60 * s], fill=col)
    d.ellipse([x - 120 * s, hy - 74 * s, x + 120 * s, hy - 40 * s], fill=col)                                    # fedora brim
    d.rounded_rectangle([x - 70 * s, hy - 150 * s, x + 70 * s, hy - 54 * s], 26 * s, fill=col)
    d.rectangle([x - 70 * s, hy - 82 * s, x + 70 * s, hy - 62 * s], fill=GOLD)                                     # hat band
    cx_, cy_ = x + 70 * s, hy + 30 * s                                                                             # cigarette smoke
    d.line([(x + 30 * s, hy + 26 * s), (cx_, cy_)], fill=CREAM, width=max(2, int(7 * s)))
    for i in range(6):
        a = (t * 0.6 + i / 6) % 1; px = cx_ + math.sin(a * 6 + i) * 24 * s; py = cy_ - a * 220 * s; r = (8 + a * 26) * s
        d.ellipse([px - r, py - r, px + r, py + r], fill=mix(CREAM, BG1, 0.4 + 0.5 * a))

def newspaper(d, cx, cy, s, head, sub_=''):
    d.rectangle([cx - 270 * s, cy - 330 * s, cx + 270 * s, cy + 330 * s], fill=(236, 230, 214))
    text_c(d, (cx, cy - 280 * s), 'LE JOURNAL', font('anton', 58 * s), INK)
    d.line([(cx - 240 * s, cy - 240 * s), (cx + 240 * s, cy - 240 * s)], fill=INK, width=max(2, int(4 * s)))
    for i, ln in enumerate(head.split('|')): text_c(d, (cx, cy - 175 * s + i * 76 * s), ln, font('anton', 70 * s), INK)
    eiffel(d, cx - 120 * s, cy + 300 * s, 0.4 * s, col=shade(INK, 2.6), gap=(236, 230, 214))
    for i in range(9):
        y = cy + 30 * s + i * 30 * s; d.line([(cx - 10 * s, y), (cx + 240 * s, y)], fill=shade(INK, 3.5), width=max(2, int(6 * s)))

def letter_envelope(d, cx, cy, s, open_k=0.0):
    w, h = 300 * s, 200 * s; paper_c = (236, 230, 214)
    d.rectangle([cx - w, cy - h, cx + w, cy + h], fill=paper_c)
    d.polygon([(cx - w, cy + h), (cx, cy + 10 * s), (cx + w, cy + h)], fill=shade(paper_c, 0.9))
    fy = cy - h - (240 * s * open_k) + 0 * s
    d.polygon([(cx - w, cy - h), (cx, cy - h + 190 * s * (1 - 2 * open_k)), (cx + w, cy - h)], fill=shade(paper_c, 0.82))
    d.ellipse([cx - 44 * s, cy - h + 150 * s * (1 - 2 * open_k) - 4 * s, cx + 44 * s, cy - h + 150 * s * (1 - 2 * open_k) + 84 * s], fill=RED)

def handshake(d, cx, cy, s, t):
    sh = math.sin(t * 6) * 10 * s
    skin, skin2 = (214, 176, 140), (180, 140, 108)
    d.rounded_rectangle([cx - 420 * s, cy - 60 * s + sh, cx - 80 * s, cy + 60 * s + sh], 40 * s, fill=INK)          # left sleeve
    d.rounded_rectangle([cx + 80 * s, cy - 60 * s + sh, cx + 420 * s, cy + 60 * s + sh], 40 * s, fill=mix(INK, CREAM, 0.25))
    d.ellipse([cx - 140 * s, cy - 80 * s + sh, cx + 60 * s, cy + 70 * s + sh], fill=skin)
    d.ellipse([cx - 60 * s, cy - 70 * s + sh, cx + 140 * s, cy + 80 * s + sh], fill=skin2)
    for i in range(4): d.line([(cx - 40 * s + i * 30 * s, cy - 50 * s + sh), (cx - 30 * s + i * 30 * s, cy + 40 * s + sh)], fill=shade(skin2, 0.8), width=max(2, int(5 * s)))

def banknote(d, x, y, s, a):
    c_, s_ = math.cos(a), math.sin(a)
    pts = [(x + dx * c_ - dy * s_, y + dx * s_ + dy * c_) for dx, dy in ((-90 * s, -44 * s), (90 * s, -44 * s), (90 * s, 44 * s), (-90 * s, 44 * s))]
    d.polygon(pts, fill=(150, 196, 140)); d.ellipse([x - 22 * s, y - 22 * s, x + 22 * s, y + 22 * s], fill=(110, 160, 104))

def old_car(d, x, ground, s, t):
    body = mix(INK, CREAM, 0.15)
    for wx in (-110, 110):
        r = 50 * s; d.ellipse([x + wx * s - r, ground - 2 * r, x + wx * s + r, ground], fill=BG0); d.ellipse([x + wx * s - r * 0.5, ground - r * 1.5, x + wx * s + r * 0.5, ground - r * 0.5], fill=STEEL)
    d.rounded_rectangle([x - 190 * s, ground - 150 * s, x + 200 * s, ground - 60 * s], 24 * s, fill=body)
    d.rounded_rectangle([x - 130 * s, ground - 250 * s, x + 60 * s, ground - 140 * s], 20 * s, fill=body)
    d.rectangle([x - 110 * s, ground - 230 * s, x - 40 * s, ground - 160 * s], fill=mix(BG1, CREAM, 0.3)); d.rectangle([x - 20 * s, ground - 230 * s, x + 40 * s, ground - 160 * s], fill=mix(BG1, CREAM, 0.3))
    d.ellipse([x + 180 * s, ground - 140 * s, x + 214 * s, ground - 106 * s], fill=GOLD)
    for i in range(3):
        px = x - 230 * s - ((t * 200 + i * 60) % 180) * s; r = (14 + i * 6) * s
        d.ellipse([px - r, ground - 70 * s - r, px + r, ground - 70 * s + r], fill=mix(CREAM, BG1, 0.6))

def red_flag(d, x, ground, s, t, label):
    d.line([(x, ground), (x, ground - 320 * s)], fill=CREAM, width=max(3, int(10 * s)))
    wv = math.sin(t * 5 + x) * 14 * s
    d.polygon([(x, ground - 320 * s), (x + 180 * s, ground - 286 * s + wv), (x + 170 * s, ground - 220 * s + wv), (x, ground - 196 * s)], fill=RED)
    text_c(d, (x + 20 * s, ground + 50 * s), label, font('anton', 52 * s), CREAM, stroke=4)

# ----- photos and WWI drawings -----
_photos = {}
def photo(img, path, t, dur, box, zoom=(1.0, 1.14), pan=(0.0, 0.0), credit=''):
    """Paste a real photo into box (layout units) with a slow Ken Burns zoom and a rounded frame."""
    if path not in _photos:
        _photos[path] = Image.open(os.path.join(HERE, path)).convert('RGB')
    src = _photos[path]
    x0, y0, x1, y1 = box; bw, bh = int((x1 - x0) * S), int((y1 - y0) * S)
    k = ease(t / max(dur, 1.0)); z = zoom[0] + (zoom[1] - zoom[0]) * k
    ar = bw / bh; sw, sh = src.size
    cw, ch = (sh * ar, sh) if sw / sh > ar else (sw, sw / ar)
    cw, ch = cw / z, ch / z
    cx_ = sw / 2 + pan[0] * (sw - cw) / 2 * k; cy_ = sh / 2 + pan[1] * (sh - ch) / 2 * k
    crop = src.crop((int(cx_ - cw / 2), int(cy_ - ch / 2), int(cx_ + cw / 2), int(cy_ + ch / 2))).resize((bw, bh), Image.BICUBIC)
    mask = Image.new('L', (bw, bh), 0); ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], int(22 * S), fill=255)
    px, py = int((x0 + LAYOUT['vox']) * S), int((y0 + LAYOUT['voy']) * S)
    dr = ImageDraw.Draw(img); f = int(10 * S)
    dr.rounded_rectangle([px - f, py - f, px + bw + f, py + bh + f], int(30 * S), fill=CREAM)
    img.paste(crop, (px, py), mask)
    if credit:
        fnt = font('inter', 26); tw = dr.textlength(credit, font=fnt)
        dr.rounded_rectangle([px + bw - tw - 34 * S, py + bh - 52 * S, px + bw - 10 * S, py + bh - 12 * S], int(16 * S), fill=INK)
        dr.text((px + bw - 22 * S, py + bh - 32 * S), credit, font=fnt, fill=CREAM, anchor='rm')

def poppy(d, x, y, s, t, i=0):
    sw = math.sin(t * 1.6 + i) * 10 * s
    d.line([(x, y + 160 * s), (x + sw, y)], fill=(70, 120, 70), width=max(2, int(6 * s)))
    for k in range(4):
        a = k * math.pi / 2 + 0.4
        d.ellipse([x + sw + math.cos(a) * 26 * s - 30 * s, y + math.sin(a) * 26 * s - 30 * s, x + sw + math.cos(a) * 26 * s + 30 * s, y + math.sin(a) * 26 * s + 30 * s], fill=RED)
    d.ellipse([x + sw - 14 * s, y - 14 * s, x + sw + 14 * s, y + 14 * s], fill=INK)

def barbed_wire(d, y, t, col=None):
    col = col or shade(STEEL, 0.9)
    for k in range(2):
        pts = [(x, y + k * 40 + math.sin(x * 0.03 + k) * 16) for x in range(0, W + 1, 20)]
        d.line(pts, fill=col, width=4)
        for x in range(30, W, 80):
            yy = y + k * 40 + math.sin(x * 0.03 + k) * 16
            d.line([(x - 12, yy - 12), (x + 12, yy + 12)], fill=col, width=4); d.line([(x - 12, yy + 12), (x + 12, yy - 12)], fill=col, width=4)
    for x in (140, 520, 900): d.line([(x, y - 60), (x + 10, y + 120)], fill=(100, 80, 60), width=10)

def card(d, x, y, w, h, title, col, tcol=None, size=50):
    d.rounded_rectangle([x - w / 2, y - h / 2, x + w / 2, y + h / 2], 16, fill=col)
    text_c(d, (x, y), title, font('anton', size), tcol or INK)

def domino(d, x, ground, s, ang, label, col):
    """A domino standing on the ground at x, tipped by ang radians (pivot at its right foot)."""
    w, h = 124 * s, 300 * s; px, py = x + w / 2, ground
    c_, s_ = math.cos(ang), math.sin(ang)
    R = lambda dx, dy: (px + dx * c_ - dy * s_, py + dx * s_ + dy * c_)
    d.polygon([R(-w, 0), R(0, 0), R(0, -h), R(-w, -h)], fill=col)
    lx, ly = R(-w / 2, -h / 2)
    text_c(d, (lx, ly), label, font('anton', 27 * s), INK)

# ----- Operation Mincemeat drawings -----
PAPER = (236, 230, 214)

def briefcase(d, cx, cy, s, t, chain=True):
    lea, dk = (110, 72, 44), (78, 50, 30)
    d.rounded_rectangle([cx - 60 * s, cy - 190 * s, cx + 60 * s, cy - 130 * s], 22 * s, outline=dk, width=max(3, int(16 * s)))
    d.rounded_rectangle([cx - 280 * s, cy - 150 * s, cx + 280 * s, cy + 170 * s], 30 * s, fill=lea)
    d.rectangle([cx - 280 * s, cy - 40 * s, cx + 280 * s, cy - 20 * s], fill=dk)
    for bx in (-150, 150): d.rounded_rectangle([cx + bx * s - 30 * s, cy - 56 * s, cx + bx * s + 30 * s, cy - 4 * s], 8 * s, fill=GOLD)
    if chain:
        for i in range(9):
            a = i * 0.32 + 0.4; x = cx + 280 * s + i * 34 * s; y = cy + 40 * s + math.sin(a + t) * 10 * s + i * 12 * s
            d.ellipse([x - 16 * s, y - 10 * s, x + 16 * s, y + 10 * s], outline=STEEL, width=max(2, int(6 * s)))

def med_map(d, x0, y0, s, highlight=None, arrows=(), t=0.0):
    """A simplified Mediterranean: Italy, Sicily, Sardinia and Greece."""
    land = mix(BG1, CREAM, 0.35); hi = GOLD
    P = lambda pts: [(x0 + px * s, y0 + py * s) for px, py in pts]
    italy = [(150, 20), (330, 10), (360, 60), (330, 110), (380, 170), (450, 230), (520, 280), (560, 330), (530, 350), (500, 330), (480, 370), (510, 420), (470, 470), (440, 440), (450, 390), (400, 330), (340, 270), (280, 210), (230, 150), (190, 80)]
    sicily = [(340, 505), (460, 495), (420, 560)]
    sardinia = [(140, 250), (190, 240), (200, 350), (150, 370), (130, 310)]
    greece = [(700, 260), (790, 270), (810, 370), (760, 470), (700, 450), (720, 370), (670, 320)]
    d.polygon(P(italy), fill=land)
    for nm, poly, lx, ly in (('SICILY', sicily, 230, 540), ('SARDINIA', sardinia, 165, 420), ('GREECE', greece, 750, 525)):
        d.polygon(P(poly), fill=hi if nm == highlight else land)
        text_c(d, (x0 + lx * s, y0 + ly * s), nm, font('anton', 44 * s), hi if nm == highlight else CREAM, stroke=4)
    for k, (ax, ay, bx, by) in enumerate(arrows):
        p = ease((t - 0.5 - k * 0.5) / 0.8)
        if p <= 0: continue
        ex, ey = ax + (bx - ax) * p, ay + (by - ay) * p
        d.line([(x0 + ax * s, y0 + ay * s), (x0 + ex * s, y0 + ey * s)], fill=RED, width=max(3, int(12 * s)))
        a = math.atan2(by - ay, bx - ax)
        tip = (x0 + ex * s, y0 + ey * s)
        d.polygon([tip, (tip[0] - math.cos(a - 0.5) * 40 * s, tip[1] - math.sin(a - 0.5) * 40 * s), (tip[0] - math.cos(a + 0.5) * 40 * s, tip[1] - math.sin(a + 0.5) * 40 * s)], fill=RED)

def officer(d, x, ground, s, col=None):
    col = col or INK
    d.pieslice([x - 160 * s, ground - 340 * s, x + 160 * s, ground + 40 * s], 180, 360, fill=col)
    hy = ground - 300 * s
    d.ellipse([x - 62 * s, hy - 70 * s, x + 62 * s, hy + 70 * s], fill=col)
    d.rounded_rectangle([x - 80 * s, hy - 110 * s, x + 80 * s, hy - 50 * s], 20 * s, fill=col)
    d.rectangle([x - 90 * s, hy - 58 * s, x + 90 * s, hy - 46 * s], fill=col)
    d.ellipse([x - 16 * s, hy - 100 * s, x + 16 * s, hy - 68 * s], fill=GOLD)                       # cap badge
    for i in range(3): d.ellipse([x - 8 * s, ground - 180 * s + i * 50 * s, x + 8 * s, ground - 164 * s + i * 50 * s], fill=GOLD)

def id_card(d, cx, cy, s, name, sub_, t):
    d.rounded_rectangle([cx - 360 * s, cy - 230 * s, cx + 360 * s, cy + 230 * s], 24 * s, fill=PAPER)
    d.rounded_rectangle([cx - 360 * s, cy - 230 * s, cx + 360 * s, cy - 150 * s], 24 * s, fill=RED); d.rectangle([cx - 360 * s, cy - 180 * s, cx + 360 * s, cy - 150 * s], fill=RED)
    text_c(d, (cx, cy - 190 * s), 'NAVAL IDENTITY CARD', font('anton', 46 * s), CREAM)
    d.rectangle([cx - 320 * s, cy - 110 * s, cx - 100 * s, cy + 180 * s], fill=mix(PAPER, INK, 0.15))
    d.pieslice([cx - 300 * s, cy + 40 * s, cx - 120 * s, cy + 260 * s], 180, 360, fill=shade(INK, 2.2))
    d.ellipse([cx - 255 * s, cy - 80 * s, cx - 165 * s, cy + 30 * s], fill=shade(INK, 2.2))
    for i, ln in enumerate(name.split('|')): text_c(d, (cx + 120 * s, cy - 70 * s + i * 70 * s), ln, font('anton', 56 * s), INK)
    text_c(d, (cx + 120 * s, cy + 90 * s), sub_, font('inter', 34 * s), shade(INK, 3.0))
    d.line([(cx - 40 * s, cy + 150 * s), (cx + 300 * s, cy + 150 * s)], fill=shade(INK, 3.5), width=max(2, int(4 * s)))

def ticket(d, x, y, s, a, label, col):
    c_, s_ = math.cos(a), math.sin(a)
    R = lambda dx, dy: (x + dx * c_ - dy * s_, y + dx * s_ + dy * c_)
    d.polygon([R(-150 * s, -60 * s), R(150 * s, -60 * s), R(150 * s, 60 * s), R(-150 * s, 60 * s)], fill=col)
    lx, ly = R(0, 0); text_c(d, (lx, ly), label, font('anton', 40 * s), INK)

def submarine(d, x, wl, s):
    col = INK
    d.ellipse([x - 340 * s, wl - 50 * s, x + 340 * s, wl + 60 * s], fill=col)
    d.rounded_rectangle([x - 70 * s, wl - 150 * s, x + 60 * s, wl - 20 * s], 16 * s, fill=col)
    d.line([(x - 20 * s, wl - 150 * s), (x - 20 * s, wl - 240 * s)], fill=col, width=max(2, int(8 * s)))
    d.line([(x - 20 * s, wl - 240 * s), (x + 20 * s, wl - 240 * s)], fill=col, width=max(2, int(8 * s)))

def landing_craft(d, x, wl, s, t):
    b = math.sin(t * 2 + x) * 6 * s
    d.polygon([(x - 120 * s, wl - 40 * s + b), (x + 140 * s, wl - 40 * s + b), (x + 120 * s, wl + 20 * s + b), (x - 110 * s, wl + 20 * s + b)], fill=STEEL)
    d.rectangle([x + 120 * s, wl - 90 * s + b, x + 140 * s, wl - 40 * s + b], fill=shade(STEEL, 0.8))
    for i in range(5): d.ellipse([x - 90 * s + i * 42 * s, wl - 72 * s + b, x - 66 * s + i * 42 * s, wl - 46 * s + b], fill=INK)

def gravestone(d, cx, ground, s, lines_):
    stone = (206, 204, 196)
    d.rectangle([cx - 240 * s, ground - 420 * s, cx + 240 * s, ground], fill=stone)
    d.pieslice([cx - 240 * s, ground - 560 * s, cx + 240 * s, ground - 280 * s], 180, 360, fill=stone)
    d.line([(cx, ground - 520 * s), (cx, ground - 400 * s)], fill=shade(stone, 0.6), width=max(2, int(10 * s))); d.line([(cx - 44 * s, ground - 480 * s), (cx + 44 * s, ground - 480 * s)], fill=shade(stone, 0.6), width=max(2, int(10 * s)))
    for i, ln in enumerate(lines_):
        text_c(d, (cx, ground - 340 * s + i * 62 * s), ln, font('anton', (42 if i in (0, 2) else 30) * s), shade(stone, 0.35))

# ----- Cadaver Synod drawings -----
BONE, ROBE_W, ROBE_R = (226, 218, 196), (240, 236, 226), (176, 34, 40)

def candle_stand(d, x, ground, s, t, i=0):
    d.rectangle([x - 10 * s, ground - 300 * s, x + 10 * s, ground], fill=shade(GOLD, 0.6))
    d.ellipse([x - 50 * s, ground - 16 * s, x + 50 * s, ground + 8 * s], fill=shade(GOLD, 0.6))
    d.rectangle([x - 18 * s, ground - 380 * s, x + 18 * s, ground - 300 * s], fill=CREAM)
    fk = 1 + 0.22 * math.sin(t * 13 + i * 2) * math.sin(t * 5 + i)
    for k, (r, col) in enumerate(((70, mix(BG1, GOLD, 0.35)), (40, (255, 200, 90)), (16, (255, 244, 200)))):
        d.ellipse([x - r * 0.6 * s, ground - 400 * s - r * fk * s, x + r * 0.6 * s, ground - 380 * s + r * 0.3 * s], fill=col)

def throne(d, cx, ground, s):
    gold, dk = GOLD, shade(GOLD, 0.62)
    d.rounded_rectangle([cx - 190 * s, ground - 640 * s, cx + 190 * s, ground - 200 * s], 30 * s, fill=dk)
    d.pieslice([cx - 190 * s, ground - 760 * s, cx + 190 * s, ground - 520 * s], 180, 360, fill=dk)
    d.rounded_rectangle([cx - 150 * s, ground - 600 * s, cx + 150 * s, ground - 220 * s], 24 * s, fill=(130, 26, 34))
    d.rectangle([cx - 240 * s, ground - 240 * s, cx + 240 * s, ground - 170 * s], fill=gold)
    for sx in (-1, 1):
        d.rectangle([cx + sx * 240 * s - 30 * s, ground - 360 * s, cx + sx * 240 * s + 30 * s, ground], fill=gold)
        d.ellipse([cx + sx * 240 * s - 40 * s, ground - 400 * s, cx + sx * 240 * s + 40 * s, ground - 330 * s], fill=gold)
    d.rectangle([cx - 210 * s, ground - 170 * s, cx + 210 * s, ground], fill=dk)

def skull(d, x, y, s, jaw=0.0):
    d.ellipse([x - 62 * s, y - 70 * s, x + 62 * s, y + 50 * s], fill=BONE)
    d.rounded_rectangle([x - 40 * s, y + 20 * s, x + 40 * s, y + 70 * s + jaw * 14 * s], 14 * s, fill=BONE)
    for ex in (-26, 26): d.ellipse([x + ex * s - 20 * s, y - 22 * s, x + ex * s + 20 * s, y + 16 * s], fill=INK)
    d.polygon([(x, y + 14 * s), (x - 10 * s, y + 34 * s), (x + 10 * s, y + 34 * s)], fill=INK)
    for i in range(5): d.line([(x - 28 * s + i * 14 * s, y + 46 * s + jaw * 8 * s), (x - 28 * s + i * 14 * s, y + 64 * s + jaw * 14 * s)], fill=shade(BONE, 0.6), width=max(2, int(4 * s)))

def corpse_pope(d, cx, ground, s, t, robed=True, mitre=True):
    hy = ground - 470 * s + math.sin(t * 1.2) * 3 * s                      # slumped on the throne
    if robed:
        d.pieslice([cx - 200 * s, hy + 40 * s, cx + 200 * s, hy + 520 * s], 180, 360, fill=ROBE_R)
        d.polygon([(cx - 170 * s, hy + 280 * s), (cx + 170 * s, hy + 280 * s), (cx + 200 * s, ground - 170 * s), (cx - 200 * s, ground - 170 * s)], fill=ROBE_W)
        d.rectangle([cx - 24 * s, hy + 120 * s, cx + 24 * s, ground - 170 * s], fill=GOLD)
    else:
        d.rounded_rectangle([cx - 110 * s, hy + 80 * s, cx + 110 * s, ground - 170 * s], 40 * s, fill=(110, 96, 80))
    for sx in (-1, 1):                                                       # bony hands on the armrests
        hx = cx + sx * 210 * s; d.line([(hx, ground - 250 * s), (hx + sx * 10 * s, ground - 210 * s)], fill=BONE, width=max(2, int(10 * s)))
        for k in range(3): d.line([(hx + sx * 10 * s, ground - 210 * s), (hx + sx * (4 + k * 8) * s, ground - 186 * s)], fill=BONE, width=max(2, int(5 * s)))
    skull(d, cx + 8 * s, hy, s, jaw=0.5 + 0.5 * math.sin(t * 0.8))
    if mitre:
        d.polygon([(cx - 60 * s, hy - 50 * s), (cx - 50 * s, hy - 180 * s), (cx + 8 * s, hy - 240 * s), (cx + 66 * s, hy - 180 * s), (cx + 76 * s, hy - 50 * s)], fill=ROBE_W)
        d.rectangle([cx - 4 * s, hy - 230 * s, cx + 20 * s, hy - 50 * s], fill=GOLD); d.rectangle([cx - 60 * s, hy - 90 * s, cx + 76 * s, hy - 66 * s], fill=GOLD)

def deacon(d, x, ground, s, t):
    col = mix(INK, BG1, 0.3)
    d.polygon([(x - 90 * s, ground), (x - 50 * s, ground - 300 * s), (x + 50 * s, ground - 300 * s), (x + 90 * s, ground)], fill=col)
    d.ellipse([x - 44 * s, ground - 390 * s, x + 44 * s, ground - 300 * s], fill=(200, 160, 120))
    d.pieslice([x - 50 * s, ground - 400 * s, x + 50 * s, ground - 330 * s], 180, 360, fill=col)
    if (t % 1.6) < 1.0:
        bx, by = x - 150 * s, ground - 470 * s
        d.rounded_rectangle([bx - 90 * s, by - 50 * s, bx + 90 * s, by + 50 * s], 30 * s, fill=CREAM); d.polygon([(bx + 40 * s, by + 46 * s), (bx + 90 * s, by + 90 * s), (bx + 70 * s, by + 40 * s)], fill=CREAM)
        for k in range(3): d.ellipse([bx - 50 * s + k * 40 * s, by - 10 * s, bx - 30 * s + k * 40 * s, by + 10 * s], fill=INK)

def gavel(d, cx, cy, s, ang):
    c_, s_ = math.cos(ang), math.sin(ang)
    R = lambda dx, dy: (cx + dx * c_ - dy * s_, cy + dx * s_ + dy * c_)
    d.polygon([R(-14 * s, 0), R(14 * s, 0), R(14 * s, 300 * s), R(-14 * s, 300 * s)], fill=(120, 76, 40))
    d.polygon([R(-110 * s, -60 * s), R(110 * s, -60 * s), R(110 * s, 40 * s), R(-110 * s, 40 * s)], fill=(150, 96, 52))
    d.polygon([R(-110 * s, -30 * s), R(110 * s, -30 * s), R(110 * s, 10 * s), R(-110 * s, 10 * s)], fill=GOLD)

# ----- explainer animations: map of Japan, blast, certificate, lifeline -----
JP = {  # simplified coastlines as (longitude, latitude)
    'honshu': [(130.9, 34.0), (132.0, 34.3), (133.5, 34.4), (135.0, 34.6), (135.3, 33.6), (136.8, 34.3), (137.0, 34.7), (138.8, 34.7), (139.8, 35.0),
               (140.9, 35.7), (140.8, 37.0), (141.0, 38.3), (141.6, 39.5), (141.5, 40.5), (140.9, 41.5), (140.0, 40.6), (139.9, 39.9), (139.7, 38.8),
               (138.5, 37.8), (137.3, 37.0), (136.8, 37.3), (136.0, 36.0), (135.4, 35.6), (133.0, 35.5), (131.5, 34.7), (130.9, 34.3)],
    'kyushu': [(129.6, 33.3), (130.3, 33.9), (131.0, 33.9), (131.9, 33.2), (131.4, 31.4), (130.7, 31.0), (130.2, 31.4), (130.0, 32.2), (129.8, 32.8)],
    'shikoku': [(132.5, 33.0), (133.3, 33.4), (134.3, 34.2), (134.7, 33.8), (134.2, 33.3), (133.0, 32.8)],
}
CITIES = {'HIROSHIMA': (132.46, 34.39), 'NAGASAKI': (129.87, 32.75)}

def jp_xy(lon, lat):
    return 70 + (lon - 127.6) / (138.6 - 127.6) * 940, VY0 + 60 + (37.0 - lat) / (37.0 - 30.8) * 600

def route_pts(a, b, n=40, bend=-70):
    (x0, y0), (x1, y1) = jp_xy(*CITIES[a]), jp_xy(*CITIES[b])
    return [(x0 + (x1 - x0) * u - math.sin(u * math.pi) * bend * (y1 - y0) / max(abs(x1 - x0), 1) * 0.0,
             y0 + (y1 - y0) * u + math.sin(u * math.pi) * bend) for u in [i / n for i in range(n + 1)]]

def jp_map(d, t, sc):
    sea = mix(BG0, LIQ, 0.25)
    d.rectangle([0, VY0 - 40, W, VY1 + 30], fill=sea)
    for name, pts in JP.items():
        d.polygon([jp_xy(*q) for q in pts], fill=mix(BG1, CREAM, 0.28), outline=mix(GOLD, BG1, 0.4))
    mode = sc.get('mode', 'home')
    if mode in ('trip', 'return'):
        a, b = ('NAGASAKI', 'HIROSHIMA') if mode == 'trip' else ('HIROSHIMA', 'NAGASAKI')
        pts = route_pts(a, b); k = ease((t - 0.3) / 1.6); m = int(k * (len(pts) - 1))
        for j in range(0, m, 2): d.line([pts[j], pts[j + 1]], fill=GOLD, width=9)
        if m > 0:
            x, y = pts[m]
            if mode == 'trip': briefcase(d, x, y - 10, 0.16, t, chain=False)
            else:                                                                  # a little train
                d.rounded_rectangle([x - 46, y - 34, x + 46, y + 12], 10, fill=RED); d.rectangle([x - 34, y - 26, x - 8, y - 8], fill=CREAM); d.rectangle([x + 6, y - 26, x + 32, y - 8], fill=CREAM)
                for wx in (-26, 26): d.ellipse([wx + x - 11, y + 4, wx + x + 11, y + 26], fill=INK)
    for name, (lon, lat) in CITIES.items():
        x, y = jp_xy(lon, lat); hot = name in sc.get('hot', [])
        r = 16 + (8 * (0.5 + 0.5 * math.sin(t * 6)) if hot else 0)
        if hot: d.ellipse([x - r * 2.2, y - r * 2.2, x + r * 2.2, y + r * 2.2], fill=mix(sea, RED, 0.35))
        d.ellipse([x - r, y - r, x + r, y + r], fill=RED if hot else GOLD)
        d.text((x, y - 62), name, font=font('anton', 50), fill=CREAM, anchor='mm', stroke_width=5, stroke_fill=INK)
    if sc.get('tag'):
        p = back((t - 0.5) / 0.4)
        if p > 0.02:
            (lon, lat) = CITIES[sc.get('tag_city', 'NAGASAKI')]; x, y = jp_xy(lon, lat)
            d.rounded_rectangle([x - 110 * p, y + 50, x + 110 * p, y + 120], 24, fill=RED)
            if p > 0.8: text_c(d, (x, y + 85), sc['tag'], font('anton', 44), CREAM)
    if sc.get('date'):
        d.rounded_rectangle([W - 470, VY0 + 40, W - 80, VY0 + 130], 24, fill=INK); text_c(d, (W - 275, VY0 + 85), sc['date'], font('anton', 52), GOLD)

def blast(d, t, sc, img):
    """A city skyline, then a flash, a shockwave and a mushroom cloud climbing over it."""
    ground = VY1 - 60; cx = W / 2; t0 = 0.5
    k = max(0.0, t - t0)
    sky = mix(BG0, (255, 190, 120), max(0.0, 0.85 - k * 0.6)) if t >= t0 else BG0
    d.rectangle([40, VY0 + 20, W - 40, ground + 30], fill=sky)
    if t >= t0:
        for i in range(3):                                                       # expanding shockwave rings
            r = (k * 700 - i * 160)
            if 0 < r < 1200: d.ellipse([cx - r * 1.4, ground - 160 - r * 0.45, cx + r * 1.4, ground - 160 + r * 0.45], outline=mix(CREAM, sky, min(1, r / 1200)), width=10)
        h = min(1.0, k / 2.0); top = ground - 120 - 380 * h
        for j in range(14):                                                      # the stem
            u = j / 13; y = ground - 60 - (ground - 60 - top) * u; r = 48 + 34 * u
            d.ellipse([cx - r, y - r, cx + r, y + r], fill=mix((255, 150, 60), (120, 110, 104), min(1, k * 0.6 + u * 0.3)))
        rng = random.Random(3)
        for j in range(22):                                                      # the cap
            a = rng.uniform(0, 2 * math.pi); rr = rng.uniform(0, 1) * 230 * h + 30
            x = cx + math.cos(a) * rr * 1.35; y = top + math.sin(a) * rr * 0.5; r = (90 + rng.uniform(0, 60)) * (0.4 + 0.6 * h)
            d.ellipse([x - r, y - r, x + r, y + r], fill=mix((255, 214, 150), (196, 186, 176), min(1, k * 0.35 + rng.random() * 0.25)))
    buildings(d, 60, ground, n=8, seed=5, scale=1.0, tilt=min(1.0, k * 1.5) * 0.25 if t >= t0 else 0)
    d.rectangle([40, ground, W - 40, ground + 30], fill=INK)
    if t0 <= t < t0 + 0.18: d.rectangle([40, VY0 + 20, W - 40, ground + 30], fill=(255, 250, 235))      # the flash
    if sc.get('date'):
        d.rounded_rectangle([80, VY0 + 40, 560, VY0 + 130], 24, fill=INK); text_c(d, (320, VY0 + 85), sc['date'], font('anton', 52), GOLD)
    if sc.get('city'):
        d.rounded_rectangle([W - 460, VY0 + 40, W - 80, VY0 + 130], 24, fill=RED); text_c(d, (W - 270, VY0 + 85), sc['city'], font('anton', 52), CREAM)

def certificate(d, t, sc, img):
    p = back(t / 0.5)
    if p <= 0.02: return
    w, h = 400 * p, 300 * p; cx, cy = W / 2, VY0 + 340
    d.rectangle([cx - w, cy - h, cx + w, cy + h], fill=(240, 232, 212)); d.rectangle([cx - w + 20, cy - h + 20, cx + w - 20, cy + h - 20], outline=GOLD, width=6)
    if p > 0.85:
        for i, ln in enumerate(sc.get('lines', ['OFFICIAL', 'RECOGNITION'])): text_c(d, (cx, cy - 170 + i * 80), ln, font('anton', 58 if i == 0 else 46), INK)
        for i in range(4): d.line([(cx - 260, cy + 20 + i * 38), (cx + 260 - (i % 2) * 90, cy + 20 + i * 38)], fill=shade(INK, 4.0), width=7)
    q = back((t - 0.9) / 0.35)
    if q > 0.02:
        r = 90 * q; sx, sy = cx + 230, cy + 170
        d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=RED); d.ellipse([sx - r * 0.7, sy - r * 0.7, sx + r * 0.7, sy + r * 0.7], outline=(250, 200, 190), width=5)
        if q > 0.8: text_c(d, (sx, sy), sc.get('seal', '2009'), font('anton', 44), CREAM)

def lifeline(d, t, sc, img):
    y = VY0 + 360; x0, x1 = 200, W - 200; y0_, y1_ = sc.get('born', 1916), sc.get('died', 2010)
    X = lambda yr: x0 + (x1 - x0) * (yr - y0_) / (y1_ - y0_)
    k = ease(t / 2.2); d.line([(x0, y), (x0 + (x1 - x0) * k, y)], fill=CREAM, width=12)
    for yr, lab, col in ((y0_, 'BORN ' + str(y0_), CREAM), (1945, '1945', RED), (y1_, str(y1_), CREAM)):
        if X(yr) <= x0 + (x1 - x0) * k + 1:
            d.ellipse([X(yr) - 22, y - 22, X(yr) + 22, y + 22], fill=col); text_c(d, (X(yr), y + 70), lab, font('anton', 46), col, stroke=4)
    if X(1945) <= x0 + (x1 - x0) * k + 1:
        for dx in (-30, 30): d.ellipse([X(1945) + dx - 14, y - 110, X(1945) + dx + 14, y - 82], fill=(255, 170, 80))
    age = int(round(sc.get('age', y1_ - y0_) * k)); text_c(d, (W / 2, y - 200), f'AGE {age}', font('anton', 140), GOLD, stroke=7)

# ----- the Pig War (1859): cartoon pig, flags, island map -----
PINK, PINK_D = (240, 164, 156), (206, 120, 116)
def pig(d, x, ground, s, t=0.0, f=1, walk=0.0, dead=0.0, eat=0.0, halo=0.0):
    """A cartoon pig, feet at (x, ground). f = 1 faces right. dead in 0..1 rolls it on its back."""
    X = lambda v: x + f * v * s; Y = lambda v: ground - v * s
    if dead > 0.5:
        d.ellipse([X(-120), Y(150), X(120), Y(20)], fill=PINK)
        for lx in (-70, -25, 25, 70): d.line([(X(lx), Y(130)), (X(lx + 8), Y(200))], fill=PINK_D, width=int(18 * s))
        hx, hy = X(130), Y(80); d.ellipse([hx - 62 * s, hy - 56 * s, hx + 62 * s, hy + 56 * s], fill=PINK)
        for ex in (-14, 22):
            e = X(130 + ex) if f > 0 else X(130 + ex)
            d.line([(e - 11 * s, hy - 22 * s), (e + 11 * s, hy - 2 * s)], fill=INK, width=int(6 * s)); d.line([(e - 11 * s, hy - 2 * s), (e + 11 * s, hy - 22 * s)], fill=INK, width=int(6 * s))
        d.ellipse([X(170) - 22 * s, hy + 6 * s, X(170) + 22 * s, hy + 34 * s], fill=PINK_D)
        return
    bob = abs(math.sin(walk * 9)) * 10 * s
    if halo > 0:
        hy = Y(270) - bob - 10 * math.sin(t * 3) * s
        d.ellipse([X(0) - 90 * s, hy - 22 * s, X(0) + 90 * s, hy + 22 * s], outline=GOLD, width=int(12 * s))
        for sg in (-1, 1):
            flap = math.sin(t * 7) * 30
            d.polygon([(X(-20), Y(170) - bob), (X(-20) + sg * 190 * s * halo, Y(260 + flap) - bob), (X(-20) + sg * 150 * s * halo, Y(150 + flap * 0.3) - bob)], fill=CREAM)
    for i, lx in enumerate((-80, -40, 45, 85)):                               # legs
        sw = math.sin(walk * 9 + i * math.pi) * 14 * s if walk else 0
        d.rounded_rectangle([X(lx) - 13 * s + sw, Y(70) - bob, X(lx) + 13 * s + sw, ground], 8 * s, fill=PINK_D)
    d.ellipse([X(-130), Y(200) - bob, X(130), Y(55) - bob], fill=PINK)          # body
    tx, ty = X(-128), Y(150) - bob                                             # curly tail
    d.arc([tx - 30 * s, ty - 30 * s, tx + 10 * s, ty + 10 * s], 0, 300, fill=PINK_D, width=int(9 * s))
    dip = eat * (16 + 12 * math.sin(t * 14)) * s
    hx, hy = X(140), Y(150) - bob + dip
    d.ellipse([hx - 70 * s, hy - 62 * s, hx + 70 * s, hy + 62 * s], fill=PINK)
    for ex in (-30, 25):                                                       # ears
        e = hx + f * ex * s
        d.polygon([(e - 24 * s, hy - 46 * s), (e + 24 * s, hy - 50 * s), (e + f * 6 * s, hy - 98 * s)], fill=PINK_D)
    sx = hx + f * 58 * s; d.ellipse([sx - 30 * s, hy - 10 * s, sx + 30 * s, hy + 34 * s], fill=PINK_D)
    for nx in (-10, 10): d.ellipse([sx + nx * s - 5 * s, hy + 6 * s, sx + nx * s + 5 * s, hy + 18 * s], fill=INK)
    ex_ = hx + f * 22 * s; d.ellipse([ex_ - 9 * s, hy - 26 * s, ex_ + 9 * s, hy - 8 * s], fill=INK)

def flag(d, x, top, s, nation, t=0.0):
    """A small waving flag on a pole: 'us' (stars and stripes) or 'uk' (red cross on blue)."""
    d.line([(x, top), (x, top + 330 * s)], fill=CREAM, width=int(8 * s))
    w, h = 170 * s, 110 * s
    wave = lambda u: math.sin(t * 5 + u * 4) * 8 * s * u
    if nation == 'us':
        for i in range(7):
            y0 = top + i * h / 7
            d.polygon([(x, y0), (x + w, y0 + wave(1)), (x + w, y0 + h / 7 + wave(1)), (x, y0 + h / 7)], fill=(190, 40, 40) if i % 2 == 0 else (245, 236, 220))
        d.rectangle([x, top, x + w * 0.42, top + h * 4 / 7], fill=(40, 60, 120))
        for i in range(6): d.ellipse([x + 10 * s + (i % 3) * 22 * s, top + 10 * s + (i // 3) * 24 * s, x + 18 * s + (i % 3) * 22 * s, top + 18 * s + (i // 3) * 24 * s], fill=CREAM)
    else:
        d.polygon([(x, top), (x + w, top + wave(1)), (x + w, top + h + wave(1)), (x, top + h)], fill=(40, 60, 120))
        d.line([(x, top + h / 2), (x + w, top + h / 2 + wave(1))], fill=CREAM, width=int(30 * s)); d.line([(x + w / 2, top), (x + w / 2, top + h)], fill=CREAM, width=int(30 * s))
        d.line([(x, top + h / 2), (x + w, top + h / 2 + wave(1))], fill=(190, 40, 40), width=int(16 * s)); d.line([(x + w / 2, top), (x + w / 2, top + h)], fill=(190, 40, 40), width=int(16 * s))

def sj_map(d, t, sc):
    """Vancouver Island (British), the US mainland and San Juan Island between two claimed borders."""
    sea = mix(BG0, LIQ, 0.3); land = mix(BG1, CREAM, 0.28)
    d.rounded_rectangle([50, VY0 + 20, W - 50, VY1 - 10], 30, fill=sea)
    d.polygon([(50, VY0 + 60), (420, VY0 + 40), (470, VY0 + 260), (380, VY0 + 470), (230, VY0 + 600), (50, VY0 + 640)], fill=land)       # Vancouver Is.
    d.polygon([(W - 50, VY0 + 20), (W - 50, VY1 - 10), (560, VY1 - 10), (650, VY0 + 520), (760, VY0 + 300), (700, VY0 + 120), (760, VY0 + 20)], fill=land)   # mainland
    isl = [(470, VY0 + 330), (540, VY0 + 300), (610, VY0 + 340), (600, VY0 + 430), (520, VY0 + 450), (480, VY0 + 400)]
    hot = 0.5 + 0.5 * math.sin(t * 6)
    d.polygon([(x - 18, y) if i < 0 else (x, y) for i, (x, y) in enumerate(isl)], fill=mix(GOLD, RED, hot * 0.5))
    text_c(d, (230, VY0 + 300), 'BRITISH', font('anton', 52), INK); text_c(d, (880, VY0 + 650), 'AMERICAN', font('anton', 52), INK)
    k = ease((t - 0.4) / 1.2)
    for col, xo, lab, ly in (((40, 60, 140), -60, 'US CLAIM', VY0 + 140), ((190, 40, 40), 90, 'UK CLAIM', VY0 + 560)):
        pts = [(540 + xo + math.sin(u * 5) * 30, VY0 + 30 + u * 640) for u in [j / 30 for j in range(31)]]
        m = int(k * 30)
        for j in range(0, m, 2): d.line([pts[j], pts[j + 1]], fill=col, width=10)
        if k > 0.9: text_c(d, (540 + xo * 2.1, ly), lab, font('anton', 40), CREAM, stroke=4, sfill=col)
    p = back((t - 1.2) / 0.4)
    if p > 0.02:
        d.rounded_rectangle([540 - 230 * p, VY0 + 470, 540 + 230 * p, VY0 + 540], 22, fill=INK)
        if p > 0.8: text_c(d, (540, VY0 + 505), 'SAN JUAN ISLAND', font('anton', 44), GOLD)

def potato_rows(d, ground, t, gone=0.0):
    for r in range(3):
        y = ground - 40 - r * 70; d.rounded_rectangle([90 + r * 40, y - 14, W - 90 - r * 40, y + 14], 12, fill=(110, 74, 40))
        for i in range(9):
            x = 130 + r * 40 + i * 100
            if (i + r) % 3 == 0 and gone > (i / 9): continue
            sway = math.sin(t * 2 + i + r) * 6
            for a in (-0.6, 0, 0.6): d.ellipse([x + sway + a * 40 - 18, y - 60 - abs(a) * -10, x + sway + a * 40 + 18, y - 24], fill=(96, 140, 60))

# ----- Pig War, remastered: real coastline map, engraved pig sprite -----
PW_BOX = (-123.75, -122.2, 47.8, 49.2)                  # lon0, lon1, lat0, lat1 of the coastline data
PW_K = 31.0                                             # base-map pixels per km
_pw = {}
def pw_px(lon, lat):
    """Longitude/latitude to base-map pixels (equirectangular at 48.5 N)."""
    return (lon - PW_BOX[0]) * 73.6 * PW_K, (PW_BOX[3] - lat) * 111.0 * PW_K

def pw_coast():
    if 'coast' not in _pw: _pw['coast'] = json.load(open(os.path.join(HERE, 'assets/pigwar/coast.json')))
    return _pw['coast']

def pw_base():
    """An antique-style map: parchment land, dark sea with ripple lines along every coast (cached)."""
    key = ('base', BG0, GOLD)
    if key not in _pw:
        Wb, Hb = int(pw_px(PW_BOX[1], 0)[0]), int(pw_px(0, PW_BOX[2])[1])
        q = 4                                                               # work at 1/4 size for the ripples
        mask = Image.new('L', (Wb // q, Hb // q), 0); md = ImageDraw.Draw(mask)
        for o in pw_coast():
            md.polygon([(x / q, y / q) for x, y in (pw_px(*pt) for pt in o['pts'])], fill=255 if o['level'] == 1 else 0)
        from scipy import ndimage
        dist = ndimage.distance_transform_edt(np.asarray(mask) == 0)
        sea = np.array(mix(BG0, (40, 58, 64), 0.7), np.float32); lit = np.array(mix(CREAM, GOLD, 0.3), np.float32)
        rip = ((dist % 9 < 1.3) & (dist < 40)).astype(np.float32) * np.clip(1 - dist / 40, 0, 1) * 0.35
        rgb = sea[None, None] * (1 - rip[..., None]) + lit[None, None] * rip[..., None]
        small = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8)).resize((Wb, Hb), Image.BICUBIC)
        land = Image.new('L', (Wb, Hb), 0); ld = ImageDraw.Draw(land)
        for o in pw_coast():
            ld.polygon([pw_px(*pt) for pt in o['pts']], fill=255 if o['level'] == 1 else 0)
        rng = np.random.default_rng(3)
        paper = np.array(mix(CREAM, GOLD, 0.35), np.float32)[None, None] * (0.9 + 0.1 * np.asarray(Image.fromarray((rng.random((Hb // 16, Wb // 16)) * 255).astype(np.uint8)).resize((Wb, Hb), Image.BICUBIC), np.float32)[..., None] / 255)
        paper_im = Image.fromarray(np.clip(paper, 0, 255).astype(np.uint8))
        small.paste(paper_im, (0, 0), land)
        edge = land.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.MaxFilter(5))
        small.paste(Image.new('RGB', (Wb, Hb), mix(INK, (90, 60, 30), 0.4)), (0, 0), edge)
        _pw[key] = small
    return _pw[key]

def pw_island(lon, lat):
    """The coastline polygon containing a point (in base-map pixels)."""
    k = ('isl', lon, lat)
    if k not in _pw:
        px, py = pw_px(lon, lat); best = None
        for o in pw_coast():
            if o['level'] != 1: continue
            pts = [pw_px(*q) for q in o['pts']]
            xs, ys = [a for a, b in pts], [b for a, b in pts]
            if not (min(xs) < px < max(xs) and min(ys) < py < max(ys)): continue
            inside = False
            for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
                if (y1 > py) != (y2 > py) and px < x1 + (py - y1) * (x2 - x1) / (y2 - y1): inside = not inside
            if inside and (best is None or len(pts) < len(best)): best = pts
        _pw[k] = best or []
    return _pw[k]

HARO = [(-123.32, 49.0), (-123.05, 48.83), (-123.02, 48.785), (-123.12, 48.745), (-123.24, 48.69), (-123.27, 48.6), (-123.24, 48.5), (-123.2, 48.4), (-123.25, 48.3), (-123.45, 48.26), (-123.75, 48.24)]
ROSARIO = [(-123.32, 49.0), (-123.05, 48.83), (-122.86, 48.77), (-122.77, 48.69), (-122.75, 48.6), (-122.74, 48.5), (-122.76, 48.4), (-122.85, 48.3), (-123.05, 48.27), (-123.45, 48.26), (-123.75, 48.24)]

def pw_map(img, sc, lt, tt):
    """Full-screen animated map of the San Juan dispute on real coastline."""
    base = pw_base(); bw, bh = base.size; RW, RH = FW * S, FH * S
    k = ease(lt / max(sc['dur'], 1.0))
    z0, z1 = sc.get('zoom', (1.0, 1.6)); z = (z0 + (z1 - z0) * k) * (1 + 0.05 * (1 - ease(lt / 0.25)))
    (ax, ay), (bx_, by_) = sc.get('f0', (-123.05, 48.6)), sc.get('f1', sc.get('f0', (-123.05, 48.6)))
    cxp, cyp = pw_px(ax + (bx_ - ax) * k, ay + (by_ - ay) * k)
    ch = bh / z * 0.92; cw = ch * RW / RH
    cxp = min(max(cxp, cw / 2), bw - cw / 2); cyp = min(max(cyp, ch / 2), bh - ch / 2)
    x0, y0 = cxp - cw / 2, cyp - ch / 2
    img.paste(base.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch))).resize((RW, RH), Image.BICUBIC), (0, 0))
    sx = FW / cw
    T = lambda lon, lat: ((pw_px(lon, lat)[0] - x0) * sx, (pw_px(lon, lat)[1] - y0) * sx)
    TP = lambda pts: [((x - x0) * sx, (y - y0) * sx) for x, y in pts]
    vig, grains = cine_overlays(); img.alpha_composite(vig)
    lay = Image.new('RGBA', img.size, (0, 0, 0, 0)); d = SD(ImageDraw.Draw(lay))
    mode = sc.get('mode', 'claims'); USB, UKR = (70, 110, 200), (215, 60, 50)
    sj = TP(pw_island(-123.08, 48.53))
    if mode == 'award':
        a = ease((lt - 0.8) / 0.8)
        for isl in ((-123.08, 48.53), (-122.9, 48.65), (-122.88, 48.5), (-123.2, 48.71)):
            pts = TP(pw_island(*isl))
            if pts: d.polygon(pts, fill=USB + (int(150 * a),))
    else:
        pulse = 0.5 + 0.5 * math.sin(lt * 6)
        if sj: d.polygon(sj, fill=GOLD + (int(90 + 90 * pulse),), outline=GOLD + (255,), width=6)
    def dashed(pts, col, prog, dash=True, w=10):
        seg = [(T(*a_), T(*b_)) for a_, b_ in zip(pts, pts[1:])]
        L = [math.dist(a_, b_) for a_, b_ in seg]; tot = sum(L) * prog; acc = 0
        for (pa, pb), l in zip(seg, L):
            if acc >= tot: break
            u = min(1.0, (tot - acc) / l); acc += l
            n = max(1, int(l * u / 22))
            for j in range(n):
                if dash and j % 2: continue
                f0_, f1_ = j / n * u, (j + 1) / n * u
                d.line([(pa[0] + (pb[0] - pa[0]) * f0_, pa[1] + (pb[1] - pa[1]) * f0_), (pa[0] + (pb[0] - pa[0]) * f1_, pa[1] + (pb[1] - pa[1]) * f1_)], fill=col, width=w)
    if mode == 'claims':
        dashed(HARO, USB + (255,), ease((lt - 0.6) / 1.4)); dashed(ROSARIO, UKR + (255,), ease((lt - 1.2) / 1.4))
    else:
        dashed(ROSARIO, UKR + (int(255 * (1 - ease(lt / 0.8))),), 1.0)
        dashed(HARO, GOLD + (255,), 1.0, dash=False, w=12)
    lab = lambda lon, lat, txt, size, col, f='anton': text_c(d, T(lon, lat), txt, font(f, size), col + (255,), stroke=5, sfill=INK)
    yv = T(-123.4, 48.6)[1]; yu = T(-122.6, 48.48)[1]
    d.text((40, yv), '< VANCOUVER IS.', font=font('anton', 46), fill=CREAM + (255,), anchor='lm', stroke_width=5, stroke_fill=INK)
    d.text((40, yv + 50), '   BRITISH', font=font('anton', 38), fill=mix(UKR, CREAM, 0.35) + (255,), anchor='lm', stroke_width=5, stroke_fill=INK)
    d.text((W - 40, yu), 'U.S.A. >', font=font('anton', 50), fill=CREAM + (255,), anchor='rm', stroke_width=5, stroke_fill=INK)
    d.text((W - 40, yu + 52), 'AMERICAN   ', font=font('anton', 38), fill=mix(USB, CREAM, 0.5) + (255,), anchor='rm', stroke_width=5, stroke_fill=INK)
    vx, vy = T(-123.365, 48.428); d.ellipse([vx - 11, vy - 11, vx + 11, vy + 11], fill=INK + (255,), outline=CREAM + (255,), width=3)
    text_c(d, (vx - 80, vy + 34), 'Victoria', font('serif', 34), CREAM + (255,), stroke=4)
    if mode == 'claims':
        if lt > 1.6: lab(-123.33, 48.47, 'US CLAIM', 34, mix(USB, CREAM, 0.55))
        if lt > 2.2: lab(-122.66, 48.47, 'UK CLAIM', 34, mix(UKR, CREAM, 0.45))
        text_c(d, T(-123.255, 48.555), 'Haro Str.', font('serif', 30), CREAM + (210,), stroke=3)
        text_c(d, T(-122.71, 48.555), 'Rosario Str.', font('serif', 30), CREAM + (210,), stroke=3)
    p = back((lt - 0.4) / 0.4)
    if p > 0.02 and sj:
        cx_, cy_ = T(-123.08, 48.45)
        d.rounded_rectangle([cx_ - 230 * p, cy_ - 38, cx_ + 230 * p, cy_ + 38], 22, fill=(INK if mode == 'claims' else mix(USB, INK, 0.3)) + (235,))
        if p > 0.8: text_c(d, (cx_, cy_), sc.get('label', 'SAN JUAN ISLAND'), font('anton', 46), GOLD + (255,))
    img.alpha_composite(lay); img.alpha_composite(grains[int(tt * 24) % len(grains)])

_pw_spr = {}
def pw_sprite(path, colour=0.5):
    """An RGBA cut-out, graded to the palette like the cinema scenes."""
    key = (path, colour, BG0, GOLD)
    if key not in _pw_spr:
        im = Image.open(os.path.join(HERE, path)).convert('RGBA'); a = im.getchannel('A').filter(ImageFilter.MinFilter(5))
        rgb = np.asarray(im.convert('RGB'), np.float32) / 255; g = (rgb @ np.array([0.299, 0.587, 0.114], np.float32))[..., None]
        lo, hi = np.array(INK, np.float32) * 0.8, np.array(mix(CREAM, GOLD, 0.15), np.float32)
        out = (lo + (hi - lo) * g) * (1 - colour) + rgb * 255 * colour
        spr = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)).convert('RGBA'); spr.putalpha(a)
        _pw_spr[key] = spr
    return _pw_spr[key]

def put_sprite(img, d, spr, x, bottom, w, flip=False, rot=0.0, squash=1.0, shadow=True):
    """Paste a sprite with its feet at layout point (x, bottom), w layout units wide."""
    W_ = max(2, int(w * S)); H_ = max(2, int(W_ * spr.height / spr.width * squash))
    im = spr.resize((W_, H_), Image.BILINEAR)
    if flip: im = im.transpose(Image.FLIP_LEFT_RIGHT)
    if rot: im = im.rotate(rot, resample=Image.BICUBIC, expand=True)
    px, py = d.p((x, bottom))
    if shadow:
        sh = Image.new('RGBA', (W_, max(4, W_ // 8)), (0, 0, 0, 0)); ImageDraw.Draw(sh).ellipse([0, 0, W_ - 1, sh.height - 1], fill=(0, 0, 0, 110))
        sh = sh.filter(ImageFilter.GaussianBlur(max(1, W_ // 40))); img.alpha_composite(sh, (int(px - W_ / 2), int(py - sh.height / 2)))
    img.alpha_composite(im, (int(px - im.width / 2), int(py - im.height)))

def potato_patch(d, ground, t, eaten=0.0):
    """Rows of leafy potato plants on tilled soil, with depth."""
    rng = random.Random(8)
    d.polygon([(40, ground - 300), (W - 40, ground - 300), (W + 60, ground + 40), (-60, ground + 40)], fill=mix(BG1, (92, 62, 34), 0.6))
    for r in range(5):
        y = ground - 270 + r * 70; sc_ = 0.55 + r * 0.14
        d.line([(60 - r * 20, y + 18 * sc_), (W - 60 + r * 20, y + 18 * sc_)], fill=mix((70, 46, 24), BG0, 0.3), width=int(14 * sc_))
        for i in range(10 - r // 2):
            x = 90 + i * (W - 180) / (9 - r // 2) + rng.uniform(-12, 12)
            if eaten > 0 and r >= 3 and abs(x - W / 2 - 60) < 260 * eaten: continue
            sw = math.sin(t * 2.2 + i * 0.7 + r) * 5 * sc_
            for j, a in enumerate((-0.9, -0.4, 0.1, 0.6, 1.0)):
                lx = x + math.sin(a) * 40 * sc_ + sw; ly = y - math.cos(a) * 34 * sc_ - 10 * sc_
                col = mix((70, 120, 50), (150, 170, 80), (j % 3) / 3)
                d.ellipse([lx - 20 * sc_, ly - 13 * sc_, lx + 20 * sc_, ly + 13 * sc_], fill=col)

def farmer(d, x, ground, s, t, rifle=0.0):
    """A silhouette farmer in a wide-brim hat; rifle in 0..1 raises the gun."""
    c = SIL
    for sg in (-1, 1): d.line([(x, ground - 150 * s), (x + sg * 26 * s, ground)], fill=c, width=int(28 * s))
    d.rounded_rectangle([x - 40 * s, ground - 300 * s, x + 40 * s, ground - 140 * s], 18 * s, fill=c)
    hy = ground - 340 * s; d.ellipse([x - 30 * s, hy - 32 * s, x + 30 * s, hy + 32 * s], fill=c)
    d.ellipse([x - 70 * s, hy - 34 * s, x + 70 * s, hy - 16 * s], fill=c); d.rounded_rectangle([x - 34 * s, hy - 70 * s, x + 34 * s, hy - 24 * s], 10 * s, fill=c)
    a = -0.15 - 1.25 * (1 - rifle)
    gx, gy = x - 20 * s, ground - 250 * s
    d.line([(gx, gy), (gx - math.cos(a) * 230 * s, gy + math.sin(a) * 230 * s)], fill=c, width=int(14 * s))
    d.line([(x, ground - 270 * s), (gx - math.cos(a) * 90 * s, gy + math.sin(a) * 90 * s)], fill=c, width=int(20 * s))
    return gx - math.cos(a) * 230 * s, gy + math.sin(a) * 230 * s

# ----- generic antique map on real coastline (region configs) -----
REGIONS = {
    'holland': dict(box=(4.15, 5.2, 51.9, 52.85), coast='assets/tulip/coast.json', lat0=52.4, k=40.0,
                    # water that existed in 1637 but is land today: the Haarlemmermeer and the wide IJ
                    water=[[(4.62, 52.372), (4.70, 52.356), (4.77, 52.332), (4.795, 52.30), (4.765, 52.262), (4.70, 52.232), (4.62, 52.222), (4.56, 52.243), (4.548, 52.29), (4.58, 52.342)],
                           [(4.97, 52.412), (4.92, 52.403), (4.86, 52.398), (4.79, 52.405), (4.72, 52.414), (4.685, 52.42), (4.70, 52.432), (4.78, 52.428), (4.86, 52.421), (4.93, 52.42), (4.98, 52.425)]],
                    cities={'AMSTERDAM': (4.895, 52.372), 'HAARLEM': (4.637, 52.381), 'LEIDEN': (4.497, 52.160), 'ALKMAAR': (4.748, 52.632)},
                    seas=[('North Sea', 4.3, 52.55), ('Zuiderzee', 5.12, 52.5), ('Haarlemmermeer', 4.675, 52.29)]),
    'atlantic': dict(box=(-85.0, 10.0, 5.0, 75.0), coast='assets/mc/coast.json', lat0=39.0, k=0.8, style='desert',
                     cities={'NEW YORK': (-74.0, 40.7), 'GIBRALTAR': (-5.35, 36.14)},
                     seas=[('ATLANTIC OCEAN', -42.0, 44.0), ('Azores', -27.0, 39.6), ('EUROPE', -3.0, 45.0), ('AFRICA', -6.0, 28.0), ('NORTH AMERICA', -80.0, 46.0)]),
    'outerbanks': dict(box=(-76.7, -75.1, 34.9, 36.45), coast='assets/roanoke/coast_ob.json', lat0=35.6, k=22.0, style='desert',
                       cities={'ROANOKE ISLAND': (-75.67, 35.88), 'CROATOAN': (-75.56, 35.25)},
                       seas=[('Atlantic Ocean', -75.28, 35.65), ('Pamlico Sound', -75.95, 35.3), ('Albemarle Sound', -76.3, 36.03)]),
    'florida': dict(box=(-82.6, -75.8, 23.8, 30.6), coast='assets/f19/coast_fl.json', lat0=27.2, k=4.2, style='desert',
                    cities={'FT. LAUDERDALE': (-80.15, 26.07)},
                    seas=[('Atlantic Ocean', -77.3, 28.8), ('FLORIDA', -81.6, 28.3), ('Bahamas', -77.0, 25.0), ('Florida Keys', -81.1, 24.45)]),
    'alaska': dict(box=(-175.0, -140.0, 62.0, 76.0), coast='assets/bay/coast_ak.json', lat0=69.0, k=3.0, style='arctic',
                   cities={'POINT BARROW': (-156.79, 71.29)},
                   seas=[('Arctic Ocean', -155.0, 72.9), ('Chukchi Sea', -168.0, 70.0), ('Beaufort Sea', -146.0, 71.4), ('ALASKA', -153.0, 67.5), ('SIBERIA', -172.0, 66.6)]),
    'channel': dict(box=(-3.2, 1.2, 48.9, 51.1), coast='assets/dday/coast_ch.json', lat0=50.0, k=8.0, style='desert',
                    cities={'PORTSMOUTH': (-1.09, 50.8), 'WEYMOUTH': (-2.45, 50.61)},
                    seas=[('ENGLAND', -1.6, 51.0), ('FRANCE', 0.3, 49.0), ('English Channel', -1.0, 50.1)]),
    'europe': dict(box=(-7.0, 20.0, 37.0, 55.0), coast='assets/monalisa/coast_eu.json', lat0=46.0, k=1.45, style='desert',
                   cities={'PARIS': (2.35, 48.86), 'FLORENCE': (11.25, 43.77)},
                   seas=[('FRANCE', 2.0, 46.6), ('ITALY', 12.6, 42.7), ('Mediterranean Sea', 5.5, 42.3), ('Alps', 7.6, 45.7)]),
    'wfront': dict(box=(-7.0, 20.0, 37.0, 55.0), coast='assets/monalisa/coast_eu.json', lat0=46.0, k=1.45, style='desert',
                   cities={'PARIS': (2.35, 48.86), 'YPRES': (2.88, 50.85)},
                   seas=[('FRANCE', 1.6, 46.6), ('GERMANY', 10.0, 51.0), ('North Sea', 3.2, 53.6), ('SWITZERLAND', 8.2, 46.75)]),
    'argonne': dict(box=(4.3, 5.9, 48.8, 49.6), coast='assets/cherami/coast_ar.json', rivers='assets/cherami/rivers_ar.json', river_w=6, lat0=49.2, k=20.0, style='desert',
                    cities={'LOST BATTALION': (4.94, 49.27), 'PIGEON LOFT': (5.19, 49.10), 'VERDUN': (5.38, 49.16)},
                    seas=[('Argonne Forest', 4.85, 49.17), ('Meuse', 5.27, 49.35)]),
    'egypt': dict(box=(24.0, 37.5, 17.0, 32.6), coast='assets/tut/coast_eg.json', rivers='assets/tut/rivers_eg.json', lat0=27.0, k=2.0, style='desert',
                  cities={'CAIRO': (31.24, 30.04), 'VALLEY OF THE KINGS': (32.60, 25.74)},
                  seas=[('Mediterranean Sea', 28.5, 32.1), ('Red Sea', 35.6, 24.6), ('EGYPT', 28.0, 26.0), ('Nile', 32.2, 27.6)]),
    'sfbay': dict(box=(-122.60, -122.30, 37.72, 37.93), coast='assets/alcatraz/coast_sf.json', lat0=37.82, k=100.0, style='desert',
                  cities={'ALCATRAZ': (-122.4229, 37.8267), 'ANGEL ISLAND': (-122.432, 37.862)},
                  seas=[('San Francisco Bay', -122.375, 37.845), ('Golden Gate', -122.48, 37.812), ('SAN FRANCISCO', -122.44, 37.765)]),
    'naples': dict(box=(13.75, 14.85, 40.35, 41.15), coast='assets/pompeii/coast_naples.json', lat0=40.75, k=32.0, style='desert',
                   cities={'VESUVIUS': (14.426, 40.821), 'POMPEII': (14.485, 40.749)},
                   seas=[('Bay of Naples', 14.18, 40.72), ('Capri', 14.24, 40.56)]),
    'med': dict(box=(10.0, 27.5, 23.5, 42.5), coast='assets/lbg/coast.json', lat0=33.0, k=3.2, style='desert',
                cities={'NAPLES': (14.27, 40.85), 'SOLUCH BASE': (20.25, 31.87)},
                seas=[('Mediterranean Sea', 17.6, 35.2), ('LIBYA', 15.8, 29.6), ('SAHARA DESERT', 21.0, 27.2), ('ITALY', 16.3, 41.2), ('Sicily', 14.1, 37.55)]),
}
_geo = {}
def geo_px(R, lon, lat):
    b = R['box']; return (lon - b[0]) * 111.32 * math.cos(math.radians(R['lat0'])) * R['k'], (b[3] - lat) * 111.0 * R['k']

def geo_base(name):
    R = REGIONS[name]; key = (name, BG0, GOLD)
    if key not in _geo:
        coast = json.load(open(os.path.join(HERE, R['coast'])))
        Wb, Hb = int(geo_px(R, R['box'][1], 0)[0]), int(geo_px(R, 0, R['box'][2])[1])
        def land_mask(q):
            m = Image.new('L', (Wb // q, Hb // q), 0); md = ImageDraw.Draw(m)
            for o in coast: md.polygon([(x / q, y / q) for x, y in (geo_px(R, *pt) for pt in o['pts'])], fill=255 if o['level'] == 1 else 0)
            for w in R.get('water', []): md.polygon([(x / q, y / q) for x, y in (geo_px(R, *pt) for pt in w)], fill=0)
            return m
        from scipy import ndimage
        q = 4; dist = ndimage.distance_transform_edt(np.asarray(land_mask(q)) == 0)
        desert = R.get('style') in ('desert', 'arctic'); arctic = R.get('style') == 'arctic'
        sea = np.array((18, 32, 46) if arctic else (22, 50, 66) if desert else mix(BG0, (40, 58, 64), 0.7), np.float32)
        lit = np.array((150, 178, 196) if arctic else (70, 120, 134) if desert else mix(CREAM, GOLD, 0.3), np.float32)
        rip = ((dist % 9 < 1.3) & (dist < 40)).astype(np.float32) * np.clip(1 - dist / 40, 0, 1) * (0.25 if desert else 0.35)
        if desert: rip = rip + np.clip(1 - dist / 6, 0, 1) * 0.5
        small = Image.fromarray(np.clip(sea[None, None] * (1 - rip[..., None]) + lit[None, None] * rip[..., None], 0, 255).astype(np.uint8)).resize((Wb, Hb), Image.BICUBIC)
        land = land_mask(1); rng = np.random.default_rng(5)
        noise = np.asarray(Image.fromarray((rng.random((Hb // 16, Wb // 16)) * 255).astype(np.uint8)).resize((Wb, Hb), Image.BICUBIC), np.float32)[..., None] / 255
        if R.get('style') == 'arctic':                                  # snow and ice
            n2 = np.asarray(Image.fromarray((rng.random((Hb // 60, Wb // 60)) * 255).astype(np.uint8)).resize((Wb, Hb), Image.BICUBIC), np.float32)[..., None] / 255
            paper = np.array((214, 222, 228), np.float32)[None, None] * (0.84 + 0.08 * noise + 0.08 * n2)
        elif R.get('style') == 'desert':                                # sand with dunes and darker rock
            n2 = np.asarray(Image.fromarray((rng.random((Hb // 60, Wb // 60)) * 255).astype(np.uint8)).resize((Wb, Hb), Image.BICUBIC), np.float32)[..., None] / 255
            paper = np.array((206, 168, 110), np.float32)[None, None] * (0.78 + 0.14 * noise + 0.16 * n2)
        else:
            paper = np.array(mix(CREAM, GOLD, 0.35), np.float32)[None, None] * (0.9 + 0.1 * noise)
        small.paste(Image.fromarray(np.clip(paper, 0, 255).astype(np.uint8)), (0, 0), land)
        small.paste(Image.new('RGB', (Wb, Hb), mix(INK, (90, 60, 30), 0.4)), (0, 0), land.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.MaxFilter(5)))
        if R.get('rivers'):                                             # real river lines (e.g. the Nile)
            rd = ImageDraw.Draw(small)
            for ln in json.load(open(os.path.join(HERE, R['rivers']))):
                rd.line([geo_px(R, *pt) for pt in ln], fill=tuple(int(v) for v in sea), width=R.get('river_w', 7), joint='curve')
        _geo[key] = small
    return _geo[key]

def geo_map(img, sc, lt, tt):
    """Full-screen antique map with a slow camera, pulsing cities and contracts flying between them."""
    R = REGIONS[sc.get('region', 'holland')]; base = geo_base(sc.get('region', 'holland')); bw, bh = base.size; RW, RH = FW * S, FH * S
    k = ease(lt / max(sc['dur'], 1.0)); z0, z1 = sc.get('zoom', (1.0, 1.3)); z = (z0 + (z1 - z0) * k) * (1 + 0.05 * (1 - ease(lt / 0.25)))
    (ax, ay), (bx_, by_) = sc.get('f0', (4.7, 52.4)), sc.get('f1', sc.get('f0', (4.7, 52.4)))
    cxp, cyp = geo_px(R, ax + (bx_ - ax) * k, ay + (by_ - ay) * k)
    ch = min(bh, bw * RH / RW) / z; cw = ch * RW / RH
    cxp = min(max(cxp, cw / 2), bw - cw / 2); cyp = min(max(cyp, ch / 2), bh - ch / 2); x0, y0 = cxp - cw / 2, cyp - ch / 2
    img.paste(base.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch))).resize((RW, RH), Image.BICUBIC), (0, 0))
    sx = FW / cw; T = lambda lon, lat: ((geo_px(R, lon, lat)[0] - x0) * sx, (geo_px(R, lon, lat)[1] - y0) * sx)
    vig, grains = cine_overlays(); img.alpha_composite(vig)
    lay = Image.new('RGBA', img.size, (0, 0, 0, 0)); d = SD(ImageDraw.Draw(lay))
    CITY = sc.get('cities', R['cities'])
    for nm, lon, lat in sc.get('seas', R.get('seas', [])):
        text_c(d, T(lon, lat), nm, font('serif', 40), CREAM + (215,), stroke=3)
    routes = sc.get('routes', [])
    for i, (a, b) in enumerate(routes * 3):                                   # contracts flying between towns
        st = 0.6 + i * 0.32; u = (lt - st) / 1.1
        if not 0 < u < 1: continue
        (xa, ya), (xb, yb) = T(*CITY[a]), T(*CITY[b]); u2 = ease(u)
        x = xa + (xb - xa) * u2; y = ya + (yb - ya) * u2 - math.sin(u2 * math.pi) * 120
        rot = math.sin(lt * 5 + i) * 10; w_, h_ = 54, 40
        pts = [(-w_, -h_), (w_, -h_), (w_, h_), (-w_, h_)]; c, sn = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        d.polygon([(x + px * c - py * sn, y + px * sn + py * c) for px, py in pts], fill=(242, 232, 206, 255), outline=INK + (255,), width=3)
        for j in range(3): d.line([(x - 34, y - 18 + j * 16), (x + 34 - (j == 2) * 26, y - 18 + j * 16)], fill=mix(INK, CREAM, 0.4) + (255,), width=4)
    if sc.get('poly'):                                                   # an outlined area, e.g. the Bermuda Triangle
        pp = [T(*q) for q in sc['poly']]; kp = ease((lt - sc.get('poly_t', 0.4)) / 0.8)
        if kp > 0:
            d.polygon(pp, fill=RED + (int(70 * kp),))
            for a_, b_ in zip(pp, pp[1:] + pp[:1]):
                d.line([a_, (a_[0] + (b_[0] - a_[0]) * kp, a_[1] + (b_[1] - a_[1]) * kp)], fill=RED + (255,), width=8)
    def along(pts, k):
        seg = list(zip(pts, pts[1:])); L = [math.dist(a, b) for a, b in seg]; tot = sum(L) * k; acc = 0; out = [pts[0]]
        for (a, b), l in zip(seg, L):
            if acc + l <= tot: out.append(b); acc += l
            else:
                u = (tot - acc) / max(l, 1e-6); out.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)); break
        return out
    sprite_at = None
    for pi_, pth in enumerate(sc.get('paths', [])):                     # several routes drawn at once (no sprite)
        pts_ = [T(*q) for q in pth]; k0_, k1_ = sc.get('paths_t', (0.3, 3.0)); kp_ = ease((lt - k0_ - pi_ * 0.15) / (k1_ - k0_))
        if kp_ <= 0: continue
        tr_ = along(pts_, kp_)
        for j in range(len(tr_) - 1):
            a_, b_ = tr_[j], tr_[j + 1]; L_ = math.dist(a_, b_); n_ = max(1, int(L_ / 24))
            for q in range(0, n_, 2):
                u0, u1 = q / n_, min(1, (q + 1) / n_)
                d.line([(a_[0] + (b_[0] - a_[0]) * u0, a_[1] + (b_[1] - a_[1]) * u0), (a_[0] + (b_[0] - a_[0]) * u1, a_[1] + (b_[1] - a_[1]) * u1)], fill=(255, 214, 90, 255), width=7)
        hx_, hy_ = tr_[-1]; d.ellipse([hx_ - 9, hy_ - 9, hx_ + 9, hy_ + 9], fill=(255, 236, 190, 255))
    if sc.get('flight'):
        pts = [T(*q) for q in sc['flight']]; k0, k1 = sc.get('flight_t', (0.3, 3.0)); kf = ease((lt - k0) / (k1 - k0)) if k1 > k0 else 1
        if sc.get('flight_done'): kf = 1.0
        tr = along(pts, max(kf, 0.001))
        for j in range(len(tr) - 1):
            a_, b_ = tr[j], tr[j + 1]; L_ = math.dist(a_, b_); n_ = max(1, int(L_ / 26))
            for q in range(0, n_, 2):
                u0, u1 = q / n_, min(1, (q + 1) / n_)
                d.line([(a_[0] + (b_[0] - a_[0]) * u0, a_[1] + (b_[1] - a_[1]) * u0), (a_[0] + (b_[0] - a_[0]) * u1, a_[1] + (b_[1] - a_[1]) * u1)], fill=(255, 214, 90, 255), width=8)
        if len(tr) > 1 and not sc.get('flight_done'):
            (xa, ya), (xb, yb) = tr[-2], tr[-1]; sprite_at = (xb, yb, math.atan2(yb - ya, xb - xa))
    if sc.get('walk'):
        pts = [T(*q) for q in sc['walk']]; k0, k1 = sc.get('walk_t', (0.4, 3.0)); kw = ease((lt - k0) / (k1 - k0))
        tr = along(pts, max(kw, 0.001)); step = 0
        for j in range(len(tr) - 1):
            a_, b_ = tr[j], tr[j + 1]; L_ = math.dist(a_, b_); n_ = int(L_ / 16)
            for q in range(n_):
                u = q / max(n_, 1); x_, y_ = a_[0] + (b_[0] - a_[0]) * u, a_[1] + (b_[1] - a_[1]) * u
                nx, ny = -(b_[1] - a_[1]) / max(L_, 1), (b_[0] - a_[0]) / max(L_, 1); side = 6 if step % 2 else -6; step += 1
                d.ellipse([x_ + nx * side - 4, y_ + ny * side - 5, x_ + nx * side + 4, y_ + ny * side + 5], fill=(60, 36, 20, 255))
        if kw > 0:
            hx, hy = tr[-1]; d.ellipse([hx - 12, hy - 12, hx + 12, hy + 12], fill=(255, 240, 220, 255), outline=(60, 36, 20, 255), width=4)
            if sc.get('walk_label'):
                txt = sc['walk_label'].replace('{n}', str(int(round(sc.get('walk_miles', 0) * kw))))
                text_c(d, (hx, hy - 60), txt, font('anton', 54), CREAM + (255,), stroke=6, sfill=INK)
    for pin in sc.get('pins', []):
        lon, lat, lab_ = pin[:3]; tp = pin[3] if len(pin) > 3 else 0.5; p_ = back((lt - tp) / 0.35)
        if p_ <= 0.02: continue
        x, y = T(lon, lat); r = 16 * p_
        d.ellipse([x - r - 10, y - r - 10, x + r + 10, y + r + 10], fill=RED + (110,)); d.ellipse([x - r, y - r, x + r, y + r], fill=RED + (255,), outline=CREAM + (255,), width=4)
        text_c(d, (x, y + 52), lab_, font('anton', int(48 * min(p_, 1))), CREAM + (255,), stroke=6, sfill=INK)
    for i, (txt, tk) in enumerate(sc.get('ticker', [])):                # sightings appearing one by one
        q = back((lt - tk) / 0.3)
        if q > 0.02:
            y_ = 700 + i * 78; d.rounded_rectangle([60, y_ - 32, 60 + 300 * q, y_ + 32], 18, fill=INK + (215,))
            if q > 0.8: d.text((84, y_), txt, font=font('anton', 46), fill=GOLD + (255,), anchor='lm')
    hot = sc.get('hot', [])
    for i, (nm, (lon, lat)) in enumerate(CITY.items()):
        x, y = T(lon, lat); p = back((lt - 0.2 - i * 0.12) / 0.35)
        if p <= 0.02: continue
        if nm in hot:
            r = 34 + 14 * (0.5 + 0.5 * math.sin(lt * 6)); d.ellipse([x - r, y - r, x + r, y + r], fill=RED + (90,))
        r = 15 * p; d.ellipse([x - r, y - r, x + r, y + r], fill=(RED if nm in hot else INK) + (255,), outline=CREAM + (255,), width=4)
        text_c(d, (x, y - 50), nm, font('anton', 50 * p), CREAM + (255,), stroke=6, sfill=INK)
    p = back((lt - 0.4) / 0.4); ly_ = 330 if LAYOUT.get('lower') else (1300 if LAYOUT.get('safe') else 1545)
    if p > 0.02 and sc.get('label'):
        lw = d.textlength(sc['label'], font=font('anton', 56)) / 2 + 44
        d.rounded_rectangle([FW / 2 - lw * p, ly_ - 48, FW / 2 + lw * p, ly_ + 48], 26, fill=RED + (240,))
        if p > 0.8: text_c(d, (FW / 2, ly_), sc['label'], font('anton', 56), CREAM + (255,))
    img.alpha_composite(lay)
    if sprite_at and sc.get('sprite_img'):
        x, y, ang = sprite_at; spr = Image.open(os.path.join(HERE, sc['sprite_img'])).convert('RGBA') if sc['sprite_img'] not in _geo else _geo[sc['sprite_img']]
        _geo[sc['sprite_img']] = spr
        w_ = int(sc.get('sprite_w', 260) * S); im = spr.resize((w_, int(w_ * spr.height / spr.width)), Image.LANCZOS)
        if sc.get('sprite_upright'):                                    # ships stay level, only face the way they go
            if (sc.get('sprite_faces') == 'right') != (math.cos(ang) > 0): im = im.transpose(Image.FLIP_LEFT_RIGHT)
            deg = math.sin(lt * 2.2) * 2.5
        elif math.cos(ang) > 0: im = im.transpose(Image.FLIP_LEFT_RIGHT); deg = -math.degrees(ang)
        else: deg = -(math.degrees(ang) - 180)
        if sc.get('sprite_alpha', 1.0) < 1: im.putalpha(im.getchannel('A').point(lambda v: int(v * sc['sprite_alpha'])))
        im = im.rotate(deg, resample=Image.BICUBIC, expand=True)
        sh = im.copy(); sh.putalpha(im.getchannel('A').point(lambda v: v * 0.35)); sh = Image.composite(Image.new('RGBA', im.size, (0, 0, 0, 255)), Image.new('RGBA', im.size, (0, 0, 0, 0)), sh.getchannel('A')).filter(ImageFilter.GaussianBlur(6 * S))
        img.alpha_composite(sh, (int(x * S - im.width / 2 + 30 * S), int(y * S - im.height / 2 + 40 * S)))
        img.alpha_composite(im, (int(x * S - im.width / 2), int(y * S - im.height / 2)))
    for cd in sc.get('cards', []):                                     # real photos pinned to the map like snapshots
        p_ = back((lt - cd.get('t', 0.5)) / 0.4)
        if p_ <= 0.02: continue
        key = ('card', cd['img'], cd.get('w', 360))
        if key not in _geo:
            ph = Image.open(os.path.join(HERE, cd['img'])).convert('RGB'); cw0, ch0 = ph.size; ar = 4 / 3
            if cw0 / ch0 > ar: nw = int(ch0 * ar); ph = ph.crop(((cw0 - nw) // 2, 0, (cw0 - nw) // 2 + nw, ch0))
            else: nh = int(cw0 / ar); ph = ph.crop((0, (ch0 - nh) // 2, cw0, (ch0 - nh) // 2 + nh))
            w_ = int(cd.get('w', 360) * S); ph = ph.resize((w_, int(w_ / ar)), Image.LANCZOS)
            bd = int(14 * S); card = Image.new('RGBA', (ph.width + 2 * bd, ph.height + 2 * bd + int(36 * S)), (244, 240, 230, 255)); card.paste(ph, (bd, bd))
            if cd.get('caption'):
                cdd = ImageDraw.Draw(card); cdd.text((card.width // 2, card.height - int(26 * S)), cd['caption'], font=font('anton', 30), fill=INK, anchor='mm')
            _geo[key] = card
        card = _geo[key]
        if cd.get('path'):
            kk = ease((lt - cd.get('t', 0.5)) / max(0.1, cd.get('dur', 3.0))); pts = [T(*q) for q in cd['path']]
            (x, y) = along(pts, max(kk, 0.001))[-1]
        else:
            x, y = T(*cd['at'])
        x += cd.get('dx', 0); y += cd.get('dy', -170)
        im_ = card.resize((max(2, int(card.width * min(p_, 1))), max(2, int(card.height * min(p_, 1)))), Image.BILINEAR).rotate(cd.get('rot', -4) + math.sin(lt * 1.3) * 1.2, resample=Image.BICUBIC, expand=True)
        if cd.get('alpha', 1.0) < 1: im_.putalpha(im_.getchannel('A').point(lambda v: int(v * cd['alpha'])))
        shd = Image.new('RGBA', im_.size, (0, 0, 0, 0)); shd.putalpha(im_.getchannel('A').point(lambda v: int(v * 0.45))); shd = shd.filter(ImageFilter.GaussianBlur(8 * S))
        img.alpha_composite(shd, (int(x * S - im_.width / 2 + 14 * S), int(y * S - im_.height / 2 + 18 * S)))
        img.alpha_composite(im_, (int(x * S - im_.width / 2), int(y * S - im_.height / 2)))
    img.alpha_composite(grains[int(tt * 24) % len(grains)])

# ----- Tulip mania: the Semper Augustus sprite, a price chart, coins and a balance -----
def tulip_plain(spr):
    """The same tulip without its virus stripes: petals filled in solid red, shading kept."""
    key = ('plain', id(spr))
    if key not in _pw_spr:
        a = np.asarray(spr, np.float32); h = a.shape[0]; out = a.copy()
        lum = (a[..., :3] @ np.array([0.299, 0.587, 0.114], np.float32))[..., None] / 255
        red = np.array([176, 30, 34], np.float32)
        flower = np.zeros((h, 1, 1), np.float32); flower[:int(h * 0.42)] = 1
        out[..., :3] = a[..., :3] * (1 - flower) + red * (0.55 + 0.45 * lum) * flower
        _pw_spr[key] = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), 'RGBA')
    return _pw_spr[key]

PRICE = [(0, 1.0), (2, 1.3), (3, 2.0), (4.5, 3.2), (6, 5.0), (7, 7.0), (9, 10.0), (10, 14.0), (11.4, 18.0), (11.7, 20.0), (12.6, 4.0), (13.6, 2.2), (16, 1.3)]
def tl_chart(d, t, dur, sc, img):
    x0, x1, yb, yt = 180, W - 160, VY1 - 60, VY0 + 40
    X = lambda wk: x0 + (x1 - x0) * wk / 16; Y = lambda v: yb - (yb - yt) * (v - 1) / 19.5
    d.rounded_rectangle([130, yt - 40, W - 120, yb + 80], 26, fill=mix(BG0, INK, 0.4))
    for j in range(1, 5): d.line([(x0, yb - j * (yb - yt) / 5), (x1, yb - j * (yb - yt) / 5)], fill=mix(BG1, BG0, 0.5), width=2)
    d.line([(x0, yt), (x0, yb), (x1, yb)], fill=CREAM, width=4)
    for wk, lab in ((0, 'NOV 1636'), (6, 'DEC'), (9.5, 'JAN 1637'), (12.6, 'FEB'), (16, '')):
        text_c(d, (X(wk) + 40, yb + 40), lab, font('anton', 34), CREAM)
    d.text((x0 + 16, yt + 10), 'BULB PRICES', font=font('anton', 40), fill=GOLD)
    crash = sc.get('mode') == 'crash'
    upto = 11.7 * ease(t / max(dur * 0.85, 1.5)) if not crash else 11.7 + 4.3 * ease((t - 0.5) / 1.8)
    pts = []
    for (a, va), (b, vb) in zip(PRICE, PRICE[1:]):
        for j in range(12):
            wk = a + (b - a) * j / 12
            if wk > upto: break
            u = j / 12; pts.append((X(wk), Y(va + (vb - va) * (u * u * (3 - 2 * u)))))
    if len(pts) > 1:
        peak = next(i for i, (x, y) in enumerate(pts) if x >= X(11.7) - 0.5) if upto >= 11.7 else len(pts)
        up, down = pts[:peak + 1], pts[peak:]
        d.polygon(up + [(up[-1][0], yb), (x0, yb)], fill=mix(BG0, GOLD, 0.18))
        d.line(up, fill=GOLD, width=10, joint='curve')
        if len(down) > 1: d.line(down, fill=RED, width=12, joint='curve')
        tx, ty = pts[-1]
        if not crash or upto < 12.0:
            put_sprite(img, d, pw_sprite('assets/tulip/tulip_sprite.png', 1.0), tx, ty + 10, 70, shadow=False)
            d.ellipse([tx - 14, ty - 14, tx + 14, ty + 14], fill=CREAM)
        else:
            put_sprite(img, d, pw_sprite('assets/tulip/tulip_sprite.png', 1.0), tx + 30, ty + 30, 70, rot=-70 * ease((t - 1.2) / 0.8), shadow=False)
    if crash and t > 0.9:
        p = back((t - 0.9) / 0.3); text_c(d, (W / 2 + 140, VY0 + 160), 'CRASH', font('anton', 170 * p), RED, stroke=8)
    if not crash and upto > 11.0:
        p = back((t - dur * 0.85) / 0.3)
        if p > 0.02: text_c(d, (X(11.7) - 80, Y(20) + 30), 'PEAK', font('anton', 70 * p), CREAM, stroke=5)

def coin_stack(d, x, base_y, n, t0, t):
    for j in range(n):
        if t < t0 + j * 0.03: break
        y = base_y - j * 13
        d.ellipse([x - 52, y - 15, x + 52, y + 15], fill=shade(GOLD, 0.75)); d.ellipse([x - 52, y - 21, x + 52, y + 9], fill=GOLD)
        d.ellipse([x - 34, y - 16, x + 34, y + 4], outline=shade(GOLD, 0.8), width=3)

def tl_coins(d, t, dur, sc, img):
    gy = VY1 - 60
    for i in range(10):
        col, row = i % 5, i // 5; x = 190 + col * 118; y = gy - row * 230
        p = back((t - 0.2 - i * 0.14) / 0.3)
        if p > 0.02: coin_stack(d, x, y, int(12 * min(p, 1)), 0, 99)
    p = back((t - 0.2) / 0.4)
    if p > 0.02: text_c(d, (430, VY0 + 40), "10 YEARS OF WAGES", font('anton', 58 * p), CREAM, stroke=5)
    k = min(10, max(0, int((t - 0.2) / 0.14) + 1)); text_c(d, (430, gy + 50), f'x{k}', font('anton', 60), GOLD, stroke=5)
    q = back((t - 1.8) / 0.4)
    if q > 0.02:
        text_c(d, (W - 300, VY0 + 330), '=', font('anton', 140 * q), GOLD, stroke=6)
        sw = math.sin(t * 2) * 3
        put_sprite(img, d, pw_sprite('assets/tulip/tulip_sprite.png', 1.0), W - 220, gy, 200 * q, rot=sw)
        text_c(d, (W - 220, gy + 50), '1 BULB', font('anton', 60), CREAM, stroke=5)

def canal_house(d, x, base, s):
    """A narrow Amsterdam canal house with a stepped gable."""
    w, h = 170 * s, 380 * s; brick = (150, 70, 48)
    steps = [(-1, 0), (-1, -0.62), (-0.7, -0.62), (-0.7, -0.75), (-0.42, -0.75), (-0.42, -0.88), (-0.18, -0.88), (-0.18, -1), (0.18, -1), (0.18, -0.88), (0.42, -0.88), (0.42, -0.75), (0.7, -0.75), (0.7, -0.62), (1, -0.62), (1, 0)]
    d.polygon([(x + a * w / 2, base + b * h) for a, b in steps], fill=brick, outline=(238, 228, 206), width=int(5 * s))
    for r in range(4):
        for c in range(3):
            wx, wy = x - w * 0.32 + c * w * 0.32, base - h * 0.12 - r * h * 0.13
            d.rectangle([wx - 16 * s, wy - 22 * s, wx + 16 * s, wy + 22 * s], fill=(238, 228, 206)); d.rectangle([wx - 11 * s, wy - 17 * s, wx + 11 * s, wy + 17 * s], fill=(60, 70, 80))
    d.rectangle([x - 22 * s, base - 70 * s, x + 22 * s, base], fill=(70, 44, 26))

def tl_scale(d, t, dur, sc, img):
    px, py, L = W / 2, VY0 + 200, 290
    tilt = 0.28 * math.cos(t * 2.4) * math.exp(-t * 0.9)
    d.polygon([(px - 130, VY1 - 30), (px + 130, VY1 - 30), (px + 30, VY1 - 70), (px - 30, VY1 - 70)], fill=GOLD)
    d.line([(px, py), (px, VY1 - 60)], fill=GOLD, width=18); d.ellipse([px - 22, py - 22, px + 22, py + 22], fill=GOLD)
    ax, ay = px - L * math.cos(tilt), py + L * math.sin(tilt); bx, by = px + L * math.cos(tilt), py - L * math.sin(tilt)
    d.line([(ax, ay), (bx, by)], fill=GOLD, width=16)
    for i, (x, y) in enumerate(((ax, ay), (bx, by))):
        d.line([(x, y), (x - 95, y + 230)], fill=GOLD, width=5); d.line([(x, y), (x + 95, y + 230)], fill=GOLD, width=5)
        d.pieslice([x - 125, y + 170, x + 125, y + 290], 0, 180, fill=GOLD)
        if i == 0: canal_house(d, x, y + 232, 0.62)
        else: put_sprite(img, d, pw_sprite('assets/tulip/tulip_sprite.png', 1.0), x, y + 232, 120, shadow=False)
    p = back((t - 1.0) / 0.4)
    if p > 0.02:
        d.rounded_rectangle([W / 2 - 330 * p, VY0 + 10, W / 2 + 330 * p, VY0 + 100], 26, fill=RED)
        if p > 0.8: text_c(d, (W / 2, VY0 + 55), '~10,000 GUILDERS EACH', font('anton', 52), CREAM)

def tl_virus(d, t, dur, sc, img):
    spr = pw_sprite('assets/tulip/tulip_sprite.png', 1.0); plain = tulip_plain(spr)
    k = ease((t - 0.9) / 1.4); sway = math.sin(t * 1.6) * 2.5
    cx, gy = W / 2, VY1 + 40
    put_sprite(img, d, plain, cx, gy, 330, rot=sway, shadow=False)
    if k > 0:
        tmp = Image.new('RGBA', img.size, (0, 0, 0, 0)); put_sprite(tmp, d, spr, cx, gy, 330, rot=sway, shadow=False)
        a = tmp.getchannel('A').point(lambda v: int(v * k)); tmp.putalpha(a); img.alpha_composite(tmp)
    rng = random.Random(4)
    for i in range(16):                                                      # flexuous rod-shaped virus particles
        a0 = rng.uniform(0, 2 * math.pi); r0 = rng.uniform(380, 560); st = rng.uniform(0, 0.9)
        u = ease((t - st) / 1.3); r = r0 * (1 - 0.78 * u)
        x = cx + math.cos(a0 + t * 0.4) * r; y = VY0 + 170 + math.sin(a0 + t * 0.4) * r * 0.75
        if u >= 1: continue
        pts = [(x + j * 9 * math.cos(a0 * 3) , y + j * 9 * math.sin(a0 * 3) + math.sin(j * 0.9 + t * 6) * 8) for j in range(9)]
        d.line(pts, fill=(130, 220, 140), width=9, joint='curve')
    p = back((t - 1.6) / 0.4)
    if p > 0.02:
        d.rounded_rectangle([cx - 330 * p, VY0 - 70, cx + 330 * p, VY0 + 20], 26, fill=(60, 150, 80))
        if p > 0.8: text_c(d, (cx, VY0 - 25), 'TULIP BREAKING VIRUS', font('anton', 52), CREAM)

def cine_marks(img, sc, lt, I2S):
    """Overlays on a cinema picture: a glowing path traced along points, and labelled pointers."""
    lay = Image.new('RGBA', img.size, (0, 0, 0, 0)); d = SD(ImageDraw.Draw(lay))
    tr = sc.get('trace')
    if tr:
        t0, t1 = sc.get('trace_t', (0.4, 1.8)); k = ease((lt - t0) / (t1 - t0))
        pts = [I2S(*q) for q in tr]
        seg = list(zip(pts, pts[1:])); L = [math.dist(a, b) for a, b in seg]; tot = sum(L) * k; acc = 0; drawn = [pts[0]]
        for (a, b), l in zip(seg, L):
            if acc + l <= tot: drawn.append(b); acc += l
            else:
                u = (tot - acc) / l; drawn.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)); break
        if k > 0 and len(drawn) > 1:
            for w_, a_ in ((46, 50), (30, 90), (16, 200)):
                d.line(drawn, fill=(255, 120, 40, a_), width=w_, joint='curve')
            hx, hy = drawn[-1]; r = 22 + 6 * math.sin(lt * 14)
            d.ellipse([hx - r, hy - r, hx + r, hy + r], fill=(255, 236, 190, 255))
    for m in sc.get('marks', []):
        p = back((lt - m.get('t', 1.0)) / 0.35)
        if p <= 0.02: continue
        x, y = I2S(*m['at']); side = m.get('side', 1); lx = x + side * 150; ly = y + m.get('dy', 0)
        d.ellipse([x - 16, y - 16, x + 16, y + 16], outline=(255, 236, 190, 255), width=6)
        d.line([(x + side * 16, y), (lx, ly)], fill=(255, 236, 190, 255), width=5)
        f = font('anton', 46); tw = d.textlength(m['label'], font=f) * p
        bx0, bx1 = (lx, lx + tw + 40) if side > 0 else (lx - tw - 40, lx)
        d.rounded_rectangle([bx0, ly - 38, bx1, ly + 38], 20, fill=RED + (240,))
        if p > 0.8: d.text(((bx0 + bx1) / 2, ly), m['label'], font=f, fill=CREAM + (255,), anchor='mm')
    img.alpha_composite(lay)

# ----- Phineas Gage (1848): blast hole, flight of the iron, the brain -----
def tamping_iron(d, x, y_top, length, ang=0.0, w=16):
    """The tapered iron: blunt end at the bottom, a point at the top; ang tilts it (radians)."""
    dx, dy = math.sin(ang), -math.cos(ang); nx, ny = -dy, dx
    bx, by = x - dx * length, y_top - dy * length
    tip = (x + dx * 0, y_top)
    pts = [(bx + nx * w, by + ny * w), (bx + dx * length * 0.7 + nx * w * 0.8, by + dy * length * 0.7 + ny * w * 0.8), tip,
           (bx + dx * length * 0.7 - nx * w * 0.8, by + dy * length * 0.7 - ny * w * 0.8), (bx - nx * w, by - ny * w)]
    d.polygon(pts, fill=(52, 46, 42)); d.line([pts[0], pts[1], tip], fill=(150, 140, 128), width=4)

def rock_section(d, top, bot):
    bands = [(150, 118, 84), (128, 98, 70), (160, 128, 92), (118, 90, 64), (140, 108, 78)]
    h = (bot - top) / len(bands)
    for i, c in enumerate(bands):
        y0 = top + i * h
        d.polygon([(40, y0 + math.sin(i) * 12), (W - 40, y0 - math.cos(i) * 10), (W - 40, y0 + h + 8), (40, y0 + h + 8)], fill=mix(c, BG0, 0.15))
    rng = random.Random(6)
    for _ in range(60):
        x, y = rng.uniform(60, W - 60), rng.uniform(top + 20, bot - 10); r = rng.uniform(4, 12)
        d.ellipse([x - r, y - r * 0.7, x + r, y + r * 0.7], fill=mix((100, 76, 52), BG0, 0.2))

def gg_blast(d, t, dur, sc, img):
    top, bot = VY0 + 260, VY1 + 60; cx = W / 2
    d.rectangle([40, VY0 - 60, W - 40, top], fill=mix(BG0, (120, 140, 160), 0.25))
    rock_section(d, top, bot)
    hole_top, hole_bot = top, bot - 30
    d.rectangle([cx - 34, hole_top, cx + 34, hole_bot], fill=(30, 22, 16))
    pw_top = hole_bot - 190
    rng = random.Random(3)
    for _ in range(140):
        x, y = rng.uniform(cx - 28, cx + 28), rng.uniform(pw_top, hole_bot - 4); d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=(18, 16, 14) if rng.random() < 0.7 else (70, 66, 60))
    d.line([(cx + 10, pw_top - 20), (cx + 26, top - 30), (cx + 120, top - 70)], fill=(200, 180, 120), width=5)
    lab = lambda x, y, txt, side=1: (d.line([(x, y), (x + side * 120, y)], fill=CREAM, width=4), text_c(d, (x + side * 230, y), txt, font('anton', 46), CREAM, stroke=5))
    if sc.get('mode', 'prep') == 'prep':
        bob = abs(math.sin(t * 5)) * 70 * min(1, t / 0.6)
        tip_y = pw_top - 10 - bob
        tamping_iron(d, cx, tip_y - 560, 560, w=22)
        hx = cx - 150; person(d, hx, top - 40, 3.2, SIL); d.line([(hx + 30, top - 170), (cx - 10, tip_y - 380)], fill=SIL, width=22)
        lab(cx + 40, hole_bot - 90, 'GUNPOWDER'); lab(cx - 40, top + 80, 'ROCK', -1)
        p = back((t - 0.8) / 0.35)
        if p > 0.02:
            d.rounded_rectangle([cx - 340 * p, VY0 - 40, cx + 340 * p, VY0 + 50], 24, fill=INK)
            if p > 0.8: text_c(d, (cx, VY0 + 5), 'IRON: 3 FT 7 IN · 13 LB', font('anton', 50), GOLD)
    else:
        hit = 0.35
        if t < hit: tamping_iron(d, cx, pw_top - 10 - 560, 560, w=22)
        else:
            k = (t - hit) / 0.5
            y = pw_top - 570 - k * 2600
            for j in range(6): d.line([(cx - 20 + j * 8, y + 560 + j * 30), (cx - 20 + j * 8, y + 900 + j * 60)], fill=(255, 220, 150), width=4)
            tamping_iron(d, cx, y, 560, w=22)
            fr = ease((t - hit) / 1.6)
            puff_cloud(d, cx, top - 60 - 200 * fr, t, n=16, spread=200 + 380 * fr, col=mix((120, 110, 100), BG0, 0.2))
            for i in range(14):
                a = math.pi + (i + 0.5) / 14 * math.pi; r0, r1 = 60 + 200 * fr, 160 + 620 * fr
                d.line([(cx + math.cos(a) * r0, top + math.sin(a) * r0 * 0.8), (cx + math.cos(a) * r1, top + math.sin(a) * r1 * 0.8)], fill=mix((255, 200, 90), BG0, fr * 0.7), width=int(18 * (1 - fr * 0.7)))
            rr = 140 * (1 - fr * 0.6); d.ellipse([cx - rr, top - rr, cx + rr, top + rr * 0.4], fill=mix((255, 240, 200), (230, 90, 40), fr))
            rng = random.Random(9)
            for i in range(24):
                a = rng.uniform(math.pi * 1.05, math.pi * 1.95); v = rng.uniform(300, 900) * fr
                x, y2 = cx + math.cos(a) * v, top + math.sin(a) * v + 600 * fr * fr
                d.polygon([(x, y2 - 12), (x + 14, y2), (x, y2 + 10), (x - 12, y2)], fill=(120, 96, 70))
            if t - hit < 0.12: d.rectangle([40, VY0 - 120, W - 40, VY1 + 90], fill=(255, 248, 230))
            p = back((t - hit - 0.15) / 0.3)
            if p > 0.02: text_c(d, (cx, VY0 + 60), 'BOOM', font('anton', 200 * p), RED, stroke=8)
        p = back((t - 0.05) / 0.3)
        if p > 0.02 and t < hit + 0.1: text_c(d, (cx + 160, pw_top - 40), 'SPARK!', font('anton', 70 * p), GOLD, stroke=5)

def gg_flight(d, t, dur, sc, img):
    gy = VY1 - 170; x0, x1 = 170, W - 150
    d.rectangle([40, gy, W - 40, gy + 60], fill=mix(BG1, (90, 110, 60), 0.5))
    person(d, x0, gy - 40, 3.0, SIL)
    k = ease(t / 1.6); x = x0 + (x1 - x0) * k; y = gy - 40 - math.sin(k * math.pi) * 560
    ang = math.atan2(-(math.cos(k * math.pi) * 560 * math.pi) / (x1 - x0), 1) + math.pi / 2 if k < 1 else math.pi / 2 + 0.25
    if k >= 1: tamping_iron(d, x1 + 130, gy - 30, 300, ang=1.3, w=13)
    else:
        for j in range(1, 10):
            kk = max(0, k - j * 0.02); xx = x0 + (x1 - x0) * kk; yy = gy - 40 - math.sin(kk * math.pi) * 560
            d.ellipse([xx - 6, yy - 6, xx + 6, yy + 6], fill=mix(GOLD, BG0, j / 10))
        tamping_iron(d, x + 75 * math.cos(ang - math.pi / 2), y + 75 * math.sin(ang - math.pi / 2), 300, ang=ang, w=13)
    m = ease((t - 1.5) / 0.6)
    if m > 0:
        y_ = gy + 90; d.line([(x0, y_), (x0 + (x1 - x0) * m, y_)], fill=GOLD, width=8)
        for i in range(9):
            if i / 8 <= m: d.line([(x0 + (x1 - x0) * i / 8, y_ - 16), (x0 + (x1 - x0) * i / 8, y_ + 16)], fill=GOLD, width=5)
        if m > 0.9: text_c(d, (W / 2, y_ - 70), 'ABOUT 80 FEET  (25 M)', font('anton', 64), CREAM, stroke=6)

BRAIN = [(-0.98, 0.1), (-0.95, -0.25), (-0.8, -0.55), (-0.55, -0.78), (-0.2, -0.9), (0.15, -0.88), (0.5, -0.75), (0.78, -0.5), (0.95, -0.18), (0.98, 0.15),
         (0.88, 0.38), (0.62, 0.45), (0.35, 0.48), (0.1, 0.56), (-0.12, 0.62), (-0.38, 0.6), (-0.62, 0.5), (-0.85, 0.36)]
def gg_brain(d, t, dur, sc, img):
    cx, cy, rx, ry = W / 2 + 20, VY0 + 390, 380, 260
    P = lambda u, v: (cx + u * rx, cy + v * ry)
    d.ellipse([cx + 0.45 * rx, cy + 0.35 * ry, cx + 0.95 * rx, cy + 0.85 * ry], fill=(200, 150, 140))              # cerebellum
    d.polygon([P(0.18, 0.5), P(0.38, 0.5), P(0.34, 1.15), P(0.22, 1.15)], fill=(190, 140, 130))                   # brainstem
    d.polygon([P(*q) for q in BRAIN], fill=(232, 178, 166), outline=(150, 96, 90), width=6)
    pulse = 0.5 + 0.5 * math.sin(t * 5); a = ease((t - 0.3) / 0.6)
    front = [(-0.98, 0.1), (-0.95, -0.25), (-0.8, -0.55), (-0.55, -0.78), (-0.2, -0.9), (-0.05, -0.89), (-0.12, -0.4), (-0.2, 0.0), (-0.3, 0.3), (-0.38, 0.6), (-0.62, 0.5), (-0.85, 0.36)]
    d.polygon([P(*q) for q in front], fill=mix((232, 178, 166), (220, 50, 40), a * (0.55 + 0.25 * pulse)))
    rng = random.Random(12)
    for _ in range(26):                                                                    # folds
        u, v = rng.uniform(-0.8, 0.8), rng.uniform(-0.7, 0.35)
        if (u / 0.95) ** 2 + (v / 0.85) ** 2 > 0.8: continue
        pts = []
        for j in range(7):
            pts.append(P(u + j * 0.05 * math.cos(rng.uniform(-1, 1)), v + math.sin(j * 1.3 + u * 5) * 0.05)); 
        d.line(pts, fill=(170, 110, 100), width=5, joint='curve')
    d.line([P(-0.05, -0.89), P(-0.12, -0.4), P(-0.2, 0.0), P(-0.3, 0.3)], fill=(140, 80, 74), width=7)          # central sulcus
    if sc.get('mode', 'injury') == 'injury':
        k = ease((t - 0.8) / 1.0)
        a0, a1 = P(-0.62, 1.05), P(-0.38, -1.25)
        if k > 0:
            e = (a0[0] + (a1[0] - a0[0]) * k, a0[1] + (a1[1] - a0[1]) * k)
            d.line([a0, e], fill=(52, 46, 42), width=26); d.line([a0, e], fill=(120, 110, 100), width=6)
        lbl = 'LEFT FRONTAL LOBE'
    else:
        lbl = 'PERSONALITY · SELF-CONTROL'
    p = back((t - 0.5) / 0.35)
    if p > 0.02:
        d.rounded_rectangle([W / 2 - 400 * p, VY0 + 10, W / 2 + 400 * p, VY0 + 100], 26, fill=RED)
        if p > 0.8: text_c(d, (W / 2, VY0 + 55), lbl, font('anton', 52), CREAM)
    text_c(d, P(-0.85, 0.78), '< FRONT', font('anton', 44), CREAM, stroke=4)

# ----- the Radium Girls (1917-1938): glowing paint, the brush, bones, the courts -----
RAD = (150, 255, 150)
_glows = {}
def glow_at(img, d, x, y, r, a=1.0, col=RAD):
    """Composite a soft radioactive-green glow centred on layout point (x, y)."""
    R = max(4, int(r * S)); key = (R, col)
    if key not in _glows:
        yy, xx = np.mgrid[-R:R, -R:R].astype(np.float32); f = np.clip(1 - np.sqrt(xx ** 2 + yy ** 2) / R, 0, 1) ** 2.2
        g = np.zeros((2 * R, 2 * R, 4), np.uint8); g[..., :3] = col; g[..., 3] = (f * 255).astype(np.uint8); _glows[key] = Image.fromarray(g, 'RGBA')
    im = _glows[key]
    if a < 0.99: im = im.copy(); im.putalpha(im.getchannel('A').point(lambda v: int(v * max(0, min(1, a)))))
    px, py = (d.p((x, y)) if d is not None else (x * S, y * S))
    img.alpha_composite(im, (int(px - R), int(py - R)))

def glow_text(img, d, xy, txt, f, a=1.0):
    """Luminous paint lettering: a blurred halo under crisp pale-green strokes."""
    lay = Image.new('RGBA', img.size, (0, 0, 0, 0)); ld = SD(ImageDraw.Draw(lay), d.ox, d.oy)
    text_c(ld, xy, txt, f, RAD + (int(255 * a),), stroke=int(10 * a), sfill=RAD + (int(160 * a),))
    img.alpha_composite(lay.filter(ImageFilter.GaussianBlur(10 * S)))
    text_c(d, xy, txt, f, mix(RAD, (255, 255, 255), 0.5))

def watch_face(img, d, cx, cy, r, painted, t, brush=None):
    d.ellipse([cx - r - 34, cy - r - 34, cx + r + 34, cy + r + 34], fill=(150, 116, 50)); d.ellipse([cx - r - 20, cy - r - 20, cx + r + 20, cy + r + 20], fill=(212, 172, 84))
    d.rounded_rectangle([cx - 40, cy - r - 80, cx + 40, cy - r - 24], 12, fill=(190, 150, 70))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(16, 20, 18))
    glow_at(img, d, cx, cy, r * 1.3, 0.12 + 0.1 * painted)
    for i in range(12):
        a = math.radians(i * 30 - 60); x, y = cx + math.cos(a) * r * 0.78, cy + math.sin(a) * r * 0.78
        num = str((i + 2) % 12 + 1) if False else str(i + 1)
        k = min(1, max(0, painted * 12 - i))
        if k > 0: glow_text(img, d, (x, y), num, font('anton', int(r * 0.24)), k)
    ang_h, ang_m = math.radians(t * 6 - 90), math.radians(t * 70 - 90)
    d.line([(cx, cy), (cx + math.cos(ang_h) * r * 0.45, cy + math.sin(ang_h) * r * 0.45)], fill=mix(RAD, (40, 60, 40), 0.3), width=14)
    d.line([(cx, cy), (cx + math.cos(ang_m) * r * 0.7, cy + math.sin(ang_m) * r * 0.7)], fill=mix(RAD, (40, 60, 40), 0.3), width=8)
    d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=(212, 172, 84))
    if brush:
        bx, by = brush; d.line([(bx, by), (bx + 210, by - 260)], fill=(120, 80, 40), width=14); d.polygon([(bx - 8, by + 4), (bx + 10, by - 10), (bx + 26, by - 34), (bx + 4, by - 20)], fill=RAD)
        glow_at(img, d, bx, by, 60, 0.9)

def woman_profile(d, x, y, s, col):
    """A side-on head and shoulders facing right, with a 1920s bob."""
    P = lambda u, v: (x + u * s, y + v * s)
    face = [(0, -150), (40, -146), (70, -120), (82, -86), (78, -60), (96, -40), (84, -30), (88, -14), (80, -6), (84, 6), (70, 22), (50, 30), (40, 60), (-30, 70), (-60, 20), (-70, -60), (-50, -130)]
    d.polygon([P(*q) for q in face], fill=col)
    d.polygon([P(-30, 60), (P(40, 60)), P(110, 130), P(140, 230), P(-160, 230), P(-130, 120)], fill=col)
    hair = [(-80, -60), (-84, -120), (-50, -175), (10, -186), (60, -170), (86, -130), (70, -118), (30, -136), (-10, -120), (-30, -40), (-60, 0), (-90, -10)]
    d.polygon([P(*q) for q in hair], fill=mix(col, (0, 0, 0), 0.5))
    return P(86, 2)                                                                # the lips

def rg_dial(d, t, dur, sc, img):
    cx, cy, r = W / 2, VY0 + 330, 300
    painted = ease(t / max(dur * 0.8, 1.5))
    i = min(11, int(painted * 12)); a = math.radians(i * 30 - 60)
    bx, by = cx + math.cos(a) * r * 0.78 + 20, cy + math.sin(a) * r * 0.78 - 10
    watch_face(img, d, cx, cy, r, painted, t, brush=(bx, by) if painted < 1 else None)

def rg_lip(d, t, dur, sc, img):
    lips = woman_profile(d, 230, VY0 + 420, 1.55, SIL)
    pot = (720, VY1 - 80); dial = (820, VY0 + 380)
    d.rounded_rectangle([pot[0] - 70, pot[1] - 90, pot[0] + 70, pot[1]], 14, fill=(170, 170, 160)); d.ellipse([pot[0] - 70, pot[1] - 104, pot[0] + 70, pot[1] - 76], fill=RAD)
    glow_at(img, d, pot[0], pot[1] - 90, 110, 0.8)
    d.ellipse([dial[0] - 120, dial[1] - 120, dial[0] + 120, dial[1] + 120], fill=(212, 172, 84)); d.ellipse([dial[0] - 100, dial[1] - 100, dial[0] + 100, dial[1] + 100], fill=(16, 20, 18))
    cyc = 1.5; ph = (t % cyc) / cyc; stops = [(lips[0] + 30, lips[1]), (pot[0], pot[1] - 100), (dial[0] - 40, dial[1] - 20)]
    seg = int(ph * 3); u = ease((ph * 3) % 1 / 0.6)
    a_, b_ = stops[seg], stops[(seg + 1) % 3]; tip = (a_[0] + (b_[0] - a_[0]) * u, a_[1] + (b_[1] - a_[1]) * u - math.sin(u * math.pi) * 90)
    d.line([tip, (tip[0] + 150, tip[1] + 210)], fill=(120, 80, 40), width=14); d.ellipse([tip[0] - 12, tip[1] - 12, tip[0] + 12, tip[1] + 12], fill=RAD)
    glow_at(img, d, tip[0], tip[1], 70, 0.9)
    if t > cyc * 0.33: glow_at(img, d, lips[0] + 6, lips[1], 46, min(1, t / 3) * 0.8)
    labels = ['LIP', 'DIP', 'PAINT']; cur = seg
    for j, lb in enumerate(labels):
        x = 250 + j * 290; on = j == (cur + 1) % 3 if u > 0.9 else j == cur
        d.rounded_rectangle([x - 115, VY0 + 10, x + 115, VY0 + 100], 24, fill=RED if on else mix(BG0, INK, 0.4))
        text_c(d, (x, VY0 + 55), lb, font('anton', 60), CREAM)
        if j < 2: text_c(d, (x + 145, VY0 + 55), '>', font('anton', 60), GOLD)

def rg_smile(d, t, dur, sc, img):
    cx, cy = W / 2, VY0 + 330; k = ease((t - 0.3) / 1.2)
    d.ellipse([cx - 360, cy - 300, cx + 360, cy + 330], fill=mix(BG0, SIL, 0.6))
    d.chord([cx - 250, cy - 120, cx + 250, cy + 220], 0, 180, fill=(120, 30, 40)) if hasattr(d, 'chord') else d.pieslice([cx - 250, cy - 120, cx + 250, cy + 220], 0, 180, fill=(120, 30, 40))
    for i in range(8):
        x = cx - 210 + i * 60; h = 70 - abs(i - 3.5) * 8
        d.rounded_rectangle([x - 26, cy + 50, x + 26, cy + 50 + h], 10, fill=mix((240, 236, 220), RAD, k))
        if k > 0: glow_at(img, d, x, cy + 80, 70, 0.45 * k)
    d.polygon([(cx - 260, cy + 50), (cx, cy + 20), (cx + 260, cy + 50), (cx + 200, cy + 40), (cx, cy + 36), (cx - 200, cy + 40)], fill=(170, 60, 70))
    for i in range(5):                                                   # glowing fingernails
        x = 140 + i * 90; y = VY1 - 40 - abs(i - 2) * 30
        d.rounded_rectangle([x - 30, y - 120, x + 30, y + 60], 26, fill=mix(BG0, SIL, 0.5)); d.rounded_rectangle([x - 20, y - 112, x + 20, y - 60], 14, fill=mix((230, 200, 190), RAD, k))
        if k > 0: glow_at(img, d, x, y - 86, 50, 0.5 * k)

def jawbone(d, x, y, s, col):
    P = lambda u, v: (x + u * s, y + v * s)
    pts = [(-300, -40), (-260, -60), (-120, -30), (120, -30), (230, -70), (260, -200), (300, -230), (320, -190), (300, -60), (280, 40), (180, 80), (-200, 80), (-300, 40)]
    d.polygon([P(*q) for q in pts], fill=col, outline=shade(col, 0.7), width=6)

def rg_bone(d, t, dur, sc, img):
    cx, cy = W / 2, VY0 + 430; mode = sc.get('mode', 'absorb')
    bone = (232, 224, 200); k = ease(t / max(dur * 0.8, 1.5))
    jawbone(d, cx, cy, 1.25, mix(bone, RAD, 0.35 * k if mode == 'absorb' else 0.4))
    rng = random.Random(2)
    for i in range(9):
        x = cx - 330 + i * 70; drop = 0
        if mode == 'decay':
            st = 0.4 + rng.random() * 1.4; drop = max(0, t - st) ** 2 * 900
            if drop > 700: continue
        d.rounded_rectangle([x - 26, cy - 110 + drop, x + 26, cy - 30 + drop], 12, fill=(244, 240, 228))
    if mode == 'absorb':
        for i in range(40):
            st = i * 0.05; u = ease((t - st) / 1.0)
            if u <= 0: continue
            a = rng.uniform(0, 2 * math.pi); r0 = rng.uniform(380, 520)
            tx, ty = cx + rng.uniform(-300, 300), cy + rng.uniform(-10, 60)
            x, y = tx + math.cos(a) * r0 * (1 - u), ty + math.sin(a) * r0 * (1 - u) * 0.6
            glow_at(img, d, x, y, 26, 0.9 * (1 - 0.6 * u))
        lbl = 'BODY MISTAKES RADIUM FOR CALCIUM'
    else:
        glow_at(img, d, cx + 50, cy + 20, 360, 0.35 + 0.15 * math.sin(t * 5))
        lbl = '"RADIUM JAW"'
    p = back((t - 0.6) / 0.35)
    if p > 0.02:
        d.rounded_rectangle([W / 2 - 440 * p, VY0 - 30, W / 2 + 440 * p, VY0 + 60], 24, fill=RED)
        if p > 0.8: text_c(d, (W / 2, VY0 + 15), lbl, font('anton', 50), CREAM)

def rg_grave(d, t, dur, sc, img):
    gy = VY1 - 30; cx = W / 2
    d.rectangle([40, gy, W - 40, gy + 80], fill=mix(BG1, (60, 80, 40), 0.5))
    if sc.get('mode', 'grave') == 'grave':
        d.rounded_rectangle([cx - 230, gy - 440, cx + 230, gy], 200, fill=(150, 146, 140)); d.rounded_rectangle([cx - 210, gy - 420, cx + 210, gy], 190, fill=(176, 172, 164))
        text_c(d, (cx, gy - 290), 'MOLLIE', font('anton', 80), INK); text_c(d, (cx, gy - 200), 'MAGGIA', font('anton', 80), INK); text_c(d, (cx, gy - 110), '1922', font('anton', 64), INK)
        p = back((t - 1.0) / 0.3)
        if p > 0.02:
            text_c(d, (cx, VY0 + 100), 'CAUSE: "SYPHILIS"', font('anton', 76 * p), RED, stroke=6)
            if t > 1.8: d.line([(cx - 320, VY0 + 110), (cx + 320, VY0 + 90)], fill=CREAM, width=12)
    else:                                                                      # 1927: her bones fog a photographic plate
        d.rectangle([cx - 330, VY0 + 40, cx + 330, VY0 + 520], fill=(30, 30, 34))
        k = ease((t - 0.4) / 2.0)
        bone_pts = [(cx - 230, VY0 + 300), (cx + 230, VY0 + 300)]
        d.line(bone_pts, fill=mix((40, 40, 44), (245, 255, 245), k), width=60)
        for ex in (-230, 230):
            for dy in (-34, 34): d.ellipse([cx + ex - 50, VY0 + 300 + dy - 46, cx + ex + 50, VY0 + 300 + dy + 46], fill=mix((40, 40, 44), (245, 255, 245), k))
        glow_at(img, d, cx, VY0 + 300, 360, 0.5 * k)
        p = back((t - 0.3) / 0.3)
        if p > 0.02:
            d.rounded_rectangle([cx - 330 * p, VY0 - 40, cx + 330 * p, VY0 + 30], 24, fill=INK)
            if p > 0.8: text_c(d, (cx, VY0 - 5), '1927 · PHOTO FILM TEST', font('anton', 48), GOLD)
        if k > 0.8: text_c(d, (cx, VY0 + 610), 'RADIOACTIVE', font('anton', 110), RAD, stroke=6)

def rg_win(d, t, dur, sc, img):
    cx = W / 2; hit = 0.6; a = -0.9 * (1 - ease(t / hit)) if t < hit else 0.08 * math.sin((t - hit) * 30) * math.exp(-(t - hit) * 6)
    bx, by = cx + 260, VY1 - 110
    d.rounded_rectangle([cx - 260, VY1 - 60, cx + 40, VY1 - 10], 16, fill=(110, 70, 40)); d.rounded_rectangle([cx - 220, VY1 - 80, cx, VY1 - 55], 10, fill=(130, 86, 50))
    hx, hy = bx + math.cos(a + math.pi) * 300, by + math.sin(a + math.pi) * 300 - 60
    d.line([(bx, by), (hx, hy)], fill=(140, 90, 50), width=24)
    d.polygon([(hx + math.cos(a + math.pi / 2) * 90 - math.cos(a) * 60, hy + math.sin(a + math.pi / 2) * 90 - math.sin(a) * 60),
               (hx + math.cos(a + math.pi / 2) * 90 + math.cos(a) * 60, hy + math.sin(a + math.pi / 2) * 90 + math.sin(a) * 60),
               (hx - math.cos(a + math.pi / 2) * 90 + math.cos(a) * 60, hy - math.sin(a + math.pi / 2) * 90 + math.sin(a) * 60),
               (hx - math.cos(a + math.pi / 2) * 90 - math.cos(a) * 60, hy - math.sin(a + math.pi / 2) * 90 - math.sin(a) * 60)], fill=(120, 76, 40))
    lines = sc.get('lines', [])
    for i, ln in enumerate(lines):
        p = back((t - hit - 0.1 - i * 0.35) / 0.3)
        if p > 0.02: text_c(d, (cx, VY0 + 60 + i * 105), ln, font('anton', (96 if i == 0 else 70) * p), GOLD if i == 0 else CREAM, stroke=6)

def rg_laws(d, t, dur, sc, img):
    cx, cy = W / 2, VY0 + 260; p = back(t / 0.5) * 0.85
    sh = [(cx, cy - 300 * p), (cx + 250 * p, cy - 210 * p), (cx + 230 * p, cy + 80 * p), (cx, cy + 300 * p), (cx - 230 * p, cy + 80 * p), (cx - 250 * p, cy - 210 * p)]
    d.polygon(sh, fill=(52, 110, 70)); d.polygon([(x * 0.86 + cx * 0.14, y * 0.86 + cy * 0.14) for x, y in sh], outline=CREAM, width=8)
    if p > 0.68:
        q = ease((t - 0.5) / 0.4); d.line([(cx - 110, cy), (cx - 30, cy + 90 * q)], fill=CREAM, width=34)
        if q >= 1: d.line([(cx - 30, cy + 90), (cx + 130, cy - 110 * ease((t - 0.9) / 0.4))], fill=CREAM, width=34)
    for i, ln in enumerate(sc.get('lines', [])):
        q = back((t - 1.0 - i * 0.3) / 0.3)
        if q > 0.02: text_c(d, (cx, VY1 - 120 + i * 80), ln, font('anton', 66 * q), CREAM, stroke=5)

# ----- the Unkillable Soldier (Adrian Carton de Wiart) -----
def pill(d, cx, cy, txt, p, size=52, fill=None, col=None):
    if p <= 0.02: return
    f = font('anton', size); w = d.textlength(txt, font=f) / 2 + 40
    d.rounded_rectangle([cx - w * p, cy - size * 0.85, cx + w * p, cy + size * 0.85], int(size * 0.5), fill=fill or RED)
    if p > 0.8: text_c(d, (cx, cy), txt, f, col or CREAM)

def cw_body(d, t, dur, sc, img):
    cx, gy = W / 2, VY1 + 40
    soldier(d, cx, gy, 1.55, f=1, col=mix(SIL, BG1, 0.25), rifle=False, pack=False)
    Y = lambda v: gy - v * 1.55
    wounds = [('FACE', cx + 30, Y(345), 1), ('SKULL', cx - 10, Y(372), -1), ('EAR', cx - 32, Y(340), -1), ('STOMACH', cx + 10, Y(200), 1),
              ('HIP', cx - 30, Y(150), -1), ('LEG', cx + 34, Y(95), 1), ('ANKLE', cx - 30, Y(14), -1)]
    n = 0
    for i, (lab, x, y, side) in enumerate(wounds):
        st = 0.25 + i * 0.42; k = back((t - st) / 0.25)
        if k <= 0.02: continue
        n += 1; r = max(6, 22 * k + 8 * math.sin(t * 8 + i))
        d.ellipse([x - r - 14, y - r - 14, x + r + 14, y + r + 14], fill=mix(RED, BG0, 0.55)); d.ellipse([x - r, y - r, x + r, y + r], fill=RED)
        lx = x + side * 190; d.line([(x + side * 24, y), (lx - side * 10, y)], fill=CREAM, width=4)
        text_c(d, (lx + side * 70, y), lab, font('anton', 50 * min(k, 1)), CREAM, stroke=5)
    text_c(d, (cx, VY0 + 40), f'GUNSHOT WOUNDS: {n}', font('anton', 84), GOLD, stroke=6)

HAND = dict(palm=[(-120, -10), (120, -10), (140, 150), (90, 260), (-90, 260), (-140, 150)],
            fingers=[(-95, -180, 52), (-32, -230, 54), (32, -220, 54), (92, -170, 50)], thumb=[(140, 140), (250, 40), (285, 70), (180, 220)])
def cw_hand(d, t, dur, sc, img):
    cx, cy = W / 2, VY0 + 330; s_ = 1.05; skin = (214, 170, 136)
    P = lambda u, v: (cx + u * s_, cy + v * s_)
    d.polygon([P(*q) for q in HAND['palm']], fill=skin); d.polygon([P(*q) for q in HAND['thumb']], fill=skin)
    d.rectangle([P(-140, 250)[0], P(-140, 250)[1], P(140, 400)[0], P(140, 400)[1]], fill=(110, 96, 70))       # cuff
    pull = ease((t - 1.6) / 0.5)
    for i, (x, top, w) in enumerate(HAND['fingers']):
        if i >= 2:                                                               # the two shattered fingers
            jitter = math.sin(t * 40) * 6 if 0.8 < t < 1.6 else 0
            off = pull * 420; a_ = 1 - pull
            if a_ <= 0.02: continue
            col = mix(mix(skin, RED, 0.55), BG0, pull)
            d.rounded_rectangle([P(x - w / 2, top)[0] + jitter, P(x, top)[1] - off, P(x + w / 2, 0)[0] + jitter, P(x, 0)[1] - off], int(w * 0.45 * s_), fill=col)
        else:
            d.rounded_rectangle([P(x - w / 2, top)[0], P(x, top)[1], P(x + w / 2, 0)[0], P(x, 0)[1]], int(w * 0.45 * s_), fill=skin)
    if pull > 0:
        for j in range(3): d.ellipse([P(40 + j * 40, -20)[0] - 12, P(0, -20)[1] - 8, P(40 + j * 40, -20)[0] + 12, P(0, -20)[1] + 14], fill=(150, 30, 30))
    pill(d, W / 2, VY0 - 10, 'DOCTOR: "NO."', back((t - 0.3) / 0.3), 56, fill=INK, col=CREAM)
    pill(d, W / 2, VY1 - 20, 'SO HE DID IT HIMSELF', back((t - 1.9) / 0.3), 56)

def victoria_cross(d, cx, cy, r, spin):
    bronze, dark = (176, 128, 70), (110, 76, 40)
    sx = max(0.05, abs(math.cos(spin)))
    X = lambda u: cx + u * sx
    d.rectangle([X(-60), cy - r - 170, X(60), cy - r - 60], fill=(150, 20, 40)); d.rectangle([X(-60), cy - r - 170, X(60), cy - r - 152], fill=(120, 14, 30))
    d.polygon([(X(-60), cy - r - 60), (X(60), cy - r - 60), (X(0), cy - r + 10)], fill=bronze)
    arm = [(-0.32, -1), (0.32, -1), (0.16, -0.18), (1, -0.32), (1, 0.32), (0.16, 0.18), (0.32, 1), (-0.32, 1), (-0.16, 0.18), (-1, 0.32), (-1, -0.32), (-0.16, -0.18)]
    d.polygon([(X(u * r), cy + v * r) for u, v in arm], fill=bronze, outline=dark, width=6)
    d.ellipse([X(-r * 0.36), cy - r * 0.36, X(r * 0.36), cy + r * 0.36], fill=mix(bronze, dark, 0.3))
    if sx > 0.5:
        crown(d, cx, cy - r * 0.08, 0.32 * sx, 0)
        d.rounded_rectangle([X(-r * 0.62), cy + r * 0.42, X(r * 0.62), cy + r * 0.66], 12, fill=mix(bronze, dark, 0.15))
        text_c(d, (cx, cy + r * 0.54), 'FOR VALOUR', font('anton', int(r * 0.16 * sx)), (60, 36, 14))

def cw_vc(d, t, dur, sc, img):
    spin = (1 - ease(t / 1.2)) * 6.0
    victoria_cross(d, W / 2, VY0 + 430 - 60 * (1 - ease(t / 0.8)), 210, spin)
    sparkles(d, t, 30)
    pill(d, W / 2, VY0 + 20, 'VICTORIA CROSS · 1916', back((t - 1.0) / 0.35), 60)

def cw_swim(d, t, dur, sc, img):
    wl = VY0 + 360; shore = W - 170
    d.polygon([(shore, wl + 20), (W - 40, wl - 60), (W - 40, VY1 + 80), (shore - 90, VY1 + 80)], fill=(196, 168, 112))
    d.polygon([(110, wl + 10), (180, wl - 160), (230, wl - 150), (210, wl + 10)], fill=STEEL); d.polygon([(150, wl - 60), (60, wl - 30), (70, wl - 10), (160, wl - 20)], fill=shade(STEEL, 0.8))
    puff_cloud(d, 170, wl - 220, t, n=8, spread=120, col=(90, 86, 84))
    k = ease((t - 0.3) / 2.4); x = 260 + (shore - 300) * k
    for j in range(0, int((x - 260) / 30)): d.line([(260 + j * 30, wl + 30), (275 + j * 30, wl + 30)], fill=CREAM, width=5)
    stroke_ = math.sin(t * 9)
    d.ellipse([x - 40, wl - 50, x + 40, wl + 26], fill=SIL)
    d.line([(x, wl + 4), (x + 95 * math.cos(stroke_), wl - 80 * abs(math.sin(stroke_)))], fill=SIL, width=24)
    water(d, wl, t)
    pill(d, W / 2 - 60, VY0 + 40, 'SWAM ~1 MILE TO SHORE', back((t - 0.5) / 0.35), 54, fill=INK, col=GOLD)
    if t > 2.6:
        for i in range(3): soldier(d, shore + 30 + i * 60, wl - 30, 0.42, f=-1, col=(70, 80, 60))
        q = back((t - 2.7) / 0.3)
        if q > 0.02: d.text((W / 2, wl - 230), 'CAPTURED', font=font('anton', int(150 * q)), fill=RED, anchor='mm', stroke_width=7, stroke_fill=INK)

def castle(d, cx, base, s):
    c = mix(SIL, BG1, 0.3)
    d.rectangle([cx - 220 * s, base - 200 * s, cx + 220 * s, base], fill=c)
    for tx in (-220, 150):
        d.rectangle([cx + tx * s, base - 330 * s, cx + (tx + 70) * s, base], fill=c)
        for j in range(3): d.rectangle([cx + (tx + j * 25) * s, base - 355 * s, cx + (tx + j * 25 + 15) * s, base - 330 * s], fill=c)
    for j in range(12): d.rectangle([cx + (-220 + j * 38) * s, base - 222 * s, cx + (-220 + j * 38 + 22) * s, base - 200 * s], fill=c)
    for j in range(4): d.rounded_rectangle([cx + (-120 + j * 70) * s, base - 140 * s, cx + (-95 + j * 70) * s, base - 90 * s], 10, fill=(240, 210, 120))

def cw_tunnel(d, t, dur, sc, img):
    gy = VY0 + 300; cx = 330
    d.rectangle([40, gy, W - 40, VY1 + 80], fill=(98, 72, 48))
    for j in range(8): d.line([(40, gy + 40 + j * 70), (W - 40, gy + 50 + j * 70)], fill=(88, 64, 42), width=3)
    castle(d, cx, gy, 0.8)
    d.rectangle([W - 260, gy - 110, W - 230, gy], fill=(150, 140, 120))                                         # the outer wall
    k = ease((t - 0.2) / 2.2)
    path = [(cx, gy), (cx, gy + 200), (cx + 200, gy + 260), (W - 300, gy + 240), (W - 170, gy + 160), (W - 150, gy)]
    seg = list(zip(path, path[1:])); L = [math.dist(a, b) for a, b in seg]; tot = sum(L) * k; acc = 0; pts = [path[0]]
    for (a, b), l in zip(seg, L):
        if acc + l <= tot: pts.append(b); acc += l
        else: u = (tot - acc) / l; pts.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)); break
    if len(pts) > 1: d.line(pts, fill=(30, 22, 16), width=46, joint='curve')
    hx, hy = pts[-1]
    if k < 1: d.ellipse([hx - 18, hy - 18, hx + 18, hy + 18], fill=(255, 220, 140))
    month = max(1, min(7, int(k * 7) + 1))
    text_c(d, (W / 2 + 120, VY0 - 10), f'MONTH {month} OF 7', font('anton', 76), GOLD, stroke=6)
    if k >= 1:
        q = ease((t - 2.5) / 0.8); person(d, W - 150 + q * 60, gy - 30, 1.6, SIL)
        pill(d, W / 2 + 120, VY0 + 90, 'FREE FOR 8 DAYS', back((t - 2.6) / 0.3), 56)

def pig_war_visual(d, kind, t, dur, sc, img=None):
    cx, ground = W / 2, VY1 - 40
    if kind == 'pig_pw_garden':
        potato_patch(d, ground, t, eaten=ease((t - 1.6) / 1.5))
        k = ease(t / 1.6); px = -280 + (cx - 60 + 280) * k
        bob = abs(math.sin(t * 9)) * 8 if k < 1 else 0
        eat = (k >= 1) * (4 + 6 * math.sin(t * 12))
        put_sprite(img, d, pw_sprite('assets/pigwar/pig_sprite.png', 0.35), px, ground - 10 - bob + eat, 560, rot=-eat * 0.4)
        farmer(d, W - 120, ground - 60, 1.0, t)
        p = back((t - 1.2) / 0.35)
        if p > 0.02:
            bx, by = W - 270, VY0 - 10
            d.rounded_rectangle([bx - 120 * p, by - 64 * p, bx + 120 * p, by + 64 * p], 30, fill=CREAM)
            d.polygon([(bx + 40 * p, by + 50 * p), (bx + 90 * p, by + 50 * p), (bx + 120 * p, by + 130 * p)], fill=CREAM)
            if p > 0.8: text_c(d, (bx, by), 'HEY!', font('anton', 84), RED)
    elif kind == 'pig_pw_price':
        for i, (lab, sub_, col, x) in enumerate((('$10', 'OFFERED', (60, 150, 80), 300), ('$100', 'DEMANDED', RED, 780))):
            p = back((t - 0.3 - i * 1.0) / 0.4)
            if p <= 0.02: continue
            sw = math.sin(t * 2.5 + i) * 0.06; w, h = 190 * p, 270 * p; cy = VY0 + 260
            R = lambda pts, ox=0, oy=0: [(x + ox + px_ * math.cos(sw) - py_ * math.sin(sw), cy + oy + px_ * math.sin(sw) + py_ * math.cos(sw)) for px_, py_ in pts]
            shape = [(-w, -h + 70 * p), (0, -h), (w, -h + 70 * p), (w, h), (-w, h)]
            d.polygon(R(shape, 14, 18), fill=mix(BG0, INK, 0.5))
            d.polygon(R(shape), fill=(238, 226, 196)); d.polygon(R([(-w + 12, -h + 76 * p), (0, -h + 12), (w - 12, -h + 76 * p), (w - 12, h - 12), (-w + 12, h - 12)]), outline=col, width=5)
            d.ellipse([x - 22, cy - h + 50 * p, x + 22, cy - h + 94 * p], fill=BG0)
            d.line([(x, cy - h + 72 * p), (x - 40, VY0 - 140)], fill=CREAM, width=4)
            if p > 0.8:
                text_c(d, (x, cy + 10), lab, font('anton', 150), col); text_c(d, (x, cy + 180), sub_, font('anton', 50), INK)
        if t > 1.5:
            q = back((t - 1.5) / 0.4)
            if q > 0.02: text_c(d, (cx, ground - 20), 'FOR ONE PIG', font('anton', 90 * q), GOLD, stroke=6)
    elif kind == 'pig_pw_halo':
        sparkles(d, t, 30)
        for r_ in range(4):
            rr = 260 + r_ * 90 + (t * 60) % 90
            d.ellipse([cx - rr, VY0 + 330 - rr * 0.6, cx + rr, VY0 + 330 + rr * 0.6], outline=mix(BG1, GOLD, 0.35 - r_ * 0.07), width=4)
        fy = VY0 + 560 - 20 * math.sin(t * 2.4) - 60 * ease(t / 1.2)
        hy = fy - 330
        for sg in (-1, 1):
            flap = math.sin(t * 7) * 30
            d.polygon([(cx - 60, fy - 200), (cx - 60 + sg * 330, fy - 330 + flap), (cx - 60 + sg * 290, fy - 230 + flap * 0.4), (cx - 60 + sg * 240, fy - 170)], fill=mix(CREAM, GOLD, 0.15))
        put_sprite(img, d, pw_sprite('assets/pigwar/pig_sprite.png', 0.35), cx, fy, 600, shadow=False)
        d.ellipse([cx + 90, hy - 22, cx + 290, hy + 22], outline=GOLD, width=12)
        p = back((t - 0.5) / 0.4)
        if p > 0.02:
            d.rounded_rectangle([cx - 340 * p, VY0 + 10, cx + 340 * p, VY0 + 120], 34, fill=RED)
            if p > 0.8: text_c(d, (cx, VY0 + 65), 'CASUALTIES: 1 PIG', font('anton', 66), CREAM)
    else:
        pig_war_visual_v1(d, kind, t, dur, sc)

def pig_war_visual_v1(d, kind, t, dur, sc):
    cx, ground = W / 2, VY1 - 40
    if kind == 'pig_hook':
        flag(d, 110, VY0 + 40, 1.0, 'us', t); flag(d, W - 290, VY0 + 40, 1.0, 'uk', t)
        soldier(d, 250, ground, 0.85, f=1, col=(40, 52, 96)); soldier(d, W - 250, ground, 0.85, f=-1, col=(150, 36, 32))
        pig(d, cx - 60, ground, 1.15 + 0.03 * math.sin(t * 3), t, walk=0)
        p = back((t - 0.4) / 0.4)
        if p > 0.02: text_c(d, (cx, VY0 + 200), '1859', font('anton', 170 * p), GOLD, stroke=7)
    elif kind == 'pig_map':
        sj_map(d, t, sc)
    elif kind == 'pig_garden':
        potato_rows(d, ground, t, gone=ease((t - 0.8) / 2.0))
        k = ease(t / 1.2); px = -200 + (cx + 40 + 200) * k
        pig(d, px - 160, ground - 120, 0.9, t, walk=t if k < 1 else 0, eat=1.0 if k >= 1 else 0)
        person(d, W - 170, ground - 40, 3.4, SIL)
        p = back((t - 0.6) / 0.35)
        if p > 0.02:
            bx, by = W - 230, VY0 + 120
            d.rounded_rectangle([bx - 110 * p, by - 70 * p, bx + 110 * p, by + 70 * p], 30, fill=CREAM)
            if p > 0.8: text_c(d, (bx, by), 'HEY!', font('anton', 80), RED)
        d2 = back((t - 1.0) / 0.4)
        if d2 > 0.02: text_c(d, (330, VY0 + 110), 'MY POTATOES', font('anton', 62 * d2), GOLD, stroke=5)
    elif kind == 'pig_shot':
        potato_rows(d, ground, t, gone=1.0)
        hit = 0.9; dead = 1.0 if t > hit else 0.0
        pig(d, cx - 150, ground - 120, 0.9, t, dead=dead)
        x = W - 170; person(d, x, ground - 30, 2.6, SIL)
        d.line([(x - 30, ground - 150), (x - 210, ground - 190)], fill=SIL, width=16)
        if hit <= t < hit + 0.5:
            q = (t - hit) / 0.5; r = 60 + 120 * q
            pts = [(x - 230 + math.cos(a) * r * (1 if i % 2 else 0.5), ground - 195 + math.sin(a) * r * (1 if i % 2 else 0.5)) for i, a in enumerate([j * math.pi / 8 for j in range(16)])]
            d.polygon(pts, fill=(255, 220, 120))
        if t > hit:
            p = back((t - hit) / 0.3); text_c(d, (cx + 60, VY0 + 160), 'BANG!', font('anton', 190 * p), RED, stroke=8)
        if t > hit + 0.6:
            p = back((t - hit - 0.6) / 0.35)
            d.rounded_rectangle([cx - 150 - 250 * p, VY0 + 300, cx - 150 + 250 * p, VY0 + 380], 24, fill=INK)
            if p > 0.8: text_c(d, (cx - 150, VY0 + 340), "A BRITISH PIG", font('anton', 52), GOLD)
    elif kind == 'pig_price':
        for i, (lab, sub_, col, x) in enumerate((('$10', 'OFFERED', (60, 150, 80), 330), ('$100', 'DEMANDED', RED, 750))):
            p = back((t - 0.3 - i * 1.0) / 0.4)
            if p <= 0.02: continue
            sw = math.sin(t * 2.5 + i) * 0.06
            w, h = 190 * p, 280 * p; cy = VY0 + 340
            pts = [(-w, -h + 70 * p), (0, -h), (w, -h + 70 * p), (w, h), (-w, h)]
            pts = [(x + px * math.cos(sw) - py * math.sin(sw), cy + px * math.sin(sw) + py * math.cos(sw)) for px, py in pts]
            d.polygon(pts, fill=CREAM); d.ellipse([x - 22, cy - h + 50 * p, x + 22, cy - h + 94 * p], fill=BG0)
            if p > 0.8:
                text_c(d, (x, cy + 10), lab, font('anton', 150), col); text_c(d, (x, cy + 180), sub_, font('anton', 50), INK)
        if t > 1.4: pig(d, cx, ground, 0.45, t, dead=1.0)
    elif kind == 'pig_troops':
        n = sc.get('n', 461); k = ease((t - 0.2) / max(dur * 0.8, 1.5))
        flag(d, 90, VY0 + 40, 0.8, 'us', t)
        for r in range(3):
            for i in range(9):
                j = r * 9 + i
                if j / 27 > k + 0.02: continue
                soldier(d, 160 + i * 105 + r * 30, ground - 150 + r * 75, 0.55 - r * 0.06 * -1, f=1, col=mix((40, 52, 96), BG0, r * 0.25))
        text_c(d, (cx + 160, VY0 + 160), f'{int(round(n * k))}', font('anton', 200), GOLD, stroke=8)
        text_c(d, (cx + 160, VY0 + 290), 'US SOLDIERS', font('anton', 60), CREAM, stroke=4)
    elif kind == 'pig_fleet':
        wl = ground - 120
        for i in range(5):
            p = ease((t - i * 0.25) / 0.6)
            if p <= 0: continue
            x = -300 + (180 + i * 200 + 300) * p
            warship(d, x + math.sin(t * 0.7 + i) * 10, wl - (i % 2) * 70, 0.32 + 0.05 * (i % 2))
        water(d, wl, t)
        flag(d, W - 260, VY0 + 30, 0.8, 'uk', t)
        q = back((t - 1.2) / 0.4)
        if q > 0.02:
            text_c(d, (cx - 80, VY0 + 120), '5 WARSHIPS', font('anton', 110 * q), GOLD, stroke=7)
            if q > 0.8: text_c(d, (cx - 80, VY0 + 240), '2,140 MEN · 70 GUNS', font('anton', 60), CREAM, stroke=4)
    elif kind == 'pig_standoff':
        for i in range(3):
            soldier(d, 120 + i * 130, ground, 0.7, pose='aim' if False else 'stand', f=1, col=(40, 52, 96))
            soldier(d, W - 120 - i * 130, ground, 0.7, f=-1, col=(150, 36, 32))
        for i in range(3):
            d.line([(170 + i * 130, ground - 175), (300 + i * 130, ground - 185)], fill=(40, 52, 96), width=10)
            d.line([(W - 170 - i * 130, ground - 175), (W - 300 - i * 130, ground - 185)], fill=(150, 36, 32), width=10)
        clock_face(d, cx, VY0 + 250, 150, 11, 50 + 9 * ease(t / max(dur, 1.5)))
        if int(t * 4) % 2 == 0: text_c(d, (cx, ground - 140), '!', font('anton', 160), RED, stroke=6)
    elif kind == 'pig_admiral':
        x = 260; soldier(d, x, ground, 1.1, f=1, rifle=False, pack=False, col=(40, 52, 110))
        hy = ground - 342 * 1.1
        d.polygon([(x - 90, hy - 30), (x + 90, hy - 30), (x + 50, hy - 80), (x - 50, hy - 80)], fill=INK)                 # bicorne hat
        for i in range(3): d.ellipse([x - 20, ground - 300 + i * 40, x - 8, ground - 288 + i * 40], fill=GOLD)
        p = back((t - 0.3) / 0.4)
        if p > 0.02:
            bx, by = 690, VY0 + 260
            d.rounded_rectangle([bx - 300 * p, by - 170 * p, bx + 300 * p, by + 170 * p], 50, fill=CREAM)
            d.polygon([(bx - 230 * p, by + 120 * p), (bx - 120 * p, by + 150 * p), (x + 140, by + 300)], fill=CREAM)
            if p > 0.8:
                text_c(d, (bx, by - 70), 'NO WAR', font('anton', 100), RED)
                text_c(d, (bx, by + 60), 'OVER A PIG.', font('anton', 84), INK)
        pig(d, W - 200, ground, 0.6, t)
    elif kind == 'pig_camps':
        d.rectangle([60, ground - 60, W - 60, ground + 20], fill=(110, 130, 70))
        for x, col, nat in ((230, (40, 52, 110), 'us'), (W - 230, (150, 36, 32), 'uk')):
            d.polygon([(x - 150, ground - 30), (x + 150, ground - 30), (x, ground - 260)], fill=mix(CREAM, col, 0.15)); d.polygon([(x - 30, ground - 30), (x + 30, ground - 30), (x, ground - 130)], fill=INK)
            flag(d, x - 6, ground - 520, 0.7, nat, t)
        yr = 1860 + int(round(12 * ease((t - 0.3) / max(dur * 0.8, 1.5))))
        text_c(d, (cx, VY0 + 160), str(yr), font('anton', 200), GOLD, stroke=8)
        text_c(d, (cx, VY0 + 290), '12 YEARS. NO FIGHT.', font('anton', 60), CREAM, stroke=4)
        pig(d, cx, ground - 30, 0.4, t, walk=t)
    elif kind == 'pig_kaiser':
        crown(d, cx, VY0 + 120, 0.7, t)
        k = ease((t - 0.6) / 1.2); tilt = 0.32 * k
        px, py = cx, VY0 + 300; L = 330
        d.line([(px, py), (px, ground - 30)], fill=GOLD, width=16); d.rectangle([px - 120, ground - 40, px + 120, ground - 10], fill=GOLD)
        ax, ay = px - L * math.cos(tilt), py + L * math.sin(tilt); bx, by = px + L * math.cos(tilt), py - L * math.sin(tilt)
        d.line([(ax, ay), (bx, by)], fill=GOLD, width=14)
        for (x, y, nat) in ((ax, ay, 'us'), (bx, by, 'uk')):
            d.line([(x, y), (x - 80, y + 160)], fill=GOLD, width=5); d.line([(x, y), (x + 80, y + 160)], fill=GOLD, width=5)
            d.pieslice([x - 110, y + 100, x + 110, y + 220], 0, 180, fill=GOLD)
            flag(d, x - 50, y - 20, 0.42, nat, t)
        if k > 0.7:
            q = back((k - 0.7) / 0.3)
            d.rounded_rectangle([cx - 230 * q, VY0 + 230, cx + 230 * q, VY0 + 310], 24, fill=RED)
            if q > 0.8: text_c(d, (cx, VY0 + 270), 'ISLAND: USA', font('anton', 46), CREAM)
        text_c(d, (W - 200, VY0 + 120), '1872', font('anton', 110), GOLD, stroke=6)
    elif kind == 'pig_halo':
        sparkles(d, t, 26)
        pig(d, cx - 40, ground - 60 - 20 * math.sin(t * 2.4), 1.15, t, halo=ease(t / 0.6))
        p = back((t - 0.5) / 0.4)
        if p > 0.02:
            d.rounded_rectangle([cx - 330 * p, VY0 + 40, cx + 330 * p, VY0 + 150], 34, fill=RED)
            if p > 0.8: text_c(d, (cx, VY0 + 95), 'CASUALTIES: 1 PIG', font('anton', 66), CREAM)

# ---------- visuals (the area between y=640 and y=1330) ----------
VY0, VY1 = 640, 1330
def visual(d, kind, t, dur, img, sc=None):
    cx, ground = W / 2, VY1 - 40
    d.line([(60, ground), (W - 60, ground)], fill=LINE, width=4)
    if kind == 'standoff':
        emu(d, cx + 170, ground, 1.35, t * 0.8, face=-1)
        p = back(t / 0.5)
        text_c(d, (cx - 170, ground - 260), 'VS', font('anton', 170 * max(p, 0.01)), RED, stroke=6)
        for i in range(3):
            bullet(d, cx - 300 + i * 70, ground - 70, 1.6)
    elif kind == 'wheat':
        rng = random.Random(4)
        for i in range(34):
            x = 80 + i * 28 + rng.uniform(-6, 6); h = rng.uniform(180, 330) * ease(t / 0.8 - i * 0.01)
            sway = math.sin(t * 2.2 + i * 0.5) * 14
            d.line([(x, ground), (x + sway, ground - h)], fill=(196, 160, 80), width=5)
            for k in range(6):
                gy = ground - h + k * 16
                d.ellipse([x + sway - 8, gy - 10, x + sway + 8, gy + 10], fill=GOLD)
    elif kind in ('flock', 'run'):
        rng = random.Random(7)
        n = 26 if kind == 'flock' else 10
        speed = 210 if kind == 'flock' else 520
        for i in range(n):
            depth = rng.uniform(0.35, 1.0) if kind == 'flock' else rng.uniform(0.55, 1.0)
            yb = ground - (1 - depth) * 520
            start = rng.uniform(-W, W)
            x = (start + t * speed * depth) % (W + 400) - 200
            if kind == 'flock' and t < i * 0.08: continue
            emu(d, x, yb, 0.75 * depth, t * (1.4 if kind == 'run' else 0.9) + i * 0.37, face=1, run=kind == 'run',
                col=tuple(int(c * (0.65 + 0.35 * depth)) for c in EMU_C))
            if kind == 'run':
                for k in range(3):
                    lx = x - 130 * depth - k * 40
                    d.line([(lx, yb - (110 + k * 30) * depth), (lx - 90 * depth, yb - (110 + k * 30) * depth)], fill=(150, 130, 100), width=4)
        if kind == 'run':                                               # speedometer
            gx, gy, r = W - 190, VY0 + 150, 120
            d.arc([gx - r, gy - r, gx + r, gy + r], 150, 390, fill=CREAM, width=10)
            a = math.radians(150 + 240 * 0.8 * ease(t / 1.2))
            d.line([(gx, gy), (gx + math.cos(a) * r * 0.85, gy + math.sin(a) * r * 0.85)], fill=RED, width=10)
            d.ellipse([gx - 14, gy - 14, gx + 14, gy + 14], fill=RED)
    elif kind == 'ammo':
        cols, rows = 14, 4
        shown = int(cols * rows * ease(t / max(dur * 0.6, 0.5)))
        for i in range(shown):
            r, c = divmod(i, cols)
            bullet(d, 130 + c * 63, VY0 + 130 + r * 88, 1.3)
        gun(d, cx - 150, ground - 110, 0.75); gun(d, cx + 250, ground - 95, 0.55, col=(60, 60, 60))
    elif kind == 'jam':
        sh = math.sin(t * 60) * 10 * (t > 0.6)
        gun(d, cx - 40 + sh, VY0 + 330, 1.1)
        for i in range(12):
            bullet(d, 140 + i * 72, ground - 40, 1.0, col=GOLD if i < 11 else RED)
        if t > 0.7:
            p = back((t - 0.7) / 0.35)
            img.alpha_composite(stamp('JAMMED!', p), (int((cx - 330 + LAYOUT['vox']) * S), int((VY0 + 360 + LAYOUT['voy']) * S)))
    elif kind == 'ratio':
        k = int(10 * ease(t / 1.4))
        for i in range(k):
            bullet(d, 110 + i * 62, VY0 + 150, 1.5)
        text_c(d, (cx, VY0 + 320), '=', font('anton', 200), CREAM)
        if t > 1.2: emu(d, cx, ground, 0.7, t, face=-1)
    elif kind == 'tank':
        buildings(d, 80, ground, n=2, seed=3, scale=0.8); buildings(d, W - 330, ground, n=2, seed=6, scale=0.8)
        tank(d, cx, ground, 380, 500, level=ease(t / max(dur * 0.7, 0.5)))
    elif kind == 'crack':
        k = ease((t - 0.8) / 1.6); sh = math.sin(t * 55) * 9 * (t > 0.8)
        tank(d, cx, ground, 400, 520, level=0.95, shake=sh, crack=k)
        for i in range(int(8 * k)):                                  # leaks
            dx = cx - 170 + i * 48; dy = (t * 260 + i * 70) % 300
            d.ellipse([dx - 8, ground - 300 + dy - 12, dx + 8, ground - 300 + dy + 12], fill=LIQ)
    elif kind == 'wave':
        p = ease(t / max(dur * 0.9, 1)); front = -60 + p * 760
        buildings(d, 470, ground, n=5, seed=2, tilt=max(0, p - 0.45) * 1.2)
        wave(d, front, ground, 420, t)
    elif kind == 'speed':
        gx, gy, r = cx, VY0 + 330, 250
        d.arc([gx - r, gy - r, gx + r, gy + r], 150, 390, fill=CREAM, width=18)
        for i in range(9):
            a = math.radians(150 + 240 * i / 8)
            d.line([(gx + math.cos(a) * r * 0.82, gy + math.sin(a) * r * 0.82), (gx + math.cos(a) * r * 0.95, gy + math.sin(a) * r * 0.95)], fill=CREAM, width=8)
        a = math.radians(150 + 240 * 0.7 * back(t / 1.3))
        d.line([(gx, gy), (gx + math.cos(a) * r * 0.78, gy + math.sin(a) * r * 0.78)], fill=RED, width=18)
        d.ellipse([gx - 26, gy - 26, gx + 26, gy + 26], fill=RED)
        wave(d, (t * 700) % (W + 500) - 150, ground, 150, t, left=-400)
    elif kind == 'toll':
        n = int(21 * ease(t / max(dur * 0.6, 0.5)))
        for i in range(n):
            r, c = divmod(i, 7)
            person(d, 180 + c * 120, VY0 + 190 + r * 170, 1.5, CREAM)
        d.rectangle([60, ground - 46, W - 60, ground], fill=LIQ)
    elif kind == 'law':
        buildings(d, 90, ground, n=3, seed=8, scale=0.7)
        d.rectangle([60, ground - 30 * (1 - ease(t / max(dur, 1))), W - 60, ground], fill=LIQ)   # the mess draining away
        d.rounded_rectangle([cx + 40, VY0 + 110, cx + 420, ground - 60], 14, fill=CREAM)
        for i in range(7):
            d.line([(cx + 80, VY0 + 180 + i * 56), (cx + (380 if i % 3 else 300), VY0 + 180 + i * 56)], fill=shade(STEEL, 0.8), width=9)
        if t > 0.9:
            img.alpha_composite(stamp('SAFETY', back((t - 0.9) / 0.35)), (int((cx - 250 + LAYOUT['vox']) * S), int((VY0 + 330 + LAYOUT['voy']) * S)))
    elif kind == 'follow_wave':
        p = 1 + 0.06 * math.sin(t * 6)
        bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 250 - bh / 2, cx + bw / 2, VY0 + 250 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 250), 'FOLLOW', font('anton', 96 * p), CREAM)
        wave(d, (t * 420) % (W + 500) - 150, ground, 170, t, left=-400)
    elif kind == 'dance1':
        sparkles(d, t)
        d.ellipse([cx - 230, ground - 26, cx + 230, ground + 26], fill=mix(BG1, GOLD, 0.35))        # pool of light
        dancer(d, cx, ground, 1.65, t * 1.3, POP[0], style=1)
        notes(d, t, 120, W - 120, VY0 + 40, ground - 250, n=6)
    elif kind == 'crowd':
        sparkles(d, t, 14)
        n = (sc or {}).get('n', 30); rows = (sc or {}).get('rows', 3)
        rng = random.Random(9); per = math.ceil(n / rows)
        shown = int(n * ease(t / max(dur * 0.7, 0.6))) + 1
        k = 0
        for r in range(rows):                                       # back rows first: smaller and dimmer
            depth = (r + 1) / rows; sc_ = (2.3 / (per ** 0.62)) * (0.62 + 0.38 * depth)
            yb = ground - (rows - 1 - r) * (470 / rows)
            for c in range(per):
                if k >= min(n, shown): break
                x = 70 + (W - 140) * (c + 0.5 + (0.5 if r % 2 else 0) * 0.6) / per
                col = mix(BG1, POP[rng.randrange(len(POP))], 0.45 + 0.55 * depth)
                dancer(d, x, yb, sc_, t * rng.uniform(1.0, 1.6) + rng.random(), col, style=k)
                k += 1
    elif kind == 'fever':
        sparkles(d, t, 12)
        x0, top, bot = cx - 250, VY0 + 110, ground - 110
        d.rounded_rectangle([x0 - 34, top, x0 + 34, bot], 34, fill=CREAM)                 # thermometer
        d.ellipse([x0 - 78, bot - 60, x0 + 78, bot + 96], fill=CREAM)
        lvl = ease(t / 1.4); fy = bot - (bot - top - 60) * lvl
        d.rounded_rectangle([x0 - 15, fy, x0 + 15, bot + 10], 15, fill=RED)
        d.ellipse([x0 - 54, bot - 36, x0 + 54, bot + 72], fill=RED)
        for i in range(6):
            yy = top + 70 + i * (bot - top - 130) / 5
            d.line([(x0 + 44, yy), (x0 + 84, yy)], fill=CREAM, width=7)
        dancer(d, cx + 190, ground, 1.5, t * 1.5, POP[2], style=0)
        for i in range(3):                                                             # heat waves
            hx = cx + 60 + i * 130; ph = t * 3 + i
            pts = [(hx + math.sin(ph + j * 0.9) * 16, ground - 520 - j * 22) for j in range(6)]
            d.line(pts, fill=mix(BG1, RED, 0.8), width=8, joint='curve')
    elif kind == 'band':
        d.polygon([(90, ground), (150, ground - 120), (W - 150, ground - 120), (W - 90, ground)], fill=mix(BG1, GOLD, 0.3))   # stage
        d.rectangle([150, ground - 132, W - 150, ground - 116], fill=GOLD)
        sy = ground - 126
        dancer(d, cx - 40, sy, 1.15, t * 1.5, POP[0], style=1); dancer(d, cx + 150, sy, 1.15, t * 1.5 + 0.4, POP[1], style=2)
        dx = 255; beat = abs(math.sin(t * 7)) * 16                                      # drummer
        dancer(d, dx - 70, sy, 0.95, t * 0.6, POP[3], style=0)
        d.ellipse([dx - 10, sy - 150 + beat * 0.2, dx + 130, sy - 40], fill=CREAM); d.ellipse([dx + 4, sy - 138 + beat * 0.2, dx + 116, sy - 52], fill=RED)
        hx = W - 300                                                                    # horn player
        dancer(d, hx + 90, sy, 0.95, t * 0.6 + 0.3, POP[4], style=0)
        d.polygon([(hx + 60, sy - 196), (hx - 70, sy - 250 - beat), (hx - 70, sy - 150 + beat)], fill=GOLD)
        notes(d, t, 120, W - 120, VY0 + 20, sy - 300, n=9)
    elif kind == 'calendar':
        sparkles(d, t, 12)
        for i, mth in enumerate((sc or {}).get('months', ['JUL', 'AUG', 'SEP'])):
            p = back((t - 0.25 - i * 0.55) / 0.4)
            if p <= 0: continue
            x = cx - 330 + i * 330; yy = VY0 + 270 + (1 - p) * 80; wd, hg = 135, 160
            d.rounded_rectangle([x - wd, yy - hg, x + wd, yy + hg], 26, fill=CREAM)
            d.rounded_rectangle([x - wd, yy - hg, x + wd, yy - hg + 96], 26, fill=POP[i % len(POP)])
            d.rectangle([x - wd, yy - hg + 60, x + wd, yy - hg + 96], fill=POP[i % len(POP)])
            text_c(d, (x, yy - hg + 50), str((sc or {}).get('year', '1518')), font('inter', 40), INK)
            text_c(d, (x, yy + 50), mth, font('anton', 130), INK)
        if (sc or {}).get('snow'): snowfall(d, t, 50)
        else:
            for i in range(5):
                dancer(d, 150 + i * 195, ground, 0.62, t * 1.4 + i * 0.3, POP[i % len(POP)], style=i)
    elif kind == 'mystery':
        sparkles(d, t)
        p = 1 + 0.07 * math.sin(t * 4)
        text_c(d, (cx, VY0 + 300), '?', font('anton', 560 * p), GOLD, stroke=12)
        for i in range(6):
            a = t * 0.9 + i * math.pi / 3
            x, yy = cx + math.cos(a) * 400, VY0 + 330 + math.sin(a) * 150
            depth = 0.5 + 0.5 * math.sin(a)
            dancer(d, x, yy + 130, 0.45 + 0.2 * depth, t * 1.4 + i, mix(BG1, POP[i % len(POP)], 0.5 + 0.5 * depth), style=i)
    elif kind == 'follow_dance':
        sparkles(d, t)
        p = 1 + 0.06 * math.sin(t * 6)
        bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 170 - bh / 2, cx + bw / 2, VY0 + 170 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 170), 'FOLLOW', font('anton', 96 * p), CREAM)
        for i in range(5):
            dancer(d, 150 + i * 195, ground, 0.95, t * 1.5 + i * 0.25, POP[i % len(POP)], style=i)
    elif kind == 'volcano_quiet':
        sea(d, ground); ty = volcano(d, cx, ground, crater=(sc or {}).get('crater', False), h=(sc or {}).get('h', 500), top=(sc or {}).get('top', 0.13))
        for i in range(4):                                         # a lazy wisp of smoke
            a = (t * 0.12 + i / 4) % 1
            d.ellipse([cx - 20 + a * 90 - 16 - a * 30, ty - 30 - a * 200 - 16 - a * 30, cx - 20 + a * 90 + 16 + a * 30, ty - 30 - a * 200 + 16 + a * 30], fill=mix(ASH, BG1, a))
        for x_, s_ in ((110, 0.8), (190, 1.0), (930, 0.9)): tree(d, x_, ground, s_, bare=False)
        sparkles(d, t, 10)
    elif kind == 'erupt':
        pw = (sc or {}).get('power', 1.0); sh = math.sin(t * 50) * 7 * pw
        d.ellipse([cx - 430, ground - 70, cx + 430, ground + 60], fill=mix(BG1, FIRE, 0.35))
        sea(d, ground); ty = volcano(d, cx, ground, shake=sh, h=(sc or {}).get('h', 500))
        if (sc or {}).get('columns'):
            for dx in (-70, 0, 70): plume(d, cx + dx + sh, ty + 20, t + dx, 0.72, n=14)
        else: plume(d, cx + sh, ty + 20, t, pw)
        lava(d, cx + sh, ty, ground, 760, t); rocks(d, cx, ty, t, power=pw)
    elif kind == 'collapse':
        k = ease((t - 1.0) / 2.2); h = 500 - 170 * k
        sea(d, ground)
        for i in range(12):                                         # dotted outline of the old peak
            u = i / 11; x0 = cx - 380 + 280 * u; x1 = cx + 380 - 280 * u
            for xx in (x0, x1): d.ellipse([xx - 5, ground - 500 * u - 5, xx + 5, ground - 500 * u + 5], fill=CREAM)
        ty = volcano(d, cx, ground, h=h, top=0.13 + 0.12 * k, crater=k > 0.5)
        if k < 1: plume(d, cx, ty + 10, t, 0.5 + 0.4 * (1 - k), n=18)
        d.line([(W - 110, ground), (W - 110, ground - 500)], fill=CREAM, width=5)
        for yy in (0, 500): d.line([(W - 130, ground - yy), (W - 90, ground - yy)], fill=CREAM, width=5)
        d.line([(W - 140, ground - h), (W - 80, ground - h)], fill=GOLD, width=9)
    elif kind == 'boom':
        vx = 240; sea(d, ground); ty = volcano(d, vx, ground, w=400, h=270)
        plume(d, vx, ty + 10, t, 0.5, n=16)
        for k in range(6):
            r = (t * 300 + k * 170) % 1020
            if r < 60: continue
            d.arc([vx - r, ty - r, vx + r, ty + r], -38, 22, fill=mix(GOLD, BG1, min(1, r / 1020)), width=10)
        for i in range(3):
            person(d, 860 + i * 70, ground - 34, 1.5, POP[2 % len(POP)])
        if (t * 300) % 1020 > 560 or t > 3: text_c(d, (930, ground - 190 + math.sin(t * 9) * 6), '!?' if (sc or {}).get('ask') else '!', font('anton', 120), GOLD, stroke=6)
    elif kind == 'ash_dark':
        d.ellipse([cx - 80, VY0 + 80, cx + 80, VY0 + 240], fill=mix(BG1, FIRE, 0.35))                 # the sun, barely visible
        house(d, 150, ground, 200, 150, shade(STEEL, 0.7), shade(STEEL, 0.5), lit=False); house(d, 660, ground, 260, 180, shade(STEEL, 0.7), shade(STEEL, 0.5), lit=False)
        tree(d, 500, ground, 1.0)
        lvl = 30 + 120 * ease(t / max(dur, 1))
        pts = [(0, ground + 40)] + [(x, ground - lvl - math.sin(x * 0.012) * 26) for x in range(0, W + 1, 60)] + [(W, ground + 40)]
        d.polygon(pts, fill=ASH)
        snowfall(d, t, 110, col=shade(ASH, 1.5), dots=True)
    elif kind == 'people':
        n = (sc or {}).get('n', 40); cols = 10; shown = int(n * ease(t / max(dur * 0.6, 0.6)))
        for i in range(shown):
            r, c = divmod(i, cols)
            person(d, 100 + c * 98, VY0 + 150 + r * 150, 1.25, mix(CREAM, BG1, 0.55) if (i * 7) % 10 < (sc or {}).get('fade', 0) else CREAM)
    elif kind == 'ash_globe':
        R = 250; gy = VY0 + 345
        d.ellipse([cx - R, gy - R, cx + R, gy + R], fill=LIQ)
        for bx, by, bw, bh in ((-120, -90, 110, 80), (-60, 40, 70, 100), (60, -120, 130, 70), (110, 10, 90, 120), (20, 130, 80, 50), (-170, 40, 50, 60)):
            d.ellipse([cx + bx - bw / 2, gy + by - bh / 2, cx + bx + bw / 2, gy + by + bh / 2], fill=LEAF)
        tx_, ty_ = cx + 150, gy + 60
        d.ellipse([tx_ - 12, ty_ - 12, tx_ + 12, ty_ + 12], fill=FIRE)
        k = ease(t / max(dur * 0.85, 1)); rng = random.Random(3)
        for i in range(150):
            u = i / 150
            if u > k: break
            a = math.radians(-20) + u * 2 * math.pi + t * 0.15
            rr = R + 36 + rng.uniform(-30, 30); r = rng.uniform(22, 40)
            x, y = cx + math.cos(a) * rr * 1.08, gy + math.sin(a) * rr * 0.5 + math.cos(a) * 40
            if math.sin(a) < -0.15 and abs(math.cos(a)) < 0.92: continue                     # hidden behind the globe
            d.ellipse([x - r, y - r, x + r, y + r], fill=mix(ASH, CREAM, rng.uniform(0.1, 0.35)))
        sparkles(d, t, 8)
    elif kind == 'dim_sun':
        k = ease(t / max(dur * 0.8, 1)); sy_ = VY0 + 280; col = mix(HOT, (190, 96, 60), k)
        for i in range(12):
            a = i * math.pi / 6 + t * 0.2; r0, r1 = 190, 190 + 110 * (1 - 0.75 * k)
            d.line([(cx + math.cos(a) * r0, sy_ + math.sin(a) * r0), (cx + math.cos(a) * r1, sy_ + math.sin(a) * r1)], fill=col, width=14)
        d.ellipse([cx - 160, sy_ - 160, cx + 160, sy_ + 160], fill=col)
        for i in range(int(7 * k) + 1):                                                       # bands of haze
            yy = sy_ - 130 + i * 44; off = math.sin(t * 0.6 + i) * 60
            d.rounded_rectangle([cx - 330 + off, yy, cx + 330 + off, yy + 16], 8, fill=mix(ASH, BG1, 0.25))
        d.rectangle([0, ground - 30, W, ground + 40], fill=mix(LEAF, BG0, 0.35 + 0.4 * k))
    elif kind == 'cold':
        x0, top, bot = cx - 220, VY0 + 90, ground - 110
        d.rounded_rectangle([x0 - 34, top, x0 + 34, bot], 34, fill=CREAM); d.ellipse([x0 - 78, bot - 60, x0 + 78, bot + 96], fill=CREAM)
        lvl = 0.78 - 0.4 * ease(t / 2.4); col = mix(FIRE, (70, 160, 255), ease(t / 2.4)); fy = bot - (bot - top - 60) * lvl
        d.rounded_rectangle([x0 - 15, fy, x0 + 15, bot + 10], 15, fill=col); d.ellipse([x0 - 54, bot - 36, x0 + 54, bot + 72], fill=col)
        for i in range(6):
            yy = top + 70 + i * (bot - top - 130) / 5; d.line([(x0 + 44, yy), (x0 + 84, yy)], fill=CREAM, width=7)
        for i in range(5):
            flake(d, cx + 90 + (i % 3) * 150, VY0 + 170 + (i // 3) * 220 + math.sin(t * 2 + i) * 14, 46 + 8 * math.sin(t * 3 + i), SNOW)
    elif kind == 'snow_farm':
        k = ease(t / max(dur * 0.8, 1))
        d.rectangle([0, ground, W, ground + 40], fill=mix(LEAF, SNOW, k))
        house(d, 170, ground, 250, 190, (150, 84, 70), (92, 60, 60), snow=k); house(d, 600, ground, 190, 130, (170, 60, 52), (96, 50, 50), lit=False, snow=k)
        tree(d, 900, ground, 1.25); tree(d, 520, ground, 0.8)
        pts = [(0, ground + 40)] + [(x, ground - 34 * k - math.sin(x * 0.02) * 10 * k) for x in range(0, W + 1, 60)] + [(W, ground + 40)]
        d.polygon(pts, fill=SNOW)
        snowfall(d, t, 70)
        cal_card(d, 930, VY0 + 150, (sc or {}).get('month', 'JUN'), 1816, POP[2 % len(POP)], 0.62)
    elif kind == 'crops':
        k = ease(t / max(dur * 0.7, 1)); rng = random.Random(4)
        for i in range(34):
            x = 80 + i * 28 + rng.uniform(-6, 6); h = rng.uniform(190, 340); bend = k * rng.uniform(60, 170) * (1 if i % 2 else -1)
            col = mix(HOT, (120, 120, 128), k)
            pts = [(x, ground), (x + bend * 0.25, ground - h * 0.6), (x + bend, ground - h * (1 - 0.45 * k))]
            d.line(pts, fill=mix((196, 160, 80), (110, 110, 118), k), width=5, joint='curve')
            for j in range(5):
                gx, gy = pts[2][0] - bend * 0.12 * j, pts[2][1] + j * 15
                d.ellipse([gx - 8, gy - 10, gx + 8, gy + 10], fill=col)
        snowfall(d, t, int(40 * k) + 4)
    elif kind == 'price':
        bx0, bw, n = 200, 96, 6; hs = [80, 120, 170, 250, 350, 470]
        d.line([(bx0 - 40, VY0 + 80), (bx0 - 40, ground)], fill=CREAM, width=6)
        tops = []
        for i in range(n):
            p = ease((t - i * 0.35) / 0.5); h = hs[i] * p; x = bx0 + i * (bw + 28)
            if p <= 0: continue
            d.rounded_rectangle([x, ground - h, x + bw, ground], 10, fill=mix(HOT, FIRE, i / (n - 1)))
            tops.append((x + bw / 2, ground - h - 36))
        if len(tops) > 1:
            d.line(tops, fill=CREAM, width=9, joint='curve')
            (x1, y1), (x0_, y0_) = tops[-1], tops[-2]; a = math.atan2(y1 - y0_, x1 - x0_)
            d.polygon([(x1 + math.cos(a) * 40, y1 + math.sin(a) * 40), (x1 + math.cos(a + 2.4) * 30, y1 + math.sin(a + 2.4) * 30), (x1 + math.cos(a - 2.4) * 30, y1 + math.sin(a - 2.4) * 30)], fill=CREAM)
        text_c(d, (bx0 + 150, VY0 + 110), (sc or {}).get('label', 'PRICE'), font('anton', 90), CREAM, stroke=5)
    elif kind == 'riot':
        for i in range(7):
            x = 130 + i * 138; b = abs(math.sin(t * 5 + i * 1.3)) * 22; s_ = 1.9
            person(d, x, ground - 44 - b, s_, POP[i % len(POP)])
            if i % 2 == 0:
                d.line([(x + 30, ground - 80 - b), (x + 40, ground - 330 - b)], fill=(150, 104, 62), width=9)
                d.rounded_rectangle([x - 40, ground - 420 - b, x + 120, ground - 320 - b], 10, fill=CREAM)
                text_c(d, (x + 40, ground - 370 - b), 'BREAD', font('anton', 50), INK)
    elif kind == 'migrate':
        d.ellipse([W - 300, VY0 + 110, W - 140, VY0 + 270], fill=mix(HOT, (190, 96, 60), 0.7))
        for mx, mh in ((180, 190), (460, 250), (760, 170)): d.polygon([(mx - 200, ground), (mx, ground - mh), (mx + 200, ground)], fill=shade(STEEL, 0.55))
        for i in range(3):
            x = (t * 120 + i * 420) % (W + 400) - 200
            wagon(d, x, ground, 1.15, t)
    elif kind == 'rain_villa':
        for mx, mh in ((160, 300), (520, 380), (900, 280)): d.polygon([(mx - 260, ground - 30), (mx, ground - 30 - mh), (mx + 260, ground - 30)], fill=shade(STEEL, 0.5))
        d.rectangle([0, ground - 30, W, ground + 40], fill=LIQ)
        house(d, 330, ground - 30, 420, 250, (190, 170, 150), (96, 64, 64))
        for i in range(4): d.rectangle([356 + i * 96, ground - 150, 396 + i * 96, ground - 100], fill=HOT)
        tree(d, 220, ground - 30, 1.2); tree(d, 850, ground - 30, 1.0)
        fl = (t % 3.2) < 0.16 or 1.1 < (t % 3.2) < 1.2
        if fl: bolt(d, 840 + (int(t / 3.2) % 2) * -640, VY0 + 20, 1.1, SNOW)
        rain(d, t, 90)
    elif kind == 'writers':
        d.rounded_rectangle([cx - 150, VY0 + 60, cx + 150, VY0 + 300], 16, fill=mix(LIQ, BG0, 0.4))          # window
        d.line([(cx, VY0 + 60), (cx, VY0 + 300)], fill=shade(STEEL, 0.6), width=10); d.line([(cx - 150, VY0 + 180), (cx + 150, VY0 + 180)], fill=shade(STEEL, 0.6), width=10)
        rain(d, t, 16, top=VY0 + 70, bottom=VY0 + 290)
        for i in range(4):
            x = 190 + i * 235; b = math.sin(t * 2 + i) * 5
            person(d, x, ground - 190 + b, 2.3, POP[i % len(POP)])
        d.rounded_rectangle([90, ground - 150, W - 90, ground - 110], 16, fill=(132, 92, 58)); d.rectangle([150, ground - 110, 190, ground], fill=(100, 70, 46)); d.rectangle([W - 190, ground - 110, W - 150, ground], fill=(100, 70, 46))
        d.rectangle([cx - 12, ground - 230, cx + 12, ground - 150], fill=CREAM)                               # candle
        fk = 1 + 0.18 * math.sin(t * 17) * math.sin(t * 5)
        d.ellipse([cx - 20 * fk, ground - 300 * (0.94 + 0.06 * fk), cx + 20 * fk, ground - 226], fill=HOT)
        if (sc or {}).get('ghost'):
            gx, gy = 190 + 235, VY0 + 120 + math.sin(t * 2.5) * 12
            d.rounded_rectangle([gx - 110, gy - 100, gx + 110, gy + 90], 40, fill=CREAM)
            d.polygon([(gx - 30, gy + 80), (gx + 10, gy + 80), (gx - 20, gy + 130)], fill=CREAM)
            ghost(d, gx, gy, 1.35, mix(BG1, LIQ, 0.5))
    elif kind == 'lab':
        d.rounded_rectangle([cx - 330, ground - 150, cx + 330, ground - 110], 12, fill=shade(STEEL, 0.8))       # the slab
        for lx in (-280, 280): d.rectangle([cx + lx - 18, ground - 110, cx + lx + 18, ground], fill=shade(STEEL, 0.6))
        d.rounded_rectangle([cx - 290, ground - 215, cx + 250, ground - 150], 32, fill=CREAM)                  # a covered figure
        d.ellipse([cx + 200, ground - 240, cx + 290, ground - 150], fill=CREAM)
        on = (t % 1.3) < 0.5 and t > 0.8
        if on:
            bolt(d, cx + 20, VY0 + 10, 1.25)
            for i in range(10):
                a = i * 0.63 + t * 9; r = 70 + (i * 37 % 60)
                d.ellipse([cx + math.cos(a) * r * 2.2 - 8, ground - 210 + math.sin(a) * r * 0.7 - 8, cx + math.cos(a) * r * 2.2 + 8, ground - 210 + math.sin(a) * r * 0.7 + 8], fill=HOT)
        sparkles(d, t, 8)
    elif kind == 'book':
        p = back(t / 0.5); bob = math.sin(t * 1.6) * 10; bw, bh = 330 * p, 460 * p; y = VY0 + 345 + bob
        if p > 0.05:
            d.rounded_rectangle([cx - bw / 2 + 26, y - bh / 2 + 22, cx + bw / 2 + 26, y + bh / 2 + 22], 14, fill=CREAM)
            cov = tuple((sc or {}).get('cover', [120, 28, 44]))
            d.rounded_rectangle([cx - bw / 2, y - bh / 2, cx + bw / 2, y + bh / 2], 14, fill=cov)
            if bw > 120: d.rounded_rectangle([cx - bw / 2 + 22, y - bh / 2 + 22, cx + bw / 2 - 22, y + bh / 2 - 22], 8, outline=HOT, width=5)
            title = (sc or {}).get('title', 'BOOK'); words_ = title.split()
            fs = min(86, 500 / max(len(w_) for w_ in words_)) * p
            for i, w_ in enumerate(words_):
                text_c(d, (cx, y - 70 + (i - (len(words_) - 1) / 2) * fs * 1.15), w_, font('anton', fs), HOT)
            text_c(d, (cx, y + bh / 2 - 80), str((sc or {}).get('year', '')), font('inter', 44 * p), CREAM)
        if t > 0.7 and (t % 2.4) < 0.3: bolt(d, cx + 330, VY0 + 60, 0.9)
        sparkles(d, t, 14)
    elif kind == 'bats':
        d.ellipse([W - 400, VY0 + 60, W - 140, VY0 + 320], fill=CREAM); d.ellipse([W - 330, VY0 + 110, W - 280, VY0 + 160], fill=shade(CREAM, 0.88)); d.ellipse([W - 250, VY0 + 210, W - 190, VY0 + 270], fill=shade(CREAM, 0.88))
        d.polygon([(0, ground + 40), (0, ground - 120), (80, ground - 120), (80, ground - 300), (120, ground - 380), (160, ground - 300), (160, ground - 160), (260, ground - 160),
                   (260, ground - 240), (300, ground - 300), (340, ground - 240), (340, ground - 60), (W, ground - 20), (W, ground + 40)], fill=shade(STEEL, 0.42))
        d.rectangle([104, ground - 270, 134, ground - 220], fill=HOT)
        for i in range(8):
            x = (t * (110 + i * 22) + i * 190) % (W + 300) - 150; y = VY0 + 150 + (i * 97 % 330) + math.sin(t * 2 + i) * 30
            bat(d, x, y, 0.6 + (i % 3) * 0.3, t * 13 + i, col=mix(INK, BG1, 0.25 * (i % 3)))
    elif kind == 'sunset':
        x0, y0, x1, y1 = cx - 330, VY0 + 60, cx + 330, VY0 + 470
        d.line([(cx - 200, y1), (cx - 300, ground)], fill=(132, 92, 58), width=16); d.line([(cx + 200, y1), (cx + 300, ground)], fill=(132, 92, 58), width=16); d.line([(cx, y1), (cx, ground - 20)], fill=(110, 78, 50), width=14)
        d.rectangle([x0 - 22, y0 - 22, x1 + 22, y1 + 22], fill=(150, 104, 62))
        d.rectangle([x0, y0, x1, y1], fill=CREAM)
        bands = [(96, 30, 60), (150, 36, 56), (204, 52, 48), (234, 84, 40), (250, 124, 40), (255, 164, 56), (255, 200, 84)]
        nb = len(bands); hz = y0 + (y1 - y0) * 0.72; shown = ease(t / max(dur * 0.6, 1)) * nb
        for i, c in enumerate(bands):
            if i > shown: break
            d.rectangle([x0, y0 + (hz - y0) * i / nb, x1, y0 + (hz - y0) * (i + 1) / nb + 1], fill=c)
        if shown >= nb - 0.5:
            d.pieslice([cx - 90, hz - 90, cx + 90, hz + 90], 180, 360, fill=HOT)
            d.rectangle([x0, hz, x1, y1], fill=(60, 34, 60))
            for i in range(4): d.line([(cx - 70 + i * 10, hz + 22 + i * 22), (cx + 70 - i * 10, hz + 22 + i * 22)], fill=(250, 124, 40), width=6)
    elif kind == 'bike':
        for i in range(4):
            x = (i * 280 - t * 230) % 1120 - 120; tree(d, x, ground, 1.0, bare=False)      # stay inside the visual area
        x = cx - 40 + math.sin(t * 0.5) * 130                      # the rider stays in view; the trees roll past
        draisine(d, x, ground, t, POP[0])
        for i in range(3): d.line([(x - 240 - i * 50, ground - 60 - i * 40), (x - 320 - i * 50, ground - 60 - i * 40)], fill=mix(CREAM, BG1, 0.5), width=5)
    elif kind == 'timeline':
        nodes = (sc or {}).get('nodes', ['A', 'B', 'C']); n = len(nodes); y = VY0 + 340
        xs = [130 + (W - 260) * i / max(n - 1, 1) for i in range(n)]
        k = ease(t / max(dur * 0.55, 1)); d.line([(xs[0], y), (xs[0] + (xs[-1] - xs[0]) * k, y)], fill=CREAM, width=10)
        for i, (x, lab) in enumerate(zip(xs, nodes)):
            p = back((t - 0.3 - i * (max(dur * 0.55, 1) / n)) / 0.4)
            if p <= 0: continue
            r = 34 * p; d.ellipse([x - r, y - r, x + r, y + r], fill=POP[i % len(POP)]); d.ellipse([x - r * 0.4, y - r * 0.4, x + r * 0.4, y + r * 0.4], fill=INK)
            up = -1 if i % 2 == 0 else 1
            d.line([(x, y + up * 40), (x, y + up * 110)], fill=CREAM, width=5)
            for j, part in enumerate(lab.split('|')):
                text_c(d, (min(max(x, 190), W - 190), y + up * 160 + (j - (len(lab.split('|')) - 1) / 2) * 70 * 1 + (0 if up < 0 else 0)), part, font('anton', 62 * min(p, 1)), POP[i % len(POP)] if j == 0 else CREAM, stroke=5)
    elif kind == 'question':
        sparkles(d, t)
        p = 1 + 0.07 * math.sin(t * 4)
        text_c(d, (cx, VY0 + 330), '?', font('anton', 600 * p), GOLD, stroke=12)
        for i in range(6):
            a = t * 0.8 + i * math.pi / 3
            text_c(d, (cx + math.cos(a) * 390, VY0 + 340 + math.sin(a) * 200), '?', font('anton', 90 + 40 * math.sin(a)), mix(BG1, POP[i % len(POP)], 0.6 + 0.4 * math.sin(a) ** 2))
    elif kind == 'subscribe':
        sea(d, ground); ty = volcano(d, cx, ground, w=560, h=250); plume(d, cx, ty + 10, t, 0.36, n=14); rocks(d, cx, ty, t, n=8, power=0.4)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 640 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 120 - bh / 2, cx + bw / 2, VY0 + 120 + bh / 2], int(bh / 2), fill=(230, 40, 40))
        text_c(d, (cx, VY0 + 120), 'SUBSCRIBE', font('anton', 96 * p), SNOW)
    elif kind == 'hourglass':
        sparkles(d, t)
        hourglass(d, cx, VY0 + 350, 170, 250, t)
    elif kind == 'timebar':
        y = VY0 + 330; x0, x1 = 100, 980; px = (x1 - x0) / 4529.0; xc = x0 + 2491 * px
        k = ease(t / 1.6); d.line([(x0, y), (x0 + (x1 - x0) * k, y)], fill=CREAM, width=10)
        for i, (x, lab) in enumerate(((x0, '2560 BC'), (xc, '69 BC'), (x1, '1969'))):
            p = back((t - 0.2 - i * 0.6) / 0.4)
            if p <= 0.02: continue
            r = 26 * p; d.ellipse([x - r, y - r, x + r, y + r], fill=POP[i % len(POP)])
            text_c(d, (x, y + 70), lab, font('anton', 50 * min(p, 1)), CREAM, stroke=4)
            if i == 0: pyramid(d, x + 40, y - 50, 230 * p, 170 * p)
            elif i == 1: queen(d, x, y - 46, 0.62 * p)
            else:
                d.ellipse([x - 110 * p, y - 250 * p, x + 10 * p, y - 130 * p], fill=shade(STONE, 1.05)); d.ellipse([x - 80 * p, y - 220 * p, x - 56 * p, y - 196 * p], fill=shade(STONE, 0.85))
                lander(d, x - 40, y - 46, 0.42 * p)
        for i, (xa, xb, lab) in enumerate(((x0, xc, '2,500 YEARS'), (xc, x1, '2,000 YEARS'))):
            p = ease((t - 2.2 - i * 0.9) / 0.6)
            if p <= 0: continue
            yy = y + 170 + i * 0; col = POP[i % len(POP)] if i == 0 else POP[2 % len(POP)]
            d.rounded_rectangle([xa + 8, yy, xa + 8 + (xb - xa - 16) * p, yy + 26], 13, fill=col)
            if p > 0.6: text_c(d, ((xa + xb) / 2, yy + 80), lab, font('anton', 62), col, stroke=5)
    elif kind == 'pyramid':
        d.ellipse([W - 330, VY0 + 60, W - 130, VY0 + 260], fill=HOT)
        d.polygon([(0, ground + 40), (0, ground - 40), (260, ground - 90), (560, ground - 30), (820, ground - 80), (W, ground - 30), (W, ground + 40)], fill=shade(SAND, 0.62))
        k = ease(t / max(dur * 0.75, 1.2))
        pyramid(d, cx + 250, ground - 40, 330, 250, k=1.0, col=shade(SAND, 0.82)); pyramid(d, cx - 60, ground, 640, 480, k=k, n=12)
        for i in range(3): person(d, 120 + i * 60, ground - 26, 0.95, shade(SAND, 0.45))
    elif kind == 'moonwalk':
        sparkles(d, t, 30)
        ex, ey = 210, VY0 + 170
        d.ellipse([ex - 90, ey - 90, ex + 90, ey + 90], fill=(44, 110, 190))
        for bx, by, bw, bh in ((-30, -30, 60, 50), (30, 20, 50, 60), (-40, 40, 40, 30)): d.ellipse([ex + bx - bw / 2, ey + by - bh / 2, ex + bx + bw / 2, ey + by + bh / 2], fill=LEAF)
        d.polygon([(x_, ground - 110 + 810 * (1 - math.sqrt(max(0, 1 - ((x_ - cx) / (cx + 260)) ** 2)))) for x_ in range(-260, W + 261, 30)] + [(W + 260, ground + 40), (-260, ground + 40)], fill=shade(STONE, 0.78))
        for cx_, cy_, r in ((200, ground + 10, 70), (640, ground - 50, 44), (900, ground + 30, 90), (420, ground + 60, 36)):
            d.ellipse([cx_ - r, cy_ - r * 0.36, cx_ + r, cy_ + r * 0.36], fill=shade(STONE, 0.6))
        lander(d, 720, ground - 84, 1.25)
        d.line([(430, ground - 70), (430, ground - 330)], fill=CREAM, width=8); d.polygon([(434, ground - 330), (560, ground - 310 + math.sin(t * 2) * 5), (434, ground - 250)], fill=RED)
        hop = abs(math.sin(t * 1.5)) * 90
        person(d, 250 + math.sin(t * 0.75) * 60, ground - 110 - hop, 2.2, SNOW)
    elif kind == 'mammoth':
        isl = (sc or {}).get('island', False)
        if isl:
            d.rectangle([0, ground - 10, W, ground + 40], fill=(40, 96, 150))
            d.polygon([(90, ground + 40), (150, ground - 40), (400, ground - 70), (760, ground - 60), (950, ground - 30), (1000, ground + 40)], fill=SNOW)
            mammoth(d, 360 + math.sin(t * 0.5) * 30, ground - 56, 0.8, t); mammoth(d, 700 + math.sin(t * 0.4 + 1) * 24, ground - 50, 0.55, t + 1)
        else:
            d.polygon([(0, ground + 40), (0, ground - 20), (300, ground - 44), (700, ground - 14), (W, ground - 40), (W, ground + 40)], fill=SNOW)
            mammoth(d, cx - 110 + math.sin(t * 0.5) * 40, ground - 22, 1.3, t)
            p = back((t - 1.0) / 0.4)
            if p > 0.02:                                                             # meanwhile, far away
                x0, y0, wd, hg = W - 380, VY0 + 20, 340 * p, 250 * p
                d.rounded_rectangle([x0, y0, x0 + wd, y0 + hg], 22, fill=shade(SAND, 0.5))
                if p > 0.9:
                    pyramid(d, x0 + wd / 2, y0 + hg - 56, 210, 140, k=ease((t - 1.4) / 2.5))
                    text_c(d, (x0 + wd / 2, y0 + hg - 26), 'MEANWHILE IN EGYPT', font('inter', 25), CREAM)
        snowfall(d, t, 46)
    elif kind == 'versus':
        tower(d, 270, ground); temple(d, 790, ground)
        for i, (x, yy, lab, sub_) in enumerate(((270, ground - 620, '1096', 'OXFORD'), (790, ground - 500, '1325', 'AZTEC CAPITAL'))):
            p = back((t - 0.5 - i * 1.3) / 0.4)
            if p <= 0.02: continue
            col = POP[i * 2 % len(POP)]
            text_c(d, (x, yy), lab, font('anton', 120 * p), col, stroke=7)
            if p > 0.8: text_c(d, (x, yy + 86), sub_, font('inter', 34), CREAM)
        sparkles(d, t, 14)
    elif kind == 'follow_time':
        sparkles(d, t)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 110 - bh / 2, cx + bw / 2, VY0 + 110 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 110), 'FOLLOW', font('anton', 96 * p), CREAM)
        hourglass(d, cx, VY0 + 460, 110, 160, t, period=3.0)
    elif kind == 'jungle_soldier':
        sun_disc(d, cx, VY0 + 330, 250)
        palm(d, 120, ground, 1.05, 0.35, t); palm(d, 960, ground, 0.9, -0.3, t); palm(d, 330, ground, 0.6, -0.2, t)
        jungle_floor(d, ground)
        soldier(d, cx + 20, ground - 14, 1.25 + 0.02 * math.sin(t * 2))
    elif kind == 'island':
        sun_disc(d, 820, VY0 + 170, 110)
        for i in range(6):                                                      # waves
            yy = ground - 150 + i * 34; off = math.sin(t * 1.4 + i) * 30
            d.line([(60 + off, yy), (W - 60 + off, yy)], fill=mix(BG1, SIL, 0.35 + i * 0.08), width=8)
        pts = [(170, ground - 120), (300, ground - 250), (470, ground - 300), (640, ground - 262), (790, ground - 200), (900, ground - 120)]
        d.polygon(pts + [(900, ground - 100), (170, ground - 100)], fill=SIL)
        palm(d, 420, ground - 290, 0.55, 0.3, t); palm(d, 600, ground - 266, 0.45, -0.3, t)
        p = back((t - 0.7) / 0.4)
        if p > 0.02:
            px_, py_ = 520, ground - 420 - 60 * (1 - min(p, 1))
            d.ellipse([px_ - 44 * p, py_ - 44 * p, px_ + 44 * p, py_ + 44 * p], fill=RED); d.polygon([(px_ - 30 * p, py_ + 30 * p), (px_ + 30 * p, py_ + 30 * p), (px_, py_ + 100 * p)], fill=RED)
            d.ellipse([px_ - 16 * p, py_ - 16 * p, px_ + 16 * p, py_ + 16 * p], fill=CREAM)
    elif kind == 'orders':
        sun_disc(d, 230, VY0 + 300, 190); jungle_floor(d, ground)
        soldier(d, 250, ground - 14, 1.3, pose='point', rifle=False, pack=False)
        lines = (sc or {}).get('lines', ['NEVER', 'SURRENDER'])
        for i, ln in enumerate(lines):
            p = back((t - 0.6 - i * 0.7) / 0.4)
            if p <= 0.02: continue
            yy = VY0 + 190 + i * 170
            d.rounded_rectangle([cx - 20, yy - 70 * p, W - 50, yy + 70 * p], 18, fill=CREAM)
            text_c(d, ((cx - 20 + W - 50) / 2, yy), ln, font('anton', 86 * min(p, 1)), RED if i == len(lines) - 1 else SIL)
    elif kind == 'leaflets':
        sun_disc(d, 800, VY0 + 250, 150)
        px_ = (t * 260) % (W + 500) - 250; py_ = VY0 + 90                       # a plane crossing
        d.ellipse([px_ - 120, py_ - 20, px_ + 120, py_ + 20], fill=SIL); d.polygon([(px_ - 20, py_), (px_ - 70, py_ - 80), (px_ + 30, py_)], fill=SIL); d.polygon([(px_ - 20, py_), (px_ - 70, py_ + 80), (px_ + 30, py_)], fill=SIL)
        d.polygon([(px_ - 120, py_), (px_ - 150, py_ - 50), (px_ - 96, py_)], fill=SIL)
        palm(d, 130, ground, 1.0, 0.35, t); palm(d, 300, ground, 0.7, -0.2, t)
        jungle_floor(d, ground); soldier(d, 220, ground - 14, 1.0, q=0.62)
        rng = random.Random(12)
        for i in range(16):
            x = rng.uniform(380, W - 60) + math.sin(t * 2 + i) * 40
            y = VY0 + 120 + (t * rng.uniform(90, 150) + rng.uniform(0, 560)) % 560
            paper(d, x, y, 58, 76, t * rng.uniform(1, 2.4) + i, mix(CREAM, BG1, 0.1 + 0.25 * (i % 3) / 2))
    elif kind == 'years':
        k = ease(t / max(dur * 0.85, 1.5)); yr = 1945 + int(round(29 * k))
        a = (t * 1.6) % math.pi; sun_disc(d, cx - math.cos(a) * 460, VY0 + 420 - math.sin(a) * 330, 80)       # days racing by
        palm(d, 60, ground, 0.8, 0.2, t); palm(d, 1020, ground, 0.8, -0.2, t)
        jungle_floor(d, ground); soldier(d, cx - 30, ground - 14, 1.0, q=0.62)
        text_c(d, (cx, VY0 + 230), str(yr), font('anton', 300), CREAM, stroke=12)
    elif kind == 'alone':
        sun_disc(d, cx, VY0 + 330, 230); jungle_floor(d, ground)
        for i, x in enumerate((180, 420, 660, 900)):
            k = ease((t - 0.9 - (i if i < 1 else i - 1) * 0.9) / 0.7) if i != 1 else 0.0
            if k >= 1: continue
            soldier(d, x, ground - 14 + k * 30, 1.05, col=mix(SIL, mix(BG1, (255, 214, 120), 0.4), k))
    elif kind == 'found':
        sparkles(d, t, 18)
        palm(d, 980, ground, 1.0, -0.35, t); jungle_floor(d, ground)
        d.polygon([(70, ground - 10), (230, ground - 290), (390, ground - 10)], fill=SIL); d.polygon([(190, ground - 10), (230, ground - 150), (270, ground - 10)], fill=mix(BG1, (255, 214, 120), 0.5))
        fk = 1 + 0.2 * math.sin(t * 15) * math.sin(t * 4)                                             # campfire
        d.polygon([(cx - 46, ground - 14), (cx - 16, ground - 130 * fk), (cx, ground - 70), (cx + 22, ground - 160 * fk), (cx + 50, ground - 14)], fill=FIRE)
        d.polygon([(cx - 22, ground - 14), (cx + 4, ground - 84 * fk), (cx + 26, ground - 14)], fill=HOT)
        d.line([(cx - 70, ground - 8), (cx + 70, ground - 24)], fill=SIL, width=16); d.line([(cx - 70, ground - 24), (cx + 70, ground - 8)], fill=SIL, width=16)
        soldier(d, 380, ground - 14, 1.0, f=1, rifle=False, cap=False)
        soldier(d, min(900, 1200 - ease(t / 2.0) * 430), ground - 14, 1.05, f=-1)
    elif kind == 'relieved':
        sun_disc(d, cx, VY0 + 330, 250); jungle_floor(d, ground)
        soldier(d, 330, ground - 14, 1.2, pose='offer', f=1, rifle=False, cap=False, pack=False)
        d.rectangle([286, ground - 14 - 470, 374, ground - 14 - 452], fill=SIL); d.rectangle([302, ground - 14 - 510, 358, ground - 14 - 460], fill=SIL)      # a civilian hat
        b = math.sin(t * 2) * 4
        d.rounded_rectangle([430, ground - 370 + b, 560, ground - 210 + b], 8, fill=CREAM)
        for i in range(4): d.line([(448, ground - 340 + i * 34 + b), (542, ground - 340 + i * 34 + b)], fill=SIL, width=6)
        soldier(d, 760, ground - 14, 1.2, pose='salute' if t > 1.0 else 'stand', f=-1)
    elif kind == 'sword':
        sun_disc(d, cx, VY0 + 330, 270); jungle_floor(d, ground)
        soldier(d, 300, ground - 14, 1.2, pose='offer', f=1, rifle=False, cap=False, pack=False)
        d.rectangle([256, ground - 14 - 470, 344, ground - 14 - 452], fill=SIL); d.rectangle([272, ground - 14 - 510, 328, ground - 14 - 460], fill=SIL)
        soldier(d, 790, ground - 14, 1.2, pose='offer', f=-1, rifle=False)
        k = ease(t / 1.6); sx = 760 - 190 * k; sy_ = ground - 14 - 276
        d.line([(sx - 150, sy_ - 10), (sx + 90, sy_ + 4)], fill=CREAM, width=10); d.line([(sx + 90, sy_ + 4), (sx + 160, sy_ + 8)], fill=SIL, width=16); d.line([(sx + 86, sy_ - 22), (sx + 92, sy_ + 30)], fill=(255, 214, 120), width=8)
    elif kind == 'follow_jungle':
        sun_disc(d, cx, VY0 + 400, 200)
        palm(d, 120, ground, 1.0, 0.35, t); palm(d, 960, ground, 0.95, -0.3, t); jungle_floor(d, ground)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 110 - bh / 2, cx + bw / 2, VY0 + 110 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 110), 'FOLLOW', font('anton', 96 * p), CREAM)
        soldier(d, cx, ground - 14, 0.9, pose='salute')
    elif kind == 'archive':
        sparkles(d, t, 22)
        cabinet(d, cx, ground, t, ease((t - 0.2) / 0.6), (sc or {}).get('labels', ['1518', '1815', '1919', '1932', '1944']))
    elif kind == 'stopwatch':
        sparkles(d, t, 16); gx, gy, r = cx, VY0 + 360, 260
        d.rounded_rectangle([gx - 50, gy - r - 80, gx + 50, gy - r - 20], 16, fill=CREAM)
        d.ellipse([gx - r - 20, gy - r - 20, gx + r + 20, gy + r + 20], fill=CREAM); d.ellipse([gx - r, gy - r, gx + r, gy + r], fill=mix(BG1, INK, 0.5))
        k = min(1, t / max(dur * 0.85, 1)); secs = (sc or {}).get('secs', 60)
        d.pieslice([gx - r + 14, gy - r + 14, gx + r - 14, gy + r - 14], -90, -90 + 360 * k * secs / 60, fill=GOLD)
        for i in range(12):
            a = math.radians(i * 30 - 90); d.line([(gx + math.cos(a) * (r - 40), gy + math.sin(a) * (r - 40)), (gx + math.cos(a) * (r - 12), gy + math.sin(a) * (r - 12))], fill=CREAM, width=8)
        a = math.radians(-90 + 360 * k * secs / 60); d.line([(gx, gy), (gx + math.cos(a) * (r - 50), gy + math.sin(a) * (r - 50))], fill=RED, width=14)
        d.ellipse([gx - 22, gy - 22, gx + 22, gy + 22], fill=RED)
        text_c(d, (gx, gy + 120), '0:%02d' % int(secs * k), font('anton', 90), CREAM, stroke=5)
    elif kind == 'subscribe_odd':
        sparkles(d, t, 24)
        icons = (sc or {}).get('icons', ['emu', 'wave', 'dancer', 'volcano', 'palm', 'pyramid'])
        for i, ic in enumerate(icons):                              # the channel's stories orbit the button
            a = t * 0.7 + i * 2 * math.pi / len(icons)
            depth = 0.5 + 0.5 * math.sin(a)
            mini_icon(d, ic, cx + math.cos(a) * 380, VY0 + 330 + math.sin(a) * 210, 0.7 + 0.5 * depth, t + i)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 620 * p, 160 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 330 - bh / 2, cx + bw / 2, VY0 + 330 + bh / 2], int(bh / 2), fill=(230, 33, 39))
        text_c(d, (cx, VY0 + 330), 'SUBSCRIBE', font('anton', 100 * p), (255, 255, 255))
        sw = math.sin(t * 9) * 0.35 * (1 if (t % 2.0) < 0.8 else 0)        # the bell rings now and then
        bx, by = cx + 300, VY0 + 120
        pts = [(bx + math.sin(sw) * (yy) + math.cos(sw) * xx, by + math.cos(sw) * yy - math.sin(sw) * xx) for xx, yy in ((-60, 90), (-50, 30), (-20, 0), (20, 0), (50, 30), (60, 90))]
        d.polygon(pts, fill=GOLD); d.ellipse([bx - 16 + math.sin(sw) * 110, by + 92, bx + 16 + math.sin(sw) * 110, by + 124], fill=GOLD)
    elif kind == 'liner_night':
        sparkles(d, t, 30); moon(d, 930, VY0 + 40, 50)
        wl = ground - 150
        liner(d, cx + math.sin(t * 0.4) * 24, wl, 1.2, tilt=math.sin(t * 1.1) * 0.008)
        water(d, wl, t)
        for i in range(6):                                                           # reflections of the lights
            rx = cx - 280 + i * 110 + math.sin(t * 2 + i) * 10
            d.line([(rx, wl + 26), (rx + 40, wl + 26)], fill=LIGHT, width=4)
    elif kind == 'portrait':
        sparkles(d, t, 24); py = VY0 + 340
        d.ellipse([cx - 250, py - 320, cx + 250, py + 320], fill=GOLD); d.ellipse([cx - 228, py - 298, cx + 228, py + 298], fill=mix(BG1, CREAM, 0.18))
        d.pieslice([cx - 200, py + 100, cx + 200, py + 420], 180, 360, fill=INK)
        d.rectangle([cx - 38, py + 10, cx + 38, py + 140], fill=INK)
        d.ellipse([cx - 88, py - 170, cx + 88, py + 46], fill=INK); d.ellipse([cx + 34, py - 200, cx + 124, py - 110], fill=INK)
        d.rounded_rectangle([cx - 104, py - 186, cx + 70, py - 150], 16, fill=CREAM)                     # a stewardess's cap
        d.rectangle([cx - 228, py + 262, cx + 228, py + 300], fill=mix(BG1, CREAM, 0.18))
    elif kind == 'collision':
        sparkles(d, t, 20); wl = ground - 150
        k = ease(t / 1.6); hit = t > 1.55; sh = math.sin(t * 50) * 6 * hit * max(0, 1 - (t - 1.55) / 1.5)
        liner(d, cx + 160 + sh, wl, 0.9, hull=mix(INK, STEEL, 0.25))
        warship(d, -260 + 420 * k, wl, 0.62)
        if hit:
            p = ease((t - 1.55) / 0.3); bx, by = 196, wl - 50
            pts = [(bx + math.cos(i * math.pi / 6) * (90 if i % 2 else 34) * p, by + math.sin(i * math.pi / 6) * (90 if i % 2 else 34) * p) for i in range(12)]
            if p < 1 or (t % 0.4) < 0.3: d.polygon(pts, fill=LIGHT)
        water(d, wl, t)
    elif kind == 'iceberg_sink':
        sparkles(d, t, 30); wl = ground - 150
        k = ease((t - 0.8) / max(dur * 0.85 - 0.8, 1))
        iceberg(d, 900, wl, 1.05)
        liner(d, cx - 110, wl + 150 * k, 1.05, tilt=0.3 * k, lights=(t % 0.5) > 0.1 or k < 0.5)
        water(d, wl, t)
        d.polygon([(900 - 170, wl), (900 + 200, wl), (900 + 120, wl + 120), (900 - 120, wl + 120)], fill=mix(LIQ, (226, 242, 255), 0.35))
    elif kind == 'lifeboat':
        sparkles(d, t, 34); moon(d, 200, VY0 + 120, 46); wl = ground - 120
        liner(d, 880, wl + 40, 0.32, tilt=0.6, lights=False)
        water(d, wl, t, dark=True)
        lifeboat(d, cx - 60, wl + 40, 1.25, t)
    elif kind == 'hospital_ship':
        d.ellipse([W - 230, VY0 - 40, W - 90, VY0 + 100], fill=mix(LIGHT, CREAM, 0.4))
        wl = ground - 150
        liner(d, cx + math.sin(t * 0.4) * 20, wl, 1.2, hull=(232, 240, 248), band=(40, 168, 100), cross=True, lights=False, deck=(250, 252, 255))
        water(d, wl, t)
    elif kind == 'propeller':
        d.rectangle([0, VY0 + 40, W, VY1 + 60], fill=shade(LIQ, 0.55))
        for i in range(5):                                                           # light shafts from the surface
            x0 = 120 + i * 220 + math.sin(t + i) * 30
            d.polygon([(x0, VY0 + 40), (x0 + 70, VY0 + 40), (x0 + 160, VY1), (x0 + 60, VY1)], fill=mix(shade(LIQ, 0.55), CREAM, 0.06))
        d.line([(0, VY0 + 40), (W, VY0 + 40)], fill=mix(LIQ, CREAM, 0.5), width=6)
        bx = cx + 40 + ease(t / 2.5) * 140
        d.polygon([(bx - 150, VY0 + 6), (bx + 150, VY0 + 6), (bx + 110, VY0 + 60), (bx - 110, VY0 + 60)], fill=(150, 104, 62))
        d.rectangle([W - 260, VY0 - 60, W + 40, VY0 + 160], fill=shade(STEEL, 0.6))
        propeller(d, W - 150, VY0 + 400, 240, t * 7)
        bubbles(d, t, W - 420, W - 20, VY0 + 80, VY1)
        f = ease((t - 0.8) / 1.4)
        if f > 0:
            px_, py_ = bx - 220, VY0 + 20 + f * 520
            person(d, px_, py_, 2.0, CREAM)
            if f < 0.25: d.ellipse([px_ - 70, VY0 + 26, px_ + 70, VY0 + 56], fill=mix(LIQ, CREAM, 0.7))
        bubbles(d, t, bx - 300, bx - 140, VY0 + 300, VY1, n=10, seed=9)
    elif kind == 'three_ships':
        sparkles(d, t, 20)
        names = ['OLYMPIC', 'TITANIC', 'BRITANNIC']; wl = VY0 + 360
        for i, nm in enumerate(names):
            x = 190 + i * 350; brit = i == 2
            liner(d, x, wl, 0.4, hull=(232, 240, 248) if brit else INK, band=(40, 168, 100) if brit else None, cross=brit, lights=not brit, deck=(250, 252, 255) if brit else None)
            text_c(d, (x, wl + 70), nm, font('anton', 54), CREAM, stroke=4)
            p = back((t - 0.5 - i * 0.6) / 0.4)
            if p > 0.02:
                d.ellipse([x - 54 * p, wl - 300 - 54 * p, x + 54 * p, wl - 300 + 54 * p], fill=(52, 200, 120))
                d.line([(x - 24 * p, wl - 300), (x - 6 * p, wl - 280 * p - 300 * (1 - p)), (x + 28 * p, wl - 324 * p - 300 * (1 - p))], fill=CREAM, width=12)
        water(d, wl + 130, t)
    elif kind == 'follow_sea':
        sparkles(d, t, 26)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 120 - bh / 2, cx + bw / 2, VY0 + 120 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 120), 'FOLLOW', font('anton', 96 * p), CREAM)
        wl = ground - 130
        liner(d, (t * 160) % (W + 900) - 450, wl, 0.6)
        water(d, wl, t)
    elif kind == 'calendar_flip':
        sparkles(d, t, 20)
        seq = (sc or {}).get('seq', [14, 15, 16, 17]); step = 0.55
        i = min(int(t / step), len(seq) - 1); frac = (t - i * step) / step
        cur = seq[i]; nxt = seq[i + 1] if i + 1 < len(seq) else None
        tear_calendar(d, cx, VY0 + 340, 0.88, (sc or {}).get('month', 'NOVEMBER'), cur, sub='', tear=frac if nxt else 0, nxt=nxt)
    elif kind == 'crown':
        sparkles(d, t, 26)
        crown(d, cx, VY0 + 350 + math.sin(t * 1.5) * 10, 1.25, t)
    elif kind == 'canal':
        d.rectangle([60, VY0 + 40, W - 60, ground], fill=(206, 168, 100))
        d.rectangle([60, VY0 + 40, W - 60, VY0 + 150], fill=LIQ); d.rectangle([60, ground - 110, W - 60, ground], fill=LIQ)
        path = [(cx + math.sin(u * 3.0) * 60, VY0 + 150 + u * (ground - 260 - VY0)) for u in [j / 20 for j in range(21)]]
        d.line(path, fill=LIQ, width=54, joint='curve')
        text_c(d, (cx, VY0 + 95), 'MEDITERRANEAN SEA', font('inter', 34), CREAM)
        text_c(d, (cx, ground - 55), 'RED SEA', font('inter', 34), CREAM)
        u = (t * 0.22) % 1; k = min(int(u * 20), 19); f = u * 20 - k
        sx, sy = path[k][0] + (path[k + 1][0] - path[k][0]) * f, path[k][1] + (path[k + 1][1] - path[k][1]) * f
        d.polygon([(sx - 14, sy - 40), (sx, sy - 62), (sx + 14, sy - 40), (sx + 14, sy + 40), (sx - 14, sy + 40)], fill=CREAM)
        d.rectangle([sx - 8, sy - 20, sx + 8, sy + 10], fill=RED)
        p = ease((t - 0.8) / 0.6)
        if p > 0:
            text_c(d, (W - 240, VY0 + 320), '~160 KM', font('anton', 70 * p), INK)
            d.line([(W - 120, VY0 + 170), (W - 120, ground - 130)], fill=INK, width=5)
    elif kind == 'mouse':
        sparkles(d, t, 14)
        monitor(d, cx + 170, VY0 + 250, 0.95, t)
        wooden_mouse(d, cx - 160, ground - 30, 1.15, t)
        d.line([(0, ground - 30), (W, ground - 30)], fill=LINE, width=4)
    elif kind == 'rover':
        sparkles(d, t, 30)
        ex, ey = 870, VY0 + 110
        d.ellipse([ex - 70, ey - 70, ex + 70, ey + 70], fill=(44, 110, 190))
        for bx, by, bw, bh in ((-20, -20, 50, 40), (25, 18, 40, 46), (-30, 30, 30, 22)): d.ellipse([ex + bx - bw / 2, ey + by - bh / 2, ex + bx + bw / 2, ey + by + bh / 2], fill=(110, 180, 110))
        d.polygon([(x_, ground - 150 + 850 * (1 - math.sqrt(max(0, 1 - ((x_ - cx) / (cx + 260)) ** 2)))) for x_ in range(-260, W + 261, 30)] + [(W + 260, ground + 40), (-260, ground + 40)], fill=(170, 166, 160))
        for cx_, cy_, r in ((160, ground - 40, 60), (700, ground - 90, 40), (930, ground - 20, 80)): d.ellipse([cx_ - r, cy_ - r * 0.36, cx_ + r, cy_ + r * 0.36], fill=(130, 126, 122))
        rx = 120 + (t * 70) % 900
        for j in range(10):                                                         # wheel tracks behind it
            tx = rx - 180 - j * 46
            if tx > -40: d.rectangle([tx, ground - 66, tx + 26, ground - 58], fill=(140, 136, 130))
        lunar_rover(d, rx, ground - 56, 1.05, t)
    elif kind == 'protest':
        buildings(d, 60, ground - 60, n=3, seed=4, scale=0.9); buildings(d, 620, ground - 60, n=3, seed=7, scale=0.9)
        for tx in (480, 600):                                                       # Prague's twin spires
            d.polygon([(tx - 40, ground - 60), (tx - 40, ground - 420), (tx, ground - 560), (tx + 40, ground - 420), (tx + 40, ground - 60)], fill=shade(STEEL, 0.4))
        rng = random.Random(6)
        for r in range(3):
            for c in range(9):
                x = 70 + c * 118 + (r % 2) * 50; y = ground - 30 - (2 - r) * 70; b = abs(math.sin(t * 3 + c + r)) * 8
                col = mix(BG1, CREAM, 0.3 + 0.25 * r)
                person(d, x, y - b, 1.1 + 0.15 * r, col)
                if (c + r) % 3 == 0: candle(d, x + 30, y - 30 - b, 1.0 + 0.1 * r, t, c)
                elif (c + r) % 3 == 1 and math.sin(t * 6 + c) > 0:                  # jingling keys
                    kx, ky = x + 30, y - 110 - b; d.ellipse([kx - 12, ky - 12, kx + 12, ky + 12], outline=GOLD, width=5); d.line([(kx, ky + 10), (kx, ky + 46)], fill=GOLD, width=6)
    elif kind == 'follow_calendar':
        sparkles(d, t, 20)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 80 - bh / 2, cx + bw / 2, VY0 + 80 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 80), 'FOLLOW', font('anton', 96 * p), CREAM)
        tear_calendar(d, cx, VY0 + 470, 0.55, (sc or {}).get('month', 'NOVEMBER'), (sc or {}).get('day', 17))
    elif kind == 'moon_earth':
        sparkles(d, t, 40)
        earth(d, 230, ground - 120, 140); big_moon(d, 830, VY0 + 170, 150)
        pts = [(230 + (830 - 230) * u, ground - 120 - math.sin(u * math.pi) * 380 - (ground - 120 - VY0 - 170) * u) for u in [j / 40 for j in range(41)]]
        for j in range(0, 40, 2): d.line([pts[j], pts[j + 1]], fill=CREAM, width=5)
        u = (t * 0.18) % 1; k = min(int(u * 40), 39); sx, sy = pts[k]
        d.ellipse([sx - 14, sy - 14, sx + 14, sy + 14], fill=GOLD)
    elif kind == 'launch':
        sparkles(d, t, 26)
        k = ease((t - 0.8) / max(dur - 0.8, 1.5)) ** 1.6; base = ground - 40 - k * 160
        d.rectangle([150, ground - 600, 190, ground - 40], fill=shade(RED, 0.7))
        for j in range(12): d.line([(150, ground - 40 - j * 48), (190, ground - 64 - j * 48)], fill=shade(RED, 0.5), width=4)
        d.rectangle([60, ground - 40, W - 60, ground], fill=shade(STEEL, 0.5))
        saturn_v(d, cx + 40, base, 0.7, flame=0.45 * min(1, t / 0.6), t=t)
        puff_cloud(d, cx + 40, ground - 30, t, n=18, spread=460)
    elif kind == 'orbit':
        sparkles(d, t, 40)
        big_moon(d, cx, VY0 + 360, 230)
        a = t * 1.1; rx_, ry_ = 380, 120
        x_, y_ = cx + math.cos(a) * rx_, VY0 + 360 + math.sin(a) * ry_
        if math.sin(a) > -0.2 or abs(math.cos(a)) > 0.62:
            d.rectangle([x_ - 30, y_ - 14, x_ + 18, y_ + 14], fill=(220, 224, 232)); d.polygon([(x_ + 18, y_ - 14), (x_ + 46, y_), (x_ + 18, y_ + 14)], fill=(200, 204, 214))
        d.arc([cx - rx_, VY0 + 360 - ry_, cx + rx_, VY0 + 360 + ry_], 0, 180, fill=mix(BG1, CREAM, 0.35), width=3)
    elif kind == 'landing':
        sparkles(d, t, 30); earth(d, 880, VY0 + 90, 60)
        moon_ground(d, ground)
        k = ease(t / max(dur * 0.8, 1.5)); y_ = ground - 110 - 470 * (1 - k)
        if k < 0.98:
            for i in range(10):
                a = math.radians(180 + i * 18); r = 80 + 260 * (1 - (ground - 110 - y_) / 470) * ((t * 3 + i) % 1)
                d.ellipse([cx + math.cos(a) * r - 20, ground - 80 - 12, cx + math.cos(a) * r + 20, ground - 80 + 12], fill=shade(MOONC, 1.1))
            d.polygon([(cx - 22, y_ + 20), (cx, y_ + 90 + 20 * math.sin(t * 30)), (cx + 22, y_ + 20)], fill=(255, 170, 60))
        descent_stage(d, cx, y_ + 30, 1.0); ascent_stage(d, cx, y_ - 110, 1.0)
        if (t % 0.8) < 0.45 and k < 0.9:
            d.rounded_rectangle([60, VY0 + 30, 340, VY0 + 120], 16, fill=RED); text_c(d, (200, VY0 + 75), 'ALARM 1202', font('anton', 52), CREAM)
        fuel = max(0.04, 1 - k * 0.96); d.rounded_rectangle([W - 120, VY0 + 160, W - 70, VY0 + 460], 12, outline=CREAM, width=5)
        d.rectangle([W - 112, VY0 + 452 - 284 * fuel, W - 78, VY0 + 452], fill=GOLD if fuel > 0.2 else RED)
        text_c(d, (W - 95, VY0 + 500), 'FUEL', font('inter', 30), CREAM)
    elif kind == 'footprint':
        sparkles(d, t, 30)
        d.rectangle([60, VY0 + 40, W - 60, ground], fill=MOONC)
        rng = random.Random(2)
        for i in range(60):
            x_, y_ = rng.uniform(80, W - 80), rng.uniform(VY0 + 60, ground - 20); r = rng.uniform(4, 14)
            d.ellipse([x_ - r, y_ - r, x_ + r, y_ + r], fill=shade(MOONC, rng.uniform(0.82, 1.08)))
        p = ease(t / 0.8)
        boot_print(d, cx - 120, VY0 + 400, 1.15 * p + 0.01, -0.12)
        if t > 0.9: boot_print(d, cx + 160, VY0 + 260, 1.15 * ease((t - 0.9) / 0.6) + 0.01, 0.12)
    elif kind == 'moon_liftoff':
        sparkles(d, t, 30); earth(d, 200, VY0 + 110, 70)
        moon_ground(d, ground)
        descent_stage(d, cx, ground - 30, 1.15)
        k = ease((t - 0.6) / max(dur - 0.6, 1.5)) ** 1.4; y_ = ground - 30 - 150 * 1.15 - k * 220
        if t > 0.4: d.polygon([(cx - 26, y_), (cx, y_ + 120 + 20 * math.sin(t * 30)), (cx + 26, y_)], fill=(255, 170, 60))
        ascent_stage(d, cx, y_, 1.15)
    elif kind == 'splashdown':
        sparkles(d, t, 20); wl = ground - 160
        k = ease(t / max(dur * 0.75, 1.5)); y_ = wl - 20 - 150 * (1 - k)
        chutes(d, cx, y_, 0.8, t); capsule(d, cx, y_, 1.3)
        water(d, wl, t)
        if k > 0.97:
            r = 60 + ((t * 120) % 200)
            d.ellipse([cx - r * 1.6, wl - r * 0.2, cx + r * 1.6, wl + r * 0.2], outline=mix(LIQ, CREAM, 0.6), width=5)
    elif kind == 'follow_space':
        sparkles(d, t, 40)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 100 - bh / 2, cx + bw / 2, VY0 + 100 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 100), 'FOLLOW', font('anton', 96 * p), CREAM)
        big_moon(d, cx, VY0 + 470, 170)
        a = t * 0.9; d.ellipse([cx + math.cos(a) * 280 - 12, VY0 + 470 + math.sin(a) * 90 - 12, cx + math.cos(a) * 280 + 12, VY0 + 470 + math.sin(a) * 90 + 12], fill=GOLD)
    elif kind == 'war_clock':
        sparkles(d, t, 20)
        k = min(1, t / max(dur * 0.85, 1.5)); m_ = 38 * ease(k)
        clock_face(d, cx, VY0 + 330, 250, 9, 2 + m_)
        d.pieslice([cx - 230, VY0 + 100, cx + 230, VY0 + 560], -90 + 12, -90 + 12 + 6 * m_, fill=mix(CREAM, RED, 0.35))
        clock_face_hands = None
        ha = math.radians((9 + (2 + m_) / 60) * 30 - 90); ma = math.radians((2 + m_) * 6 - 90)
        d.line([(cx, VY0 + 330), (cx + math.cos(ha) * 130, VY0 + 330 + math.sin(ha) * 130)], fill=INK, width=16)
        d.line([(cx, VY0 + 330), (cx + math.cos(ma) * 200, VY0 + 330 + math.sin(ma) * 200)], fill=RED, width=10)
        d.ellipse([cx - 16, VY0 + 314, cx + 16, VY0 + 346], fill=INK)
        text_c(d, (cx, ground - 40), '9:%02d AM' % int(2 + m_), font('anton', 84), CREAM, stroke=6)
    elif kind == 'island_palace':
        sun_disc(d, 860, VY0 + 130, 90, col=(255, 226, 150)); wl = ground - 130
        d.polygon([(90, wl), (180, wl - 120), (900, wl - 130), (1000, wl)], fill=(222, 196, 140))
        palace(d, cx + 40, wl - 120, 0.62, t=t); palm(d, 170, wl - 110, 0.55, 0.3, t, col=(40, 90, 60)); palm(d, 930, wl - 110, 0.5, -0.3, t, col=(40, 90, 60))
        water(d, wl, t)
        p = back((t - 0.8) / 0.4)
        if p > 0.02:
            d.rounded_rectangle([60, VY0 + 40, 60 + 330 * p, VY0 + 120], 20, fill=INK)
            if p > 0.8: text_c(d, (225, VY0 + 80), 'EAST AFRICA', font('anton', 52), CREAM)
    elif kind == 'seize':
        wl = ground - 60; d.rectangle([60, wl, W - 60, ground + 20], fill=(222, 196, 140))
        palace(d, cx, wl, 1.0, flag=ease((t - 0.6) / 1.4), t=t)
        for i, x in enumerate((150, 250, 830, 930)):
            person(d, x, wl - 34, 1.6, INK); d.line([(x + 26, wl - 60), (x + 34, wl - 210)], fill=INK, width=8)
    elif kind == 'ultimatum':
        wl = ground - 120
        clock_face(d, cx, VY0 + 250, 190, 8, 40 + 20 * ease(t / max(dur * 0.8, 1.5)))
        for i, x in enumerate((-80, 330, 700)):
            warship(d, x + math.sin(t * 0.7 + i) * 12 + 120, wl, 0.48 + 0.06 * (i % 2))
        water(d, wl, t)
    elif kind == 'bombard':
        wl = ground - 110
        palace(d, W - 250, wl, 0.62, damage=ease(t / max(dur * 0.9, 1.5)) * 0.6, t=t)
        ships = [(130, wl - 60), (380, wl - 50)]
        for x, y in ships: warship(d, x - 30, wl, 0.42)
        shell_arcs(d, t, [(x + 100, y - 20) for x, y in ships], W - 250, wl - 140)
        puff_cloud(d, W - 250, wl - 150, t, n=10, spread=220, col=(120, 116, 112))
        water(d, wl, t)
    elif kind == 'sink_small':
        wl = ground - 130; k = ease((t - 0.6) / max(dur * 0.85, 1.5))
        liner(d, cx, wl + 170 * k, 0.75, tilt=-0.35 * k, hull=(232, 240, 248), funnels=1, lights=False, deck=(250, 252, 255))
        puff_cloud(d, cx + 80, wl - 200 + 120 * k, t, n=10, spread=160, col=(110, 106, 104))
        water(d, wl, t)
    elif kind == 'ruins':
        wl = ground - 60; d.rectangle([60, wl, W - 60, ground + 20], fill=(222, 196, 140))
        palace(d, cx, wl, 1.0, damage=1.0, flag=max(0.0, 1 - ease(t / 1.6)), t=t)
        puff_cloud(d, cx - 100, wl - 260, t, n=14, spread=300, col=(96, 92, 90))
        puff_cloud(d, cx + 160, wl - 200, t + 1.3, n=10, spread=200, col=(110, 104, 100))
    elif kind == 'consulate':
        sparkles(d, t, 18); wl = ground - 40
        d.rectangle([cx - 300, wl - 420, cx + 300, wl], fill=(214, 206, 190)); d.polygon([(cx - 330, wl - 420), (cx, wl - 540), (cx + 330, wl - 420)], fill=(170, 160, 146))
        for i in range(4): d.rectangle([cx - 250 + i * 140, wl - 360, cx - 190 + i * 140, wl - 260], fill=shade(WALL, 0.55))
        d.rectangle([cx - 50, wl - 170, cx + 50, wl], fill=(110, 76, 46))
        for i, c in enumerate(((0, 0, 0), (214, 30, 30), (240, 240, 240))):             # the German imperial flag of the time
            d.rectangle([cx + 300, wl - 600 + i * 30, cx + 440, wl - 570 + i * 30], fill=c)
        d.line([(cx + 300, wl - 600), (cx + 300, wl - 420)], fill=INK, width=6)
        x = W - 140 - min(1, t / 2.2) * 520
        person(d, x, wl - 34, 1.8, INK)
    elif kind == 'film':
        sparkles(d, t, 16)
        film_strip(d, VY0 + 170, 220, t)
        film_canister(d, cx - 220, ground - 200, 1.2); film_canister(d, cx + 200, ground - 170, 1.0)
        d.line([(0, ground - 30), (W, ground - 30)], fill=LINE, width=4)
    elif kind == 'proto':
        sparkles(d, t, 14)
        proto_camera(d, cx - 40, VY0 + 360, 1.2, t, flash=(t % 2.4) < 0.12 and t > 0.8)
        p = back((t - 0.9) / 0.4)
        if p > 0.02:
            d.rounded_rectangle([cx - 200 * p, ground - 120, cx + 200 * p, ground - 30], 22, fill=RED)
            if p > 0.8: text_c(d, (cx, ground - 75), '8 POUNDS', font('anton', 62), CREAM)
    elif kind == 'pixels':
        n = 10; size_ = 50; x0, y0 = cx - n * size_ / 2, VY0 + 70
        img_ = [[0] * n for _ in range(n)]
        for yy in range(n):                                                       # a blocky face, built pixel by pixel
            for xx in range(n):
                r_ = math.hypot(xx - 4.5, yy - 4.5); v = 0.85 if r_ < 4.2 else 0.25
                if yy in (3, 4) and xx in (3, 6): v = 0.1
                if yy == 7 and 3 <= xx <= 6: v = 0.15
                img_[yy][xx] = v
        k = min(1, t / max(dur * 0.85, 1.5)); shown = int(n * n * k)
        for i in range(shown):
            yy, xx = divmod(i, n); g = int(40 + 200 * img_[yy][xx])
            d.rectangle([x0 + xx * size_, y0 + yy * size_, x0 + (xx + 1) * size_ - 3, y0 + (yy + 1) * size_ - 3], fill=(g, g, g))
        d.rounded_rectangle([x0, ground - 110, x0 + n * size_, ground - 70], 20, fill=shade(BG1, 0.6))
        d.rounded_rectangle([x0, ground - 110, x0 + n * size_ * k, ground - 70], 20, fill=GOLD)
        text_c(d, (cx, ground - 20), 'SAVING TO TAPE... %d SEC' % int(23 * k), font('inter', 34), CREAM)
    elif kind == 'boardroom':
        d.rounded_rectangle([90, ground - 170, W - 90, ground - 120], 16, fill=(110, 70, 44)); d.rectangle([150, ground - 120, 190, ground], fill=(80, 50, 30)); d.rectangle([W - 190, ground - 120, W - 150, ground], fill=(80, 50, 30))
        for i, x in enumerate((210, 420, 660, 870)): boss(d, x, ground - 200, 2.1, mix(BLACK, BG1, 0.25 * (i % 2)))
        proto_camera(d, cx, ground - 230, 0.32, t)
        p = back((t - 0.6) / 0.4)
        if p > 0.02: bubble(d, 660, VY0 + 190, 600 * p, 260 * p, "THAT'S CUTE...|DON'T TELL ANYONE", 64 * p)
    elif kind == 'share':
        sparkles(d, t, 12); gy = VY0 + 340; r = 270; k = ease(t / 1.6)
        d.ellipse([cx - r, gy - r, cx + r, gy + r], fill=shade(BG1, 0.6))
        d.pieslice([cx - r, gy - r, cx + r, gy + r], -90, -90 + 324 * k, fill=GOLD)
        d.ellipse([cx - 120, gy - 120, cx + 120, gy + 120], fill=BG1 if False else shade(BG0, 1.4))
        text_c(d, (cx, gy), 'FILM', font('anton', 70), CREAM)
        film_canister(d, cx + 330, gy + 210, 0.6)
    elif kind == 'phones':
        sparkles(d, t, 12)
        n = int(1 + 9 * ease(t / max(dur * 0.7, 1.5)))
        for i in range(n):
            r_, c_ = divmod(i, 5); x = 150 + c_ * 195; y = VY0 + 170 + r_ * 320 + math.sin(t * 2 + i) * 6
            phone(d, x, y, 0.8, screen=mix(POP[i % len(POP)], CREAM, 0.35))
        film_canister(d, 980, ground - 80, 0.55 * (1 - ease(t / max(dur, 1.5)) * 0.6))
    elif kind == 'bankrupt':
        buildings(d, 120, ground, n=1, seed=3, scale=2.4)
        buildings(d, 560, ground, n=2, seed=9, scale=1.4)
        p = back((t - 0.8) / 0.35)
        if p > 0.02: img.alpha_composite(stamp('BANKRUPT', p), (int((cx - 330 + LAYOUT['vox']) * S), int((VY0 + 260 + LAYOUT['voy']) * S)))
    elif kind == 'app_sale':
        sparkles(d, t, 22)
        phone(d, cx, VY0 + 260, 1.35, screen=mix(GOLD, CREAM, 0.4))
        n = min(13, int(13 * ease((t - 0.5) / 1.6)))
        for i in range(n):
            x = 110 + (i % 7) * 145 + (70 if i >= 7 else 0); y = ground - 190 + (110 if i >= 7 else 0)
            person(d, x, y, 1.05, CREAM)
        if n >= 13: text_c(d, (cx, ground + 4), '13 EMPLOYEES', font('anton', 60), GOLD, stroke=5)
    elif kind == 'bulb':
        sparkles(d, t, 20)
        bulb(d, cx, VY0 + 300, 1.15, t)
    elif kind == 'follow_film':
        sparkles(d, t, 18)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 90 - bh / 2, cx + bw / 2, VY0 + 90 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 90), 'FOLLOW', font('anton', 96 * p), CREAM)
        film_strip(d, VY0 + 420, 200, t)
    elif kind == 'eiffel_sold':
        sparkles(d, t, 30)
        d.ellipse([cx - 360, VY0 + 40, cx + 360, ground + 40], fill=mix(BG1, GOLD, 0.12))           # searchlight glow
        eiffel(d, cx, ground - 20, 0.9)
        d.rectangle([60, ground - 20, W - 60, ground + 4], fill=LINE)
        p = back((t - 0.7) / 0.4)
        if p > 0.02: tag(d, cx + 200, VY0 + 300, (sc or {}).get('tag', 'SOLD'), t, p)
        if (sc or {}).get('police') and (t % 0.8) < 0.4:
            d.ellipse([100, ground - 140, 220, ground - 20], fill=(60, 120, 255)); d.ellipse([W - 220, ground - 140, W - 100, ground - 20], fill=RED)
    elif kind == 'conman':
        d.polygon([(cx - 60, VY0 - 20), (cx + 60, VY0 - 20), (cx + 360, ground + 30), (cx - 360, ground + 30)], fill=mix(BG1, CREAM, 0.14))   # spotlight
        conman(d, cx, ground + 20, 1.35, t)
    elif kind == 'newspaper':
        a = (1 - ease(t / 0.9)) * 6; sc_ = max(0.05, ease(t / 0.9))
        newspaper(d, cx, VY0 + 340, 0.95 * sc_, (sc or {}).get('head', 'THE TOWER|IS FALLING|APART?'))
    elif kind == 'meeting':
        d.ellipse([cx - 420, ground - 230, cx + 420, ground - 90], fill=(96, 70, 50))
        for i, (x, y) in enumerate(((180, ground - 230), (340, ground - 270), (540, ground - 290), (740, ground - 270), (900, ground - 230), (260, ground - 70))):
            person(d, x, y, 1.4, mix(INK, CREAM, 0.12 + 0.06 * (i % 2)))
        conman(d, cx, ground + 120, 0.6, t)
        for i in range(3): d.rounded_rectangle([cx - 220 + i * 170, ground - 190, cx - 120 + i * 170, ground - 140], 6, fill=(236, 230, 214))
        d.polygon([(cx - 260, VY0 + 30), (cx + 260, VY0 + 30), (cx + 220, VY0 + 120), (cx - 220, VY0 + 120)], fill=GOLD)   # chandelier
        for i in range(7): d.line([(cx - 220 + i * 73, VY0 + 120), (cx - 220 + i * 73, VY0 + 170)], fill=GOLD, width=5); d.ellipse([cx - 230 + i * 73, VY0 + 166, cx - 210 + i * 73, VY0 + 186], fill=CREAM)
    elif kind == 'secret':
        sparkles(d, t, 16)
        letter_envelope(d, cx, VY0 + 380, 1.2, open_k=0.0)
        p = back((t - 0.6) / 0.35)
        if p > 0.02: img.alpha_composite(stamp('TOP SECRET', p), (int((cx - 330 + LAYOUT['vox']) * S), int((VY0 + 300 + LAYOUT['voy']) * S)))
    elif kind == 'bribe':
        sparkles(d, t, 14)
        handshake(d, cx, VY0 + 360, 1.15, t)
        rng = random.Random(5)
        for i in range(int(9 * ease((t - 0.5) / 1.6))):
            x = cx + rng.uniform(-260, 260); y = VY0 + 120 + (i * 37 % 100) + math.sin(t * 2 + i) * 12
            banknote(d, x, y, 0.9, rng.uniform(-0.6, 0.6) + math.sin(t + i) * 0.1)
    elif kind == 'getaway':
        eiffel(d, 200, ground - 20, 0.55, gap=mix(BG0, BG1, 0.6))
        d.rectangle([0, ground - 20, W, ground + 4], fill=LINE)
        x = 420 + ease(t / max(dur * 0.9, 1.5)) * 420
        old_car(d, x, ground - 20, 1.0, t)
        for i in range(5):
            lx = ((i * 260 - t * 400) % (W + 300)) - 150; d.rectangle([lx, ground - 12, lx + 120, ground - 6], fill=GOLD)
    elif kind == 'red_flags':
        labels = (sc or {}).get('labels', ['AUTHORITY', 'SECRECY', 'URGENCY'])
        for i, lab in enumerate(labels):
            p = back((t - 0.4 - i * 0.6) / 0.4)
            if p > 0.02: red_flag(d, 130 + i * 320, ground - 100, p, t, lab)
    elif kind == 'slow_down':
        sparkles(d, t, 20)
        hourglass(d, cx, VY0 + 340, 150, 230, t, period=8.0)
        p = back((t - 0.8) / 0.35)
        if p > 0.02:
            d.rounded_rectangle([cx - 330 * p, ground - 120, cx + 330 * p, ground - 30], 45, fill=RED)
            if p > 0.8: text_c(d, (cx, ground - 75), 'SECRET + URGENT = SCAM', font('anton', 52), CREAM)
    elif kind == 'follow_noir':
        sparkles(d, t, 22)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 90 - bh / 2, cx + bw / 2, VY0 + 90 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 90), 'FOLLOW', font('anton', 96 * p), CREAM)
        eiffel(d, cx, ground - 20, 0.62)
    elif kind == 'photo':
        photo(img, sc['image'], t, dur, (70, VY0 + 30, W - 70, ground - 10), zoom=tuple(sc.get('zoom', (1.0, 1.14))), pan=tuple(sc.get('pan', (0.0, 0.0))), credit=sc.get('credit', ''))
    elif kind == 'poppies':
        sparkles(d, t, 20)
        barbed_wire(d, ground - 330, t)
        rng = random.Random(4)
        for i in range(16):
            x = 50 + i * 66 + rng.uniform(-14, 14); y = ground - 170 + rng.uniform(-40, 40)
            poppy(d, x, y, 0.9 + rng.uniform(-0.15, 0.2), t, i)
        d.rectangle([0, ground - 20, W, ground + 30], fill=(40, 80, 50))
    elif kind == 'alliances':
        sides = (sc or {}).get('sides', [['ALLIES', ['BRITAIN', 'FRANCE', 'RUSSIA']], ['CENTRAL POWERS', ['GERMANY', 'AUSTRIA-HUNGARY']]])
        for j, (title, members) in enumerate(sides):
            x = 290 + j * 500; p = back((t - 0.2 - j * 0.6) / 0.4)
            if p <= 0.02: continue
            col = (70, 140, 230) if j == 0 else RED
            card(d, x, VY0 + 80, 400 * p, 100 * p, title, col, CREAM, 50 * p)
            for i, mname in enumerate(members):
                q = back((t - 0.5 - j * 0.6 - i * 0.25) / 0.35)
                if q > 0.02: card(d, x, VY0 + 230 + i * 130, 380 * q, 100 * q, mname, CREAM, INK, 42 * q)
        if t > 1.6: text_c(d, (W / 2, VY0 + 340), 'VS', font('anton', 96), GOLD, stroke=6)
    elif kind == 'dominoes':
        labels = (sc or {}).get('labels', ['AUSTRIA', 'RUSSIA', 'GERMANY', 'FRANCE', 'BRITAIN'])
        n = len(labels); gap = (W - 200) / n
        for i, lab in enumerate(labels):
            k = ease((t - 0.6 - i * 0.45) / 0.45); ang = 1.2 * k
            domino(d, 130 + i * gap, ground - 40, 1.0, ang, lab, POP[i % len(POP)] if i else RED)
        d.rectangle([60, ground - 40, W - 60, ground - 30], fill=LINE)
    elif kind == 'swap':
        for j, (lab, sub_, col, inbound) in enumerate(((sc or {}).get('a', ['USA', 'JOINS', [70, 140, 230], True]), (sc or {}).get('b', ['RUSSIA', 'DROPS OUT', None, False]))):
            col = tuple(col) if col else RED
            k = ease((t - 0.3 - j * 1.0) / 0.9); x = 290 + j * 500
            y = VY0 + 300 + ((1 - k) * -220 if inbound else k * 140)
            alpha_col = col if inbound or k < 0.6 else mix(col, BG1, (k - 0.6) / 0.4)
            card(d, x, y, 400, 170, lab, alpha_col, CREAM, 80)
            text_c(d, (x, y + 150), sub_, font('anton', 54), GOLD if inbound else CREAM, stroke=5)
    elif kind == 'offensive':
        d.rectangle([80, VY0 + 60, W - 80, ground - 40], fill=mix(BG1, CREAM, 0.08))
        d.line([(cx, VY0 + 60), (cx, ground - 40)], fill=CREAM, width=6)
        text_c(d, (260, VY0 + 110), 'GERMANY', font('anton', 54), RED); text_c(d, (W - 260, VY0 + 110), 'ALLIES', font('anton', 54), (110, 170, 255))
        k = ease(t / 1.4); back_k = ease((t - 2.0) / 1.6)
        tip = 300 + 360 * k - 160 * back_k
        for i, yy in enumerate((VY0 + 260, VY0 + 420, VY0 + 580)):
            d.polygon([(140, yy - 34), (tip - 40, yy - 34), (tip - 40, yy - 70), (tip + 40, yy), (tip - 40, yy + 70), (tip - 40, yy + 34), (140, yy + 34)], fill=RED)
        if back_k > 0:
            for i, yy in enumerate((VY0 + 340, VY0 + 500)):
                bx = W - 140 - 360 * back_k
                d.polygon([(W - 140, yy - 30), (bx + 40, yy - 30), (bx + 40, yy - 64), (bx - 40, yy), (bx + 40, yy + 64), (bx + 40, yy + 30), (W - 140, yy + 30)], fill=(110, 170, 255))
    elif kind == 'armistice':
        sparkles(d, t, 16)
        m_ = 58 + 2 * ease(t / 1.4)
        clock_face(d, cx, VY0 + 300, 230, 11 if m_ >= 59.99 else 10, m_ % 60, ring=GOLD)
        p = back((t - 1.6) / 0.4)
        if p > 0.02:
            d.rounded_rectangle([cx - 300 * p, ground - 130, cx + 300 * p, ground - 40], 45, fill=RED)
            if p > 0.8: text_c(d, (cx, ground - 85), 'THE GUNS FALL SILENT', font('anton', 54), CREAM)
    elif kind == 'treaty':
        sparkles(d, t, 14)
        d.rectangle([cx - 300, VY0 + 40, cx + 300, ground - 40], fill=(236, 230, 214))
        text_c(d, (cx, VY0 + 110), 'TREATY OF', font('anton', 56), INK); text_c(d, (cx, VY0 + 180), 'VERSAILLES', font('anton', 80), INK)
        for i in range(8):
            y = VY0 + 270 + i * 44; d.line([(cx - 240, y), (cx + (240 if i % 3 else 140), y)], fill=shade(INK, 4.0), width=8)
        k = ease((t - 0.6) / 1.6)
        sx = cx - 200 + 300 * k; sy = ground - 160 + (math.sin(k * 20) * 10 if k < 1 else 0)
        d.line([(cx - 200, ground - 140), (sx, sy + 20)], fill=INK, width=6)
        d.polygon([(sx, sy + 20), (sx + 160, sy - 150), (sx + 176, sy - 134), (sx + 16, sy + 34)], fill=(240, 240, 240))
        if t > 1.2:
            p = back((t - 1.2) / 0.4); d.ellipse([cx + 140 - 60 * p, ground - 180 - 60 * p, cx + 140 + 60 * p, ground - 180 + 60 * p], fill=RED)
    elif kind == 'follow_ww1':
        sparkles(d, t, 20)
        p = 1 + 0.06 * math.sin(t * 6); bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 90 - bh / 2, cx + bw / 2, VY0 + 90 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 90), 'FOLLOW', font('anton', 96 * p), CREAM)
        rng = random.Random(8)
        for i in range(12):
            poppy(d, 70 + i * 86 + rng.uniform(-10, 10), ground - 190 + rng.uniform(-30, 30), 0.85, t, i)
        d.rectangle([0, ground - 20, W, ground + 30], fill=(40, 80, 50))
    elif kind == 'briefcase':
        sparkles(d, t, 20)
        briefcase(d, cx - 40, VY0 + 380, 1.2, t)
        p = back((t - 0.7) / 0.35)
        if p > 0.02: img.alpha_composite(stamp((sc or {}).get('stamp', 'TOP SECRET'), p), (int((cx - 330 + LAYOUT['vox']) * S), int((VY0 + 300 + LAYOUT['voy']) * S)))
    elif kind == 'med_map':
        d.rectangle([60, VY0 + 30, W - 60, ground - 10], fill=mix(LIQ, BG0, 0.3))
        hl = (sc or {}).get('highlight'); arr = [tuple(a) for a in (sc or {}).get('arrows', [])]
        med_map(d, 110, VY0 + 50, 0.95, highlight=hl, arrows=arr, t=t)
        if hl and (t % 1.0) < 0.5 and not arr: d.ellipse([110 + 407 * 0.95 - 110, VY0 + 50 + 520 * 0.95 - 70, 110 + 407 * 0.95 + 110, VY0 + 50 + 520 * 0.95 + 70], outline=GOLD, width=6)
    elif kind == 'disguise':
        d.polygon([(cx - 60, VY0 - 20), (cx + 60, VY0 - 20), (cx + 360, ground + 30), (cx - 360, ground + 30)], fill=mix(BG1, CREAM, 0.12))
        officer(d, cx - 60, ground + 20, 1.35)
        briefcase(d, cx + 250, ground - 120, 0.42, t, chain=False)
        for i in range(6): d.ellipse([cx + 60 + i * 22, ground - 250 + i * 18, cx + 80 + i * 22, ground - 238 + i * 18], outline=STEEL, width=4)
    elif kind == 'id_card':
        sparkles(d, t, 18)
        p = back(t / 0.5)
        if p > 0.02: id_card(d, cx, VY0 + 340, 1.15 * p, 'MAJOR|WILLIAM MARTIN', 'Royal Marines', t)
    elif kind == 'pocket_litter':
        sparkles(d, t, 14)
        items = [('LOVE LETTER', PAPER, -0.25), ('THEATRE TICKET', GOLD, 0.15), ('UNPAID BILL', mix(PAPER, RED, 0.25), -0.08), ('PHOTO OF "PAM"', (200, 210, 230), 0.22)]
        for i, (lab, col, a) in enumerate(items):
            p = back((t - 0.3 - i * 0.55) / 0.4)
            if p > 0.02: ticket(d, cx - 230 + (i % 2) * 460, VY0 + 170 + (i // 2) * 300 + math.sin(t * 2 + i) * 8, 1.3 * p, a, lab, col)
    elif kind == 'submarine':
        sparkles(d, t, 34); moon(d, 880, VY0 + 80, 50); wl = ground - 200
        submarine(d, cx - 160, wl, 1.0)
        k = ease((t - 0.8) / max(dur - 0.8, 1.5)); bx = cx + 160 + 260 * k
        d.ellipse([bx - 80, wl - 10, bx + 80, wl + 30], fill=(214, 140, 40)); d.ellipse([bx + 50, wl - 30, bx + 100, wl + 20], fill=INK)        # body in a life jacket
        water(d, wl + 10, t, dark=True)
        text_c(d, (W - 220, ground - 40), 'HUELVA →', font('anton', 54), GOLD, stroke=4)
    elif kind == 'copy':
        sparkles(d, t, 14)
        d.rectangle([cx - 380, VY0 + 80, cx - 40, ground - 120], fill=PAPER)
        for i in range(9): d.line([(cx - 340, VY0 + 160 + i * 44), (cx - 80, VY0 + 160 + i * 44)], fill=shade(INK, 3.5), width=7)
        text_c(d, (cx - 210, VY0 + 120), 'MOST SECRET', font('anton', 40), RED)
        if (t % 1.2) < 0.12: d.rectangle([60, VY0 + 30, W - 60, ground - 10], fill=mix(CREAM, BG1, 0.2))      # camera flash
        k = ease((t - 0.8) / 1.2)
        if k > 0:
            d.line([(cx, VY0 + 340), (cx + 160 * k, VY0 + 340)], fill=GOLD, width=12)
            d.polygon([(cx + 160 * k, VY0 + 310), (cx + 160 * k + 50, VY0 + 340), (cx + 160 * k, VY0 + 370)], fill=GOLD)
        if k > 0.9: card(d, cx + 300, VY0 + 340, 260, 120, 'BERLIN', RED, CREAM, 64)
    elif kind == 'beach_landing':
        sparkles(d, t, 14); wl = ground - 150
        d.polygon([(0, ground + 40), (0, wl - 30), (W, wl + 20), (W, ground + 40)], fill=(206, 176, 120))
        water(d, wl, t)
        for i in range(5):
            k = ease((t - i * 0.3) / max(dur * 0.8, 2)); landing_craft(d, 160 + i * 190, wl + 80 - k * 60 + (i % 2) * 40, 0.8, t)
        n = int(12 * ease((t - 1.2) / 2.0))
        for i in range(n): person(d, 100 + i * 80, wl - 40, 1.0, INK)
    elif kind == 'grave':
        sparkles(d, t, 18)
        d.rectangle([60, ground - 30, W - 60, ground + 10], fill=(70, 110, 70))
        gravestone(d, cx, ground - 30, 1.15, ['GLYNDWR MICHAEL', 'SERVED AS', 'MAJOR WILLIAM MARTIN', 'ROYAL MARINES'])
    elif kind == 'synod_throne':
        for i, x in enumerate((140, W - 140)): candle_stand(d, x, ground, 1.0, t, i)
        throne(d, cx, ground, 1.0)
        corpse_pope(d, cx, ground, 1.0, t, robed=(sc or {}).get('robed', True))
        if (sc or {}).get('deacon'): deacon(d, cx + 330, ground, 1.0, t)
        if (sc or {}).get('banner'):
            p = back((t - 0.6) / 0.4)
            if p > 0.02:
                d.rounded_rectangle([cx - 380 * p, ground - 110, cx + 380 * p, ground - 10], 30, fill=RED)
                if p > 0.8: text_c(d, (cx, ground - 60), (sc or {}).get('banner'), font('anton', 62), CREAM)
    elif kind == 'grave_dig':
        moon(d, 860, VY0 + 40, 60)
        d.polygon([(0, ground - 140), (W, ground - 180), (W, ground + 60), (0, ground + 60)], fill=(70, 46, 26))
        d.polygon([(220, ground - 150), (420, ground - 320), (620, ground - 160)], fill=(96, 64, 36))           # dug-up earth
        k = ease((t - 0.3) / 1.2)
        d.polygon([(380, ground - 60), (840, ground - 60), (800, ground + 30), (420, ground + 30)], fill=(90, 56, 30))      # coffin
        lid_y = ground - 60 - 240 * k
        d.polygon([(380, lid_y - 20 * k), (840, lid_y), (840, lid_y + 26), (380, lid_y + 26 - 20 * k)], fill=(120, 76, 40))
        if k > 0.5: skull(d, 470, ground - 70, 0.7)
        d.line([(160, ground - 520), (250, ground - 150)], fill=(150, 120, 90), width=12); d.polygon([(230, ground - 180), (290, ground - 160), (270, ground - 80), (210, ground - 100)], fill=STEEL)   # shovel
        for i in range(3):
            d.rectangle([60 + i * 80, ground - 380 - i * 30, 110 + i * 80, ground - 150], fill=(150, 140, 126)); d.pieslice([60 + i * 80, ground - 410 - i * 30, 110 + i * 80, ground - 350 - i * 30], 180, 360, fill=(150, 140, 126))
    elif kind == 'verdict':
        d.rounded_rectangle([cx - 300, ground - 160, cx + 300, ground - 60], 20, fill=(110, 70, 36))
        hit = (t % 1.1) < 0.12 and t > 0.3
        ang = -0.9 + 0.9 * ease(((t - 0.3) % 1.1) / 0.25) if t > 0.3 else -0.9
        gavel(d, cx + 40, ground - 330 + (10 if hit else 0), 1.4, ang)
        if hit:
            for i in range(8):
                a = i * math.pi / 4; d.line([(cx + math.cos(a) * 60, ground - 170 + math.sin(a) * 30), (cx + math.cos(a) * 160, ground - 170 + math.sin(a) * 80)], fill=GOLD, width=8)
        p = back((t - 0.5) / 0.35)
        if p > 0.02: img.alpha_composite(stamp('GUILTY', p), (int((cx - 330 + LAYOUT['vox']) * S), int((VY0 + 80 + LAYOUT['voy']) * S)))
    elif kind == 'tiber':
        wl = ground - 240
        for i, x in enumerate((-40, 360, 760)):                                  # an old stone bridge
            d.rectangle([x, wl - 230, x + 360, wl - 170], fill=(150, 126, 96)); d.pieslice([x + 60, wl - 190, x + 300, wl + 60], 180, 360, fill=mix(BG1, BG0, 0.5))
        water(d, wl, t)
        k = ease((t - 0.4) / 1.0)
        if k < 1:
            y = VY0 + 40 + (wl - VY0 - 40) * k; d.ellipse([cx - 70, y - 30, cx + 70, y + 30], fill=(110, 96, 80))
        else:
            r = 60 + ((t - 1.4) * 160) % 260
            d.ellipse([cx - r * 1.8, wl + 30 - r * 0.25, cx + r * 1.8, wl + 30 + r * 0.25], outline=mix(LIQ, CREAM, 0.7), width=6)
            d.polygon([(cx - 120, wl + 40), (cx - 20, wl + 20), (cx + 80, wl + 50), (cx - 10, wl + 70)], fill=ROBE_R)          # robes left floating
    elif kind == 'revolt':
        for i in range(8):
            x = 90 + i * 128; b = abs(math.sin(t * 4 + i)) * 14
            person(d, x, ground - 40 - b, 1.7, INK)
            if i % 2 == 0:
                d.line([(x + 30, ground - 90 - b), (x + 46, ground - 300 - b)], fill=(120, 76, 40), width=9)
                fk = 1 + 0.25 * math.sin(t * 14 + i)
                d.ellipse([x + 26, ground - 360 * (0.95 + 0.05 * fk) - b, x + 66, ground - 290 - b], fill=(255, 170, 60))
        if t > 1.4:
            p = ease((t - 1.4) / 0.4); x0, x1, y0 = cx - 220, cx + 220, VY0 + 40
            d.rectangle([x0, y0, x1, y0 + 360 * p], fill=mix(BG0, INK, 0.5))
            if p > 0.9:                                                          # Pope Stephen, alive, behind bars
                person(d, cx, y0 + 330, 2.6, ROBE_W)
                d.polygon([(cx - 40, y0 + 160), (cx - 30, y0 + 70), (cx, y0 + 40), (cx + 30, y0 + 70), (cx + 40, y0 + 160)], fill=GOLD)
            for i in range(7): d.rectangle([x0 + 20 + i * 64, y0, x0 + 34 + i * 64, y0 + 360 * p], fill=STEEL)
    elif kind.startswith('cw_'):
        {'cw_body': cw_body, 'cw_hand': cw_hand, 'cw_vc': cw_vc, 'cw_swim': cw_swim, 'cw_tunnel': cw_tunnel}[kind](d, t, dur, sc or {}, img)
    elif kind.startswith('rg_'):
        {'rg_dial': rg_dial, 'rg_lip': rg_lip, 'rg_smile': rg_smile, 'rg_bone': rg_bone, 'rg_grave': rg_grave, 'rg_win': rg_win, 'rg_laws': rg_laws}[kind](d, t, dur, sc or {}, img)
    elif kind.startswith('gg_'):
        {'gg_blast': gg_blast, 'gg_flight': gg_flight, 'gg_brain': gg_brain}[kind](d, t, dur, sc or {}, img)
    elif kind.startswith('tl_'):
        {'tl_chart': tl_chart, 'tl_coins': tl_coins, 'tl_scale': tl_scale, 'tl_virus': tl_virus}[kind](d, t, dur, sc or {}, img)
    elif kind.startswith('pig_'):
        pig_war_visual(d, kind, t, dur, sc or {}, img)
    elif kind == 'jp_map':
        jp_map(d, t, sc or {})
    elif kind == 'blast':
        blast(d, t, sc or {}, img)
    elif kind == 'certificate':
        certificate(d, t, sc or {}, img)
    elif kind == 'lifeline':
        lifeline(d, t, sc or {}, img)
    elif kind == 'follow':
        p = 1 + 0.06 * math.sin(t * 6)
        bw, bh = 560 * p, 150 * p
        d.rounded_rectangle([cx - bw / 2, VY0 + 280 - bh / 2, cx + bw / 2, VY0 + 280 + bh / 2], int(bh / 2), fill=RED)
        text_c(d, (cx, VY0 + 280), 'FOLLOW', font('anton', 96 * p), CREAM)
        emu(d, cx - 300, ground, 0.9, t, face=1); emu(d, cx + 300, ground, 0.9, t + 0.5, face=-1)

_stamp = {}
def stamp(word, p):
    PW, PH = int(660 * S), int(220 * S)
    if word not in _stamp:
        im = Image.new('RGBA', (PW, PH), (0, 0, 0, 0)); d = SD(ImageDraw.Draw(im))
        d.rounded_rectangle([10, 10, 650, 210], 18, outline=RED, width=14)
        text_c(d, (330, 112), word, font('anton', 140), RED)
        _stamp[word] = im.rotate(-8, resample=Image.BICUBIC)
    im = _stamp[word]
    s = max(0.05, 1.8 - 0.8 * p)
    big = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))))
    out = Image.new('RGBA', (PW, PH), (0, 0, 0, 0))
    if s >= 1:
        x0, y0 = (big.width - PW) // 2, (big.height - PH) // 2
        out.alpha_composite(big.crop((x0, y0, x0 + PW, y0 + PH)))
    else:
        out.alpha_composite(big, ((PW - big.width) // 2, (PH - big.height) // 2))
    return out

def count_text(big, p):
    m = re.fullmatch(r'([\d,]+)(.*)', big)
    if not m: return big
    n = int(m.group(1).replace(',', ''))
    if n < 10: return big                      # tiny numbers look odd counting up
    if ',' not in m.group(1) and 1000 <= n <= 2100 and not m.group(2): return big   # a year, not a quantity
    v = int(round(n * ease(p)))
    return (f'{v:,}' if ',' in m.group(1) else str(v)) + m.group(2)

def chunks(d, words):
    """Split words into single-line groups that fit the screen width."""
    maxw = LAYOUT['cw']
    f = font('anton', LAYOUT['cap']); out, cur = [], []
    for i, w in enumerate(words):
        test = ' '.join(words[j].upper() for j in cur + [i])
        if cur and (d.textlength(test, font=f) > maxw or len(cur) >= LAYOUT['cn']):
            out.append(cur); cur = []
        cur.append(i)
    return out + [cur]

def caption(d, words, times, t):
    """Show the current line of words, current word highlighted."""
    cur = max([i for i, (a, _) in enumerate(times) if a <= t] or [0])
    chunk = next(c for c in chunks(d, words) if cur in c)
    size = LAYOUT['cap']
    if LAYOUT.get('fast'):
        size = int(size * (1.28 - 0.28 * ease((t - times[chunk[0]][0]) / 0.14)))   # each new chunk pops in
        fb = font('anton', LAYOUT['cap']); wb = d.textlength(' '.join(words[i].upper() for i in chunk), font=fb)
        size = min(size, int(LAYOUT['cap'] * 1020 / max(wb, 1)))                    # but never wider than the screen
    f = font('anton', size)
    widths = [d.textlength(words[i].upper() + ' ', font=f) for i in chunk]
    x = LAYOUT['cx'] - (sum(widths) - d.textlength(' ', font=f)) / 2; y = LAYOUT['cy']
    for i, w in zip(chunk, widths):
        d.text((x, y), words[i].upper(), font=f, fill=GOLD if i == cur else CREAM, anchor='lm', stroke_width=(7 if LAYOUT.get('lower') else 9) if LAYOUT.get('fast') else 7, stroke_fill=INK)
        x += w

# ---------- main ----------
# ----- cinematic full-screen images (documentary style) -----
_graded, _cine_fx = {}, {}
def graded(path, colour):
    """Load an image and give it the palette's film grade: dark shadows, warm highlights (cached)."""
    key = (path, colour, BG0, GOLD)
    if key not in _graded:
        im = np.asarray(Image.open(os.path.join(HERE, path)).convert('RGB'), np.float32) / 255
        g = (im @ np.array([0.299, 0.587, 0.114], np.float32))[..., None]
        g = np.clip((g - 0.04) / 0.92, 0, 1) ** 1.1                              # a little more contrast
        lo, hi = np.array(BG0, np.float32) * 0.6, np.array(mix(CREAM, GOLD, 0.25), np.float32)
        duo = lo + (hi - lo) * g
        out = duo * (1 - colour) + im * 255 * colour
        _graded[key] = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
    return _graded[key]

def cine_overlays():
    """Vignette and caption shade (one layer) plus a few grain layers, at full output size."""
    if 'vig' not in _cine_fx:
        RW, RH = FW * S, FH * S
        yy, xx = np.mgrid[0:RH // 4, 0:RW // 4].astype(np.float32)
        u, v = xx / (RW / 4) - 0.5, yy / (RH / 4) - 0.5
        r = np.sqrt((u / 0.62) ** 2 + (v / 0.7) ** 2)
        a = np.clip((r - 0.55) / 0.55, 0, 1) ** 1.4 * 215
        if LAYOUT.get('lower'):                                                   # soft band behind lower captions
            top = np.exp(-(((yy / (RH / 4)) - LAYOUT['cy'] / FH) / 0.06) ** 2) * 120 + np.clip(1 - (yy / (RH / 4)) / 0.2, 0, 1) * 90
        else:
            top = np.clip(1 - (yy / (RH / 4)) / 0.36, 0, 1) ** 1.3 * 170                # darker behind the captions
        bot = np.clip(((yy / (RH / 4)) - 0.78) / 0.22, 0, 1) ** 1.5 * 150
        alpha = np.clip(a + top + bot, 0, 235).astype(np.uint8)
        vig = np.zeros((RH // 4, RW // 4, 4), np.uint8); vig[..., :3] = np.array(BG0) // 3; vig[..., 3] = alpha
        _cine_fx['vig'] = Image.fromarray(vig, 'RGBA').resize((RW, RH), Image.BILINEAR)
        rng = np.random.default_rng(7); grains = []
        for _ in range(4):
            n = rng.integers(0, 255, (RH // 2, RW // 2), dtype=np.uint8)
            g = np.zeros((RH // 2, RW // 2, 4), np.uint8); g[..., 0] = g[..., 1] = g[..., 2] = n; g[..., 3] = 22
            grains.append(Image.fromarray(g, 'RGBA').resize((RW, RH), Image.NEAREST))
        _cine_fx['grain'] = grains
    return _cine_fx['vig'], _cine_fx['grain']

_cutouts = {}
def cutout(path, colour=0.35):
    """Cut a subject off pale paper (e.g. Duerer's hare) using brightness, graded like the scenes."""
    key = (path, colour, BG0, GOLD)
    if key not in _cutouts:
        raw = np.asarray(Image.open(os.path.join(HERE, path)).convert('RGB'), np.float32)
        edge = np.concatenate([raw[:60].reshape(-1, 3), raw[-60:].reshape(-1, 3), raw[:, :60].reshape(-1, 3), raw[:, -60:].reshape(-1, 3)])
        dist = np.sqrt(((raw - np.median(edge, axis=0)) ** 2).sum(-1))           # colour distance from the paper
        m_ = dist > 45; mh, mw = m_.shape; e = int(min(mh, mw) * 0.05)
        m_[:e] = m_[-e:] = False; m_[:, :e] = m_[:, -e:] = False                # ignore the scan's border
        mask = Image.fromarray((m_ * 255).astype(np.uint8))
        mask = mask.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(21)).filter(ImageFilter.MinFilter(17))   # drop specks, fill holes
        alpha = mask.filter(ImageFilter.GaussianBlur(2.5))
        rgb = graded(path, colour).convert('RGBA'); rgb.putalpha(alpha)
        sig = np.asarray(alpha) > 90
        rows, cols = np.where(sig.any(1))[0], np.where(sig.any(0))[0]
        h_ = rows[-1] - rows[0]
        box = (cols[0], rows[0], cols[-1], rows[0] + int(h_ * 0.9))       # trim the artist's monogram below
        spr = rgb.crop(box); spr.thumbnail((700, 700), Image.LANCZOS)
        _cutouts[key] = (spr, spr.transpose(Image.FLIP_LEFT_RIGHT))
    return _cutouts[key]

def swarm(img, sc, lt):
    """Animate many copies of a cut-out subject: 'gather' fills rows, 'charge' runs at the camera."""
    spr, spr_f = cutout(sc['sprite'], sc.get('colour', 0.35))
    n, mode = sc.get('swarm', 30), sc.get('mode', 'charge')
    RW, RH = FW * S, FH * S; rng = random.Random(11); items = []
    for i in range(n):
        st = i * sc.get('stagger', 0.06); u = rng.random(); flip = rng.random() < 0.5
        if lt < st: continue
        if mode == 'gather':
            depth = rng.uniform(0.25, 1.0); x = rng.uniform(0.05, 0.95) * RW
            y = (0.48 + 0.42 * depth) * RH; sz = (0.07 + 0.16 * depth) * RW * min(1, (lt - st) / 0.25)
            hop = abs(math.sin((lt - st) * 6 + i)) * 0.012 * RH * depth
        else:
            k = min(1.0, (lt - st) / sc.get('run', 1.6)); depth = 0.15 + 0.85 * k ** 1.6
            x = (0.5 + (u - 0.5) * (0.4 + 1.3 * depth)) * RW
            y = (0.5 + 0.42 * depth) * RH; sz = (0.05 + 0.32 * depth) * RW
            hop = abs(math.sin((lt - st) * 9 + i)) * 0.03 * RH * depth
        items.append((y, x, sz, hop, flip))
    for y, x, sz, hop, flip in sorted(items):                                  # far ones first
        if sz < 4: continue
        src = spr_f if flip else spr; w_ = int(sz); h_ = int(sz * src.height / src.width)
        im = src.resize((w_, h_), Image.BILINEAR)
        img.alpha_composite(im, (int(x - w_ / 2), int(y - h_ - hop)))

def cinema(img, sc, lt, tt):
    """Fill the frame with a graded image, moving the camera from focus f0 to f1 while zooming."""
    src = graded(sc['image'], sc.get('colour', 0.0)); sw, sh = src.size
    RW, RH = FW * S, FH * S; ar = RW / RH
    k = ease(lt / max(sc['dur'], 1.0))
    z0, z1 = sc.get('zoom', (1.0, 1.15)); z = (z0 + (z1 - z0) * k) * (1 + (0.02 if LAYOUT.get('safe') else 0.06) * (1 - ease(lt / 0.25)))
    (fx0, fy0), (fx1, fy1) = sc.get('f0', (0.5, 0.5)), sc.get('f1', sc.get('f0', (0.5, 0.5)))
    fx, fy = fx0 + (fx1 - fx0) * k, fy0 + (fy1 - fy0) * k
    cw = min(sw, sh * ar) / z; ch = cw / ar
    cx_ = min(max(fx * sw, cw / 2), sw - cw / 2); cy_ = min(max(fy * sh, ch / 2), sh - ch / 2)
    frame = src.crop((int(cx_ - cw / 2), int(cy_ - ch / 2), int(cx_ + cw / 2), int(cy_ + ch / 2))).resize((RW, RH), Image.BICUBIC)
    I2S = lambda fx, fy: ((fx * sw - (cx_ - cw / 2)) / cw * FW, (fy * sh - (cy_ - ch / 2)) / ch * FH)
    if sc.get('shake'):
        sh = int(math.sin(lt * 47) * 10 * S * sc['shake']); frame = frame.transform(frame.size, Image.AFFINE, (1, 0, sh, 0, 1, int(math.cos(lt * 39) * 8 * S * sc['shake'])))
    img.paste(frame, (0, 0))
    if sc.get('sprite'): swarm(img, sc, lt)
    if sc.get('flash') is not None and 0 <= lt - sc['flash'] < 0.16:
        img.alpha_composite(Image.new('RGBA', img.size, (255, 246, 220, int(230 * (1 - (lt - sc['flash']) / 0.16)))))
    if BOKEH: bokeh(img, tt)
    vig, grains = cine_overlays()
    img.alpha_composite(vig); img.alpha_composite(grains[int(tt * 24) % len(grains)])
    if sc.get('trace') or sc.get('marks'): cine_marks(img, sc, lt, I2S)
    if sc.get('counter'):                                               # a big number counting up (days, miles...)
        cn = sc['counter']; k_ = ease((lt - cn.get('t0', 0.2)) / max(0.1, cn.get('t1', 3.0) - cn.get('t0', 0.2)))
        val = int(round(cn['from'] + (cn['to'] - cn['from']) * k_)); pfx = cn.get('prefix', '')
        lay = Image.new('RGBA', img.size, (0, 0, 0, 0)); ld = SD(ImageDraw.Draw(lay)); yc = cn.get('y', 560 if LAYOUT.get('lower') else 1250)
        ld.rounded_rectangle([W / 2 - 330, yc - 140, W / 2 + 330, yc + 115], 40, fill=INK + (200,))
        if cn.get('fmt') == 'clock':                                       # minutes since midnight -> 11:40 PM
            hh, mm = (val // 60) % 24, val % 60; shown = f"{(hh % 12) or 12}:{mm:02d} {'AM' if hh < 12 else 'PM'}"
        else:
            shown = f'{pfx}{val:,}'
        text_c(ld, (W / 2, yc - 40), shown, font('anton', 140), (RED if cn.get('alarm') else GOLD) + (255,), stroke=6)
        lab_ = cn.get('label', 'DAYS'); lab_ = lab_.replace('DAYS', 'DAY') if val == 1 else lab_
        if lab_ == 'auto-date': lab_ = 'APRIL 15, 1912' if val >= 1440 else 'APRIL 14, 1912'
        text_c(ld, (W / 2, yc + 78), lab_, font('anton', 42), CREAM + (255,))
        img.alpha_composite(lay)
    for i, (gx, gy) in enumerate(sc.get('glows', [])):
        x, y = I2S(gx, gy); k = ease((lt - 0.3 - i * 0.08) / 0.8) * (0.75 + 0.25 * math.sin(lt * 4 + i))
        if k > 0: glow_at(img, None, x, y, 120 * (0.6 + 0.4 * k), k)
    if sc.get('stamp'):
        p = back((lt - 0.35) / 0.35)
        if p > 0.02: img.alpha_composite(stamp(sc['stamp'], p), (int((W / 2 - 330) * S), int(1050 * S)))
    if sc.get('banner'):
        p = back((lt - 0.5) / 0.4)
        if p > 0.02:
            d = SD(ImageDraw.Draw(img)); cxm = W / 2
            by = 330 if LAYOUT.get('lower') else (1300 if LAYOUT.get('safe') else 1475)
            bw = min(480, d.textlength(sc['banner'], font=font('anton', 66)) / 2 + 50)
            d.rounded_rectangle([cxm - bw * p, by - 55, cxm + bw * p, by + 55], 34, fill=RED)
            if p > 0.8: text_c(d, (cxm, by), sc['banner'], font('anton', 66), CREAM)

_glow_sprites = {}
def glow_sprite(col, r):
    """A soft round light of colour col and radius r (real pixels), fading to transparent."""
    key = (col, r)
    if key not in _glow_sprites:
        yy, xx = np.mgrid[-r:r, -r:r]; a = np.clip(1 - np.sqrt(xx ** 2 + yy ** 2) / r, 0, 1) ** 2.2 * 120
        arr = np.zeros((2 * r, 2 * r, 4), np.uint8); arr[..., :3] = col; arr[..., 3] = a.astype(np.uint8)
        _glow_sprites[key] = Image.fromarray(arr, 'RGBA')
    return _glow_sprites[key]

def bokeh(img, tt):
    """Soft coloured lights drifting slowly behind everything."""
    for i, col in enumerate(BOKEH * 2):
        r = int((260 + 90 * (i % 3)) * S)
        x = (0.5 + 0.42 * math.sin(tt * 0.11 + i * 1.9)) * FW * S; y = (0.5 + 0.40 * math.cos(tt * 0.08 + i * 2.7)) * FH * S
        img.alpha_composite(glow_sprite(col, r), (int(x - r), int(y - r)))

def compose(base, sc, lt, frac, tt=None):
    """Draw one frame: the scene's visual, kicker, headline, sub line, caption and progress bar."""
    img = base.copy()
    if BOKEH: bokeh(img, tt if tt is not None else frac * 100)
    raw = ImageDraw.Draw(img); d = SD(raw)
    L = LAYOUT; tx = L['tx']
    if sc['visual'] == 'cinema':
        cinema(img, sc, lt, tt if tt is not None else frac * 100); raw = ImageDraw.Draw(img); d = SD(raw)
    elif sc['visual'] == 'geo_map':
        geo_map(img, sc, lt, tt if tt is not None else frac * 100); raw = ImageDraw.Draw(img); d = SD(raw)
    elif sc['visual'] == 'pw_map':
        pw_map(img, sc, lt, tt if tt is not None else frac * 100); raw = ImageDraw.Draw(img); d = SD(raw)
    elif L.get('fast'):
        layer = Image.new('RGBA', img.size, (0, 0, 0, 0))
        visual(SD(ImageDraw.Draw(layer), L['vox'], L['voy']), sc['visual'], lt, sc['dur'], layer, sc)
        z = (1.0 + 0.04 * ease(lt / max(sc['dur'], 1.0)) + 0.02 * (1 - ease(lt / 0.25))) if L.get('safe') else \
            1.12 + 0.08 * ease(lt / max(sc['dur'], 1.0)) + 0.07 * (1 - ease(lt / 0.25))     # bigger, slow push-in, punch on each cut
        y0, y1 = int((VY0 - 120 + L['voy']) * S), int((VY1 + 90 + L['voy']) * S); w, h = FW * S, y1 - y0
        band = layer.crop((0, y0, w, y1)); cw_, ch_ = w / z, h / z
        band = band.crop((int((w - cw_) / 2), int((h - ch_) / 2), int((w + cw_) / 2), int((h + ch_) / 2))).resize((w, h), Image.BICUBIC)
        layer2 = Image.new('RGBA', img.size, (0, 0, 0, 0)); layer2.paste(band, (0, y0))
        img.alpha_composite(layer2); raw = ImageDraw.Draw(img); d = SD(raw)
    else:
        visual(SD(raw, L['vox'], L['voy']), sc['visual'], lt, sc['dur'], img, sc)
    if not L.get('fast'):
        # kicker pill
        if sc['kicker']:
            f = font('inter', 40); tw = d.textlength(sc['kicker'], font=f)
            a = ease(lt / 0.3)
            d.rounded_rectangle([tx - tw / 2 - 30, L['ky'] - 36, tx + tw / 2 + 30, L['ky'] + 36], 36, fill=RED + (int(255 * a),))
            text_c(d, (tx, L['ky']), sc['kicker'], f, CREAM + (int(255 * a),))
        # big headline: pops in, numbers count up
        p = back(lt / 0.45)
        big = count_text(sc['big'], lt / 0.9) if sc.get('count', True) else sc['big']
        size = 230 if len(sc['big']) <= 6 else (175 if len(sc['big']) <= 9 else 140)
        text_c(d, (tx, L['by']), big, font('anton', size * max(p, 0.05)), GOLD, stroke=8)
        text_c(d, (tx, L['sy']), sc['sub'], font('inter', 50 if len(sc['sub']) <= 30 else 40), CREAM + (int(255 * ease((lt - 0.2) / 0.4)),))
    if lt < sc['dur'] - GAP + 0.1:
        caption(d, sc['words'], sc['times'], lt)
    # progress bar
    d.rectangle([0, FH - 10, FW * frac, FH], fill=GOLD)
    return img


def main(script_path, out_path):
    global GAP, SMOOTH
    spec = json.load(open(script_path))
    GAP = spec.get('gap', 0.35); SMOOTH = spec.get('smooth', False); PRON.update(spec.get('pron', {}))
    set_palette(spec.get('palette', {}))
    set_layout(spec.get('layout', 'tall'), spec)
    tmp = tempfile.mkdtemp()
    voice, speed = spec.get('voice', 'mb-us2'), spec.get('speed', 150)
    scenes, clips = [], []
    for i, sc in enumerate(spec['scenes']):
        p = os.path.join(tmp, f's{i}.wav'); wt = tts(sc['say'], voice, speed, p)
        a, st = load_wav(p, with_start=True); clips.append(a)
        dur = len(a) / SR
        words = sc['say'].split()
        if wt and len(wt) == len(words):                  # real word timings from the voice
            times = [(max(0.0, x - st), max(0.0, y - st)) for x, y in wt]
        else:                                              # fall back to spreading words by length
            w = np.array([len(re.sub(r'\W', '', x)) + 2 for x in words], float)
            edges = np.concatenate([[0], np.cumsum(w) / w.sum() * dur]); times = list(zip(edges[:-1], edges[1:]))
        scenes.append(dict(sc, dur=dur + GAP, words=words, times=times))
    total = sum(s['dur'] for s in scenes) + 0.6
    n = int(total * SR)
    voice_track = np.zeros(n, np.float32); sfx = np.zeros(n, np.float32)
    t0 = 0.0; wh = whoosh()
    for s, a in zip(scenes, clips):
        k = int(t0 * SR); voice_track[k:k + len(a)] += a[:n - k]
        j = max(k - len(wh) // 2, 0); sfx[j:j + len(wh)] += wh[:n - j]
        s['t0'] = t0; t0 += s['dur']
    if spec.get('style') == 'fast':                 # a deep boom under the opening line
        bt = np.arange(int(0.9 * SR)) / SR; boom = (np.sin(2 * math.pi * (60 - 25 * bt) * bt) * np.exp(-bt * 4.5) * 0.55).astype(np.float32)
        sfx[:len(boom)] += boom[:n]
    voice_track /= max(np.abs(voice_track).max(), 1e-6) / 0.9
    # clean up the voice on its own: cut rumble, lift the consonants, even out the level
    vin, vout = os.path.join(tmp, 'voice.f32'), os.path.join(tmp, 'voice_fx.f32')
    voice_track.tofile(vin)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(SR), '-ac', '1', '-i', vin,
                    '-af', VOICE_FX_NEURAL if voice.startswith('kokoro:') else VOICE_FX_ROBOT,
                    '-f', 'f32le', '-ar', str(SR), '-ac', '1', vout], check=True)
    voice_track = np.fromfile(vout, np.float32)[:n]
    voice_track = np.pad(voice_track, (0, n - len(voice_track)))
    voice_track /= max(np.abs(voice_track).max(), 1e-6) / 0.95
    # duck the music while the voice is talking
    talk = np.clip(envelope(voice_track, int(0.25 * SR)) * 12, 0, 1)
    mix = voice_track + music_bed(n) * (1 - 0.7 * talk) + sfx
    wav = os.path.join(tmp, 'mix.f32')
    np.clip(mix, -1, 1).astype(np.float32).tofile(wav)

    bases = base_frames(); pal_key = json.dumps(scene_palette(spec, {}), sort_keys=True)
    wipe = spec.get('transitions', False)
    enc = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{FW * S}x{FH * S}', '-r', str(FPS), '-i', '-',
                            '-f', 'f32le', '-ar', str(SR), '-ac', '1', '-i', wav,
                            '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11',
                            '-c:v', 'libx264', '-preset', 'medium', '-crf', str(LAYOUT['crf']),
                            *(['-maxrate', LAYOUT['maxrate'], '-bufsize', '12M'] if LAYOUT.get('maxrate') else []), '-profile:v', 'high', '-pix_fmt', 'yuv420p',
                            '-c:a', 'aac', '-b:a', '256k', '-ar', '48000', '-shortest', '-movflags', '+faststart', out_path],
                           stdin=subprocess.PIPE)
    nf = int(total * FPS)
    for fi in range(nf):
        t = fi / FPS
        sc = next((s for s in scenes if s['t0'] <= t < s['t0'] + s['dur']), scenes[-1])
        lt = t - sc['t0']
        key = json.dumps(scene_palette(spec, sc), sort_keys=True)
        if key != pal_key:                                   # this scene has its own colours
            set_palette(scene_palette(spec, sc)); bases = base_frames(3); pal_key = key
        img = compose(bases[fi % len(bases)], sc, lt, t / total, t)
        if wipe and sc is not scenes[0] and lt < 0.28:        # a colour bar sweeps off to reveal the scene
            k = ease(lt / 0.28); dr = ImageDraw.Draw(img); x0 = FW * S * k
            dr.rectangle([x0, 0, FW * S, FH * S], fill=GOLD); dr.rectangle([x0, 0, x0 + 18 * S, FH * S], fill=RED)
        # fade in/out of the whole video
        frame = img.convert('RGB')
        fade = min(1.0, (total - t) / 0.3) if LAYOUT.get('fast') else min(1.0, t / 0.4, (total - t) / 0.5)
        if fade < 1: frame = Image.fromarray((np.asarray(frame, np.float32) * max(fade, 0)).astype(np.uint8))
        enc.stdin.write(frame.tobytes())
        if fi % (FPS * 5) == 0: print(f'  {t:5.1f}s / {total:.1f}s', flush=True)
    enc.stdin.close(); enc.wait()
    print(f'Done: {out_path} ({total:.1f}s)')

if __name__ == '__main__':
    args = sys.argv[1:]
    if '--scale' in args:                       # --scale 1 = 1080p, 2 = 4K (default); whole numbers only
        i = args.index('--scale'); S = int(args[i + 1]); del args[i:i + 2]
    main(args[0], args[1])
