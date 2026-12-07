"""3 s synthesized SFX: charge-up riser, impact boom at f33 (1.375 s), aura roar after."""
import sys, wave
import numpy as np
SR = 48000; T = 3.0; n = int(SR * T); t = np.arange(n) / SR
rng = np.random.default_rng(3)
noise = rng.standard_normal(n)
def lp(x, a):  # one-pole lowpass, a in (0,1)
    y = np.empty_like(x); acc = 0.0
    for i, v in enumerate(x): acc += a * (v - acc); y[i] = acc
    return y
hit = 33 / 24
pre = t < hit
# riser: rising sine sweep + filtered noise swell
f = 110 + 700 * np.clip(t / hit, 0, 1) ** 2
riser = np.sin(2 * np.pi * np.cumsum(f) / SR) * 0.25 + lp(noise, 0.08) * 0.8
riser *= np.clip(t / hit, 0, 1) ** 2 * pre
# impact: pitch-dropping boom + noise crack
tt = np.clip(t - hit, 0, None); on = t >= hit
boom = np.sin(2 * np.pi * np.cumsum(60 + 140 * np.exp(-tt * 18)) / SR) * np.exp(-tt * 3.2) * on
crack = noise * np.exp(-tt * 25) * on * 0.6
# aura roar: low rumble + shimmering noise
roar = (lp(noise, 0.02) * 4 + np.sin(2 * np.pi * 48 * t) * 0.3) * on * (1 - np.exp(-tt * 6)) * 0.6
shimmer = lp(noise, 0.5) * 0.12 * on * (0.6 + 0.4 * np.sin(2 * np.pi * 9 * t))
mix = riser + boom * 1.2 + crack + roar + shimmer
mix = np.tanh(mix * 1.4)
mix *= np.minimum(1, (T - t) / 0.15)  # tail fade
mix = mix / np.abs(mix).max() * 0.89
st = np.stack([mix, mix], 1)
with wave.open(sys.argv[1], 'wb') as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((st * 32767).astype('<i2').tobytes())
