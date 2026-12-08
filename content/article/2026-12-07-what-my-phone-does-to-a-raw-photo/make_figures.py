"""Compare a phone DNG with the JPEG the phone made from the same shot.

Usage: python3 make_figures.py PHOTO.DNG PHOTO.jpg OUTDIR

Needs numpy, scipy, Pillow, and the exiftool and dcraw commands.
Prints the measurements and writes the figures of the article to OUTDIR.
"""

import json
import pathlib
import struct
import subprocess
import sys

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, map_coordinates, uniform_filter

DNG, JPG, OUT = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3])

# --- Reading the DNG ------------------------------------------------------

meta = json.loads(subprocess.run(["exiftool", "-j", "-n", DNG], capture_output=True, check=True).stdout)[0]
BLACK = float(np.mean([float(v) for v in str(meta["BlackLevel"]).split()]))
WHITE = float(meta["WhiteLevel"])
NEUTRAL = np.array([float(v) for v in meta["AsShotNeutral"].split()])
FM1 = np.array([float(v) for v in meta["ForwardMatrix1"].split()]).reshape(3, 3)  # D65
FM2 = np.array([float(v) for v in meta["ForwardMatrix2"].split()]).reshape(3, 3)  # Standard light A


def read_pnm(cmd):
    """Read the 16-bit PGM or PPM that dcraw writes to stdout."""
    data = subprocess.run(cmd, capture_output=True, check=True).stdout
    magic, w, h, maxval, rest = data.split(maxsplit=4)
    channels = 3 if magic == b"P6" else 1
    a = np.frombuffer(rest[: int(w) * int(h) * channels * 2], dtype=">u2")
    return a.reshape(int(h), int(w), channels).squeeze().astype(np.float64)


def gain_maps(opcodes):
    """Decode the GainMap opcodes (DNG 1.3) of OpcodeList2: one map per Bayer site."""
    n = struct.unpack(">I", opcodes[:4])[0]
    p, maps = 4, {}
    for _ in range(n):
        opcode_id, _, _, size = struct.unpack(">IIII", opcodes[p : p + 16])
        body = opcodes[p + 16 : p + 16 + size]
        p += 16 + size
        if opcode_id == 9:  # GainMap
            top, left = struct.unpack(">II", body[:8])
            rows, cols = struct.unpack(">II", body[32:40])
            maps[(top, left)] = np.frombuffer(body[76:], dtype=">f4").reshape(rows, cols)
    return maps


def upsample(grid, h, w):
    y = np.linspace(0, grid.shape[0] - 1, h)
    x = np.linspace(0, grid.shape[1] - 1, w)
    return map_coordinates(grid, np.meshgrid(y, x, indexing="ij"), order=1)


opcodes = subprocess.run(["exiftool", "-b", "-OpcodeList2", DNG], capture_output=True, check=True).stdout
maps = gain_maps(opcodes)

# The mosaic as the sensor saw it: no demosaicing, no scaling
mosaic = read_pnm(["dcraw", "-D", "-4", "-c", DNG])
mosaic = (mosaic - BLACK) / (WHITE - BLACK)

# A linear RGB image in the camera's own colors: demosaiced (AHD), nothing else
cam = read_pnm(["dcraw", "-4", "-q", "3", "-o", "0", "-r", "1", "1", "1", "1",
                "-k", str(int(BLACK)), "-S", str(int(WHITE)), "-c", DNG]) / 65535
H, W = cam.shape[:2]

# CFA pattern [G B][R G]: map (top, left) of each Bayer site to a channel
shading = np.stack([
    upsample(maps[(1, 0)], H, W),                                        # R
    (upsample(maps[(0, 0)], H, W) + upsample(maps[(1, 1)], H, W)) / 2,   # G
    upsample(maps[(0, 1)], H, W),                                        # B
], -1)

# Forward matrix for the scene's color temperature (5864 K, from the maker note),
# interpolated between the two calibrations in 1/temperature, as the DNG spec says
g = (1 / 5864 - 1 / 2856) / (1 / 6504 - 1 / 2856)
FM = g * FM1 + (1 - g) * FM2
XYZ_D50_TO_SRGB = np.array([[3.1338561, -1.6168667, -0.4906146],
                            [-0.9787684, 1.9161415, 0.0334540],
                            [0.0719453, -0.2289914, 1.4052427]])
# The phone's JPEG is Display P3: use its ICC profile's primaries for the comparisons
P3_TO_XYZ_D50 = np.array([[0.51511, 0.29196, 0.15715],
                          [0.24118, 0.69223, 0.06659],
                          [-0.00105, 0.04189, 0.78438]])


def develop(cam, white_balance=True, lens=True, matrix=XYZ_D50_TO_SRGB):
    rgb = cam * shading if lens else cam
    if white_balance:
        rgb = rgb / NEUTRAL
    if matrix is not None:
        rgb = rgb @ (matrix @ FM).T
    return rgb


def encode(lin):
    """Linear light to sRGB transfer curve (also used by the phone's Display P3)."""
    v = np.clip(lin, 0, 1)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - 0.055)


def decode(v):
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def luma(rgb):
    return rgb @ P3_TO_XYZ_D50[1]


def save(name, img, size=(1600, 1200), icc=None):
    im = Image.fromarray((np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8))
    if size:
        im = im.resize(size, Image.LANCZOS)
    # No EXIF: the original carries GPS coordinates
    im.save(OUT / name, quality=90, icc_profile=icc)
    print("wrote", OUT / name)


phone_im = Image.open(JPG)
ICC = phone_im.info.get("icc_profile")
phone = np.asarray(phone_im).astype(np.float64) / 255
p3 = develop(cam, matrix=np.linalg.inv(P3_TO_XYZ_D50))   # neutral render, Display P3
yr, yj = luma(p3), luma(decode(phone))

# --- Geometry: phase correlation of tiles ---------------------------------


def shift(a, b):
    F = np.fft.fft2(a) * np.conj(np.fft.fft2(b))
    r = np.real(np.fft.ifft2(F / (np.abs(F) + 1e-9)))
    dy, dx = np.unravel_index(r.argmax(), r.shape)
    n = a.shape[0]
    return int((dx + n // 2) % n - n // 2), int((dy + n // 2) % n - n // 2)


A = np.log(np.clip(yr, 1e-5, None))
B = np.log(np.clip(yj, 1e-5, None))
A, B = A - gaussian_filter(A, 8), B - gaussian_filter(B, 8)
print("\nTile shifts (dx, dy) between the DNG and the JPEG:")
for cy in (400, 1536, 2672):
    print("  ", [shift(A[cy - 256:cy + 256, cx - 256:cx + 256], B[cy - 256:cy + 256, cx - 256:cx + 256])
                 for cx in (512, 2048, 3584)])

# --- Exposure and tone curve ----------------------------------------------

mid = (yr > 0.01) & (yr < 0.3) & (yj < 0.8)
exposure = np.median(yj[mid] / yr[mid])
print(f"\nExposure: the phone is {np.log2(exposure):+.2f} EV brighter than the DNG (median of mid-tones)")
print(f"Brightest 0.1% of the DNG: {np.log2(np.percentile(yr, 99.9)):+.2f} EV below clipping")

ev = np.log2(np.clip(yr, 1e-6, None))
edges = np.arange(-8, 0.01, 0.25)
curve = []
for a, b in zip(edges[:-1], edges[1:]):
    m = (ev >= a) & (ev < b)
    if m.sum() > 500:
        curve.append(((a + b) / 2, *np.percentile(encode(yj[m]), [10, 50, 90])))
curve = np.array(curve)

# --- Local tone mapping: what one global curve cannot explain -------------

predicted = np.interp(ev, curve[:, 0], curve[:, 2])
residual = np.log2(np.clip(yj, 1e-5, None)) - np.log2(np.clip(decode(predicted), 1e-5, None))
residual = gaussian_filter(residual, 24)
around = np.log2(np.clip(gaussian_filter(yr, 80), 1e-6, None))
print("\nGain of pixels at -5..-4 EV, by the brightness of their surroundings:")
m = (ev > -5) & (ev < -4)
for a in range(-6, -1):
    mm = m & (around >= a) & (around < a + 1)
    if mm.sum() > 1000:
        print(f"   surroundings {a}..{a + 1} EV: {np.log2(np.median(yj[mm] / yr[mm])):+.2f} EV")

# --- Color ----------------------------------------------------------------


def saturation(rgb):
    return (rgb.max(-1) - rgb.min(-1)) / np.clip(rgb.max(-1), 1e-6, None)


print(f"\nMedian saturation: DNG {np.median(saturation(p3[mid])):.2f}, phone {np.median(saturation(decode(phone)[mid])):.2f}")

# --- Sharpening -----------------------------------------------------------

er, ej = encode(yr * exposure), encode(yj)
print("\nDetail energy, phone / DNG, by scale:")
for sigma in (0.7, 1.5, 3, 6):
    print(f"   {sigma:3} px: x{(ej - gaussian_filter(ej, sigma)).std() / (er - gaussian_filter(er, sigma)).std():.2f}")

# --- Is the DNG a single frame? Compare its noise with its NoiseProfile ---

S, O = [float(v) for v in meta["NoiseProfile"].split()][2:4]  # green channel
G1, G2 = mosaic[0::2, 0::2], mosaic[1::2, 1::2]
d, level = G1 - G2, uniform_filter((G1 + G2) / 2, 9)
var = (uniform_filter(d**2, 9) - uniform_filter(d, 9) ** 2) / 2
print("\nNoise of the DNG against its NoiseProfile:")
for s in (0.02, 0.05, 0.1, 0.2):
    m = (level > s * 0.9) & (level < s * 1.1)
    print(f"   signal {s:4}: measured / profile = {np.median(var[m]) / (S * s + O):.2f}")

# --- Replica: the DNG developed with the measured settings ----------------


def replica(lin, structure, sat, sharpen, scale=1):
    """The phone's steps, as measured: local contrast, tone curve, saturation, sharpening."""
    y = np.clip(luma(lin), 1e-6, None)
    log_y = np.log2(y)
    base = gaussian_filter(log_y, 30 / scale)          # the "regions" of the image
    log_y = base + structure * (log_y - base)          # more contrast inside each region
    target = decode(np.interp(log_y, curve[:, 0], curve[:, 2]))  # measured tone curve
    rgb = lin * (target / y)[..., None]
    y = luma(rgb)[..., None]
    rgb = y + sat * (rgb - y)                           # saturation around the luminance
    out = encode(rgb)
    return out + sharpen * (out - gaussian_filter(out, (1.5 / scale, 1.5 / scale, 0)))


def mean_error(a, b):
    """Mean absolute difference, in JPEG values (0 to 255)."""
    return np.abs(a - b).mean() * 255


# A small search, on a half-size image for speed, for the three strengths
half = lambda a: (a[0::2, 0::2] + a[1::2, 0::2] + a[0::2, 1::2] + a[1::2, 1::2]) / 4
p3_half, phone_half = half(p3), half(phone)
best = min(((mean_error(replica(p3_half, st, sa, 0, scale=2), phone_half), st, sa)
            for st in (1.0, 1.2, 1.4, 1.6) for sa in (1.0, 1.15, 1.3, 1.45)))
_, STRUCTURE, SATURATION = best
# Sharpening: the amount that gives the phone's detail energy at 1.5 px, at full size
detail = lambda a: (luma(a) - gaussian_filter(luma(a), 1.5)).std()
target_detail = detail(phone)
SHARPEN = min((abs(detail(replica(p3, STRUCTURE, SATURATION, sh)) - target_detail), sh)
              for sh in (0, 0.5, 1, 1.5, 2, 2.5))[1]
copy = np.clip(replica(p3, STRUCTURE, SATURATION, SHARPEN), 0, 1)
print(f"\nReplica: structure x{STRUCTURE}, saturation x{SATURATION}, sharpening {SHARPEN}")
print(f"Mean difference with the phone, 0-255: neutral render {mean_error(np.clip(encode(p3 * exposure), 0, 1), phone):.1f}, "
      f"replica {mean_error(copy, phone):.1f}")

# --- Figures --------------------------------------------------------------

OUT.mkdir(parents=True, exist_ok=True)

# The Bayer mosaic, up close: each photosite in the color of its filter
y0, x0 = 2264, 2044
crop = mosaic[y0:y0 + 48, x0:x0 + 64]
tint = np.zeros(crop.shape + (3,))
tint[0::2, 0::2] = (0, 1, 0)
tint[0::2, 1::2] = (0, 0, 1)
tint[1::2, 0::2] = (1, 0, 0)
tint[1::2, 1::2] = (0, 1, 0)
tiles = encode(crop[..., None] * tint / crop.max())
tiles = np.repeat(np.repeat(tiles, 15, 0), 15, 1)
tiles[::15], tiles[:, ::15] = 0, 0
save("bayer.png", tiles, size=None)

# The steps of a development
save("step1-mosaic.jpg", np.repeat(mosaic[..., None], 3, -1))
save("step2-demosaiced.jpg", cam)
save("step3-white-balance.jpg", develop(cam, lens=False, matrix=None))
save("step4-lens-shading.jpg", develop(cam, matrix=None))
save("step5-color-matrix.jpg", develop(cam))
save("step6-display-curve.jpg", encode(develop(cam)))
save("step7-exposure.jpg", encode(develop(cam) * exposure))
save("phone.jpg", phone, icc=ICC)

# Neutral render and phone, side by side, same exposure
pair = np.concatenate([encode(p3 * exposure), np.ones((H, 32, 3)) * 0.157, phone], 1)
save("compare.jpg", pair, size=(1600, 590), icc=ICC)

# 100% crops: neutral render left, phone right
for name, (y, x) in {"detail-ear.jpg": (480, 1960), "detail-shadow.jpg": (2680, 1380)}.items():
    a, b = encode(p3 * exposure)[y:y + 300, x:x + 400], phone[y:y + 300, x:x + 400]
    pair = np.concatenate([a, np.ones((300, 8, 3)) * 0.157, b], 1)
    save(name, np.repeat(np.repeat(pair, 2, 0), 2, 1), size=None, icc=ICC)

# Local tone mapping map: orange where the phone is brighter than its global curve, blue where darker
r = np.clip(residual / 0.5, -1, 1)[..., None]
orange, blue, grey = np.array([1, 0.72, 0.42]), np.array([0.55, 0.91, 0.99]), np.array([0.27, 0.28, 0.35])
color = np.where(r > 0, grey + r * (orange - grey), grey - r * (blue - grey))
save("local-tone-mapping.jpg", 0.8 * color + 0.2 * ej[..., None])

# Replica and phone, side by side, then the same 100% crops
pair = np.concatenate([copy, np.ones((H, 32, 3)) * 0.157, phone], 1)
save("replica-compare.jpg", pair, size=(1600, 590), icc=ICC)
for name, (y, x) in {"replica-ear.jpg": (480, 1960), "replica-shadow.jpg": (2680, 1380)}.items():
    pair = np.concatenate([copy[y:y + 300, x:x + 400], np.ones((300, 8, 3)) * 0.157, phone[y:y + 300, x:x + 400]], 1)
    save(name, np.repeat(np.repeat(pair, 2, 0), 2, 1), size=None, icc=ICC)


# SVG charts, in the colors of the site
def svg(name, width, height, body):
    (OUT / name).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        f'font-family="monospace" font-size="14" fill="#F8F8F2">'
        f'<rect width="{width}" height="{height}" fill="#282A36"/>{body}</svg>\n')
    print("wrote", OUT / name)


# Tone curve
X0, Y0, PW, PH = 70, 30, 540, 340
px = lambda e: X0 + (e + 8) / 8 * PW
py = lambda v: Y0 + PH - v * PH
body = []
for e in range(-8, 1):
    body.append(f'<line x1="{px(e)}" y1="{Y0}" x2="{px(e)}" y2="{Y0 + PH}" stroke="#44475A"/>'
                f'<text x="{px(e)}" y="{Y0 + PH + 20}" text-anchor="middle" fill="#8A97C0">{e}</text>')
for v in (0, 64, 128, 192, 255):
    body.append(f'<line x1="{X0}" y1="{py(v / 255)}" x2="{X0 + PW}" y2="{py(v / 255)}" stroke="#44475A"/>'
                f'<text x="{X0 - 8}" y="{py(v / 255) + 5}" text-anchor="end" fill="#8A97C0">{v}</text>')
es = np.linspace(-8, 0, 200)
line = lambda vals: " ".join(f"{px(e):.1f},{py(v):.1f}" for e, v in zip(es, vals))
band = " ".join(f"{px(e):.1f},{py(v):.1f}" for e, v in zip(curve[:, 0], curve[:, 1])) + " " + \
       " ".join(f"{px(e):.1f},{py(v):.1f}" for e, v in zip(curve[::-1, 0], curve[::-1, 3]))
body += [
    f'<polygon points="{band}" fill="#FFB86C" fill-opacity="0.25"/>',
    f'<polyline points="{line(encode(2 ** es))}" fill="none" stroke="#8A97C0" stroke-width="2" stroke-dasharray="6 5"/>',
    f'<polyline points="{line(encode(2 ** es * exposure))}" fill="none" stroke="#8BE9FD" stroke-width="2" stroke-dasharray="2 4"/>',
    f'<polyline points="{" ".join(f"{px(e):.1f},{py(v):.1f}" for e, v in zip(curve[:, 0], curve[:, 2]))}" fill="none" stroke="#FFB86C" stroke-width="3"/>',
    f'<text x="{X0 + PW / 2}" y="{Y0 + PH + 44}" text-anchor="middle">brightness in the DNG (EV below clipping)</text>',
    f'<text transform="translate(18 {Y0 + PH / 2}) rotate(-90)" text-anchor="middle">value in the JPEG</text>',
    f'<line x1="{X0 + 16}" y1="{Y0 + 18}" x2="{X0 + 46}" y2="{Y0 + 18}" stroke="#FFB86C" stroke-width="3"/>'
    f'<text x="{X0 + 54}" y="{Y0 + 23}">the phone (band: 10% to 90% of pixels)</text>',
    f'<line x1="{X0 + 16}" y1="{Y0 + 40}" x2="{X0 + 46}" y2="{Y0 + 40}" stroke="#8BE9FD" stroke-width="2" stroke-dasharray="2 4"/>'
    f'<text x="{X0 + 54}" y="{Y0 + 45}">plain sRGB curve, {np.log2(exposure):+.1f} EV</text>',
    f'<line x1="{X0 + 16}" y1="{Y0 + 62}" x2="{X0 + 46}" y2="{Y0 + 62}" stroke="#8A97C0" stroke-width="2" stroke-dasharray="6 5"/>'
    f'<text x="{X0 + 54}" y="{Y0 + 67}">plain sRGB curve</text>',
]
svg("tone-curve.svg", 640, 430, "".join(body))

# Lens shading gain map, red channel
grid = maps[(1, 0)]
rows, cols = grid.shape
C = 34
stops = [(1.0, (0x28, 0x2A, 0x36)), (1.5, (0xBD, 0x93, 0xF9)), (2.1, (0xFF, 0xB8, 0x6C)), (2.7, (0xF1, 0xFA, 0x8C))]


def ramp(v):
    for (a, ca), (b, cb) in zip(stops[:-1], stops[1:]):
        if v <= b:
            t = (v - a) / (b - a)
            return "#%02X%02X%02X" % tuple(int(x + t * (y - x)) for x, y in zip(ca, cb))
    return "#%02X%02X%02X" % stops[-1][1]


body = []
for i in range(rows):
    for j in range(cols):
        body.append(f'<rect x="{20 + j * C}" y="{20 + i * C}" width="{C}" height="{C}" fill="{ramp(grid[i, j])}"/>')
for i, j in ((0, 0), (0, cols - 1), (rows - 1, 0), (rows - 1, cols - 1), (rows // 2, cols // 2)):
    v = grid[i, j]
    body.append(f'<text x="{20 + j * C + C / 2}" y="{20 + i * C + C / 2 + 5}" text-anchor="middle" font-size="12" '
                f'fill="{"#282A36" if v > 1.8 else "#F8F8F2"}">×{v:.1f}</text>')
for k, v in enumerate((1.0, 1.5, 2.0, 2.5)):
    body.append(f'<rect x="{20 + k * 140}" y="{40 + rows * C}" width="24" height="16" fill="{ramp(v)}" stroke="#8A97C0"/>'
                f'<text x="{52 + k * 140}" y="{53 + rows * C}">×{v}</text>')
svg("lens-shading.svg", 40 + cols * C, 70 + rows * C, "".join(body))
