Title: What my phone does to a raw photo
Description: My phone saves a raw DNG and a JPEG of each shot. Comparing the two, pixel by pixel, shows each step of the phone's processing.
Tags: photography, raw, dng, python, claude
og_image: compare.jpg

*A note before you start: Claude, an AI model by Anthropic, wrote this article from an analysis it did for me in Claude Code. I will edit it where needed. Charles.*

In its Expert mode, my phone, a Nothing Phone (3a), saves two files for each photo. One is a DNG, the raw data of the sensor. The other is the JPEG that the phone makes for you. I wanted to know what happens between the two. So I measured it.

![Two versions of the same mural, side by side. Left: a plain development of the DNG, flat and soft, with pale colors. Right: the phone's JPEG, with more contrast and color](compare.jpg)

On the left, the DNG, developed as plainly as possible. It has the same overall brightness as the phone. On the right, the phone's JPEG. Same photo, same instant. The JPEG has more contrast, more color and more detail. Every difference between the two is a decision of the phone's software.

# What is in a raw file

A camera sensor does not see color. Each photosite (one light-sensitive cell of the sensor) counts light behind a small red, green or blue filter. The filters make a checkerboard, the Bayer mosaic: two green, one red and one blue in each 2×2 block.

![A close-up of 64 by 48 photosites. Each square is red, green or blue, brighter where more light fell. A bright horizontal band crosses the top part: the mortar between two bricks.](bayer.png)

This is a real piece of the DNG, 64 by 48 photosites, each drawn in the color of its filter. The bright band near the top is a line of mortar between two bricks. To make a photo, software must guess the two missing colors at each photosite. This guess is the demosaicing.

The raw values are linear: twice the light gives twice the value. They are 10-bit numbers here, from 64 (black) to 1023 (white). Next to them, the DNG stores a recipe as metadata. [exiftool](https://exiftool.org/) shows it:

```sh
exiftool -a -G1 -s IMG_20261205_151427726.DNG
```

```
BlackLevel      : 63.75 63.75 64 64
WhiteLevel      : 1023
AsShotNeutral   : 0.5712890625 1 0.7626953125
ForwardMatrix1  : 0.578125 0.28125 0.109375 0.21875 0.84375 ...
OpcodeList2     : GainMap, GainMap, GainMap, GainMap
OpcodeList3     : WarpRectilinear
NoiseProfile    : 0.000307206301636503 8.5574257730668e-07 ...
```

`AsShotNeutral` gives the white balance. `ForwardMatrix1` converts the camera's colors to standard colors. The four `GainMap` correct the darkening of the corners, one map for each photosite of the 2×2 block. `WarpRectilinear` corrects the distortion of the lens: here its coefficients do nothing.

# Developing the DNG, one step at a time

I wrote a short Python script with numpy, scipy and Pillow. [dcraw](https://www.dechifro.org/dcraw/) only reads the file and demosaics it. My script does the other steps, so I can see each one. The core is a few lines:

```python
# Linear camera RGB, demosaiced, with no white balance and no color conversion
cam = read_pnm(["dcraw", "-4", "-q", "3", "-o", "0", "-r", "1", "1", "1", "1",
                "-k", "64", "-S", "1023", "-c", DNG]) / 65535

def develop(cam):
    rgb = cam * shading          # lens shading: the 4 gain maps
    rgb = rgb / NEUTRAL          # white balance: AsShotNeutral
    rgb = rgb @ (XYZ_D50_TO_SRGB @ FM).T   # camera colors to sRGB
    return rgb

def encode(lin):
    """The sRGB curve: linear light to the values a screen expects."""
    v = np.clip(lin, 0, 1)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - 0.055)
```

Each image below adds one step to the previous one. The last one is the phone's JPEG.

- ![The raw mosaic shown as a grey image: very dark, the mural barely visible.](step1-mosaic.jpg "1. The raw mosaic, linear: very dark")
- ![The demosaiced image: dark, with a strong green cast.](step2-demosaiced.jpg "2. Demosaiced: green, because the sensor has twice as many green sites")
- ![The image after white balance: the green cast is gone, the colors are dull, and the corners are dark.](step3-white-balance.jpg "3. White balance: neutral greys")
- ![The image after lens shading correction: the corners are as bright as the center.](step4-lens-shading.jpg "4. Lens shading: corners up to 2.7 times brighter")
- ![The image after the color matrix: deeper colors, but still dark.](step5-color-matrix.jpg "5. Color matrix: the camera's colors to standard ones")
- ![The image with the sRGB curve: bright enough to look at, a bit grey.](step6-display-curve.jpg "6. sRGB curve: the linear data made readable")
- ![The image 1.3 stops brighter: close to the phone, but flatter and paler.](step7-exposure.jpg "7. Exposure: 1.3 stops brighter")
- ![The phone's JPEG: more contrast, more color.](phone.jpg "8. The phone's JPEG")

The lens shading correction is easy to miss, but it is large. This map is the red gain map of the DNG. Each cell is a gain on the photosites under it:

![A grid of 17 by 13 cells. Dark in the center, at a gain of 1.0. Light at the edges, up to 2.7 in a corner](lens-shading.svg)

Without it, the corners are more than one stop darker than the center.

# Comparing the two images

At step 7, my render and the phone's JPEG have the same geometry, the same white balance and the same overall brightness. Everything that is still different is the phone's own processing. To measure it, I compared the two images pixel by pixel. First, I made sure that the pixels match.

## The geometry

I cut both images into 9 tiles. A phase correlation (a Fourier method that finds how far one image is shifted from another) finds the shift between each pair of tiles:

```python
def shift(a, b):
    F = np.fft.fft2(a) * np.conj(np.fft.fft2(b))
    r = np.real(np.fft.ifft2(F / (np.abs(F) + 1e-9)))
    dy, dx = np.unravel_index(r.argmax(), r.shape)
    n = a.shape[0]
    return (dx + n // 2) % n - n // 2, (dy + n // 2) % n - n // 2
```

The shift is 0 in all 9 tiles. So the phone does no cropping, no scaling and no distortion correction. Each pixel of the JPEG is at the same place as in the DNG. This makes all the next measurements simple.

## The phone tells you what it did

The JPEG has a maker note (a free-form block that a manufacturer can add to the metadata). On this phone, it is plain text:

```sh
exiftool -b -MakerNoteUnknownText IMG_20261205_151427727.jpg
```

```
NTDebugStart,DEVICE:P24111,ID:3,LUX:304,76,ADRC:2,09,IR:-1.0,CCT:5864,
MODE:Expert,zoomRatio:1.0,...,CaptureFrames:[835, 836, 837, 838, 839],
CAP_ADRC_GAIN:2.0937765,CAP_REAL_GAIN:3.003837,algoName:[MMF,RPE]NTDebugEnd
```

Three facts stand out:

- `CaptureFrames` lists 5 frames. The JPEG is a merge of a burst, probably by the algorithm named `MMF`.
- `CCT:5864` is the color temperature of the scene, in kelvins.
- `ADRC` is the adaptive dynamic range compression of the phone's Qualcomm chip. `CAP_ADRC_GAIN` is 2.09: the image gets about one stop of digital gain after capture.

## Exposure and tone curve

The phone exposes for the highlights: the sensor gets less light than it can take. This keeps the bright parts of the scene from clipping (turning into pure white). Then the phone brightens the image in software. In the mid-tones, the JPEG is 1.34 stops brighter than the DNG.

To see the tone curve, I grouped the pixels by their brightness in the DNG, in quarter stops. For each group, I measured the value in the JPEG:

```python
ev = np.log2(dng_luminance)          # 0 is clipping, -1 is half of it, ...
for a in np.arange(-8, 0, 0.25):
    group = (ev >= a) & (ev < a + 0.25)
    curve.append(np.percentile(encode(jpeg_luminance[group]), [10, 50, 90]))
```

![A chart. Horizontal axis: brightness in the DNG, from -8 to 0 stops. Vertical axis: value in the JPEG, from 0 to 255. The phone's curve follows the plain sRGB curve raised by 1.3 stops in the middle. It is lower in the shadows. It flattens at the top](tone-curve.svg)

The phone's curve, in orange, follows a plain sRGB curve raised by 1.3 stops in the mid-tones. In the shadows, it is lower: the phone makes the darks darker. At the top, it bends early and squeezes the brightest stop and a half of the DNG into the last values of the JPEG. This is a classic S-curve: more contrast in the middle, soft highlights.

The orange band is wide. Pixels of the same brightness in the DNG get quite different values in the JPEG. So the phone does not use one curve for the whole image.

## Local tone mapping

The phone adjusts the brightness by region. I compared each pixel with the value that the median curve predicts, then blurred the difference:

![The mural in false color. Most areas are grey-blue. Light-blue halos surround the boy and the letters. The bottom right, the black letters and the stone wall are orange.](local-tone-mapping.jpg)

Orange areas are brighter than the global curve predicts. Blue areas are darker. Light-blue halos follow the edges of the boy and the letters: the phone darkens the dark side of each edge, to make the edges stand out. Dark regions such as the stone wall get lighter, which opens the shadows.

The numbers say the same. Take all the pixels at the same brightness in the DNG, between -5 and -4 stops. In dark surroundings, the phone brightens them by 1.1 stops. Next to bright areas, it brightens them by only 0.2 stops. This is local tone mapping, the effect behind "clarity" or "structure" sliders in photo editors.

## Color

The phone keeps the white balance of the DNG, and makes neutral greys a little cooler. It saves the JPEG in Display P3, a gamut (a range of colors) wider than sRGB. It also adds saturation: the median saturation goes from 0.39 in my render to 0.49 in the JPEG, about 25% more.

## Sharpness and noise

At 100%, the difference is easy to see. On the left, my render of the DNG. On the right, the phone:

![Close-up of the boy's ear on the mural, two versions. Left: soft bricks and soft lines. Right: crisp brick edges and darker lines.](detail-ear.jpg)

![Close-up of a black letter on a brick and stone wall, two versions. Left: soft and flat. Right: crisp, with much more texture in the stones.](detail-shadow.jpg)

To measure it, I separated the details of each image by size, with Gaussian blurs. At sizes of 1.5 to 6 pixels, the JPEG has about twice the detail of my render. That is strong sharpening.

The merge of 5 frames reduces the noise of the JPEG, but the sharpening makes it hard to measure. The DNG, though, shows something clear. Its `NoiseProfile` tag gives the expected noise of one frame. I measured the real noise of the DNG from the difference between the two green photosites of each 2×2 block:

```python
d = G1 - G2                                   # same color, side by side
var = (uniform_filter(d**2, 9) - uniform_filter(d, 9) ** 2) / 2
ratio = np.median(var[level == s]) / (S * s + O)    # NoiseProfile: S * signal + O
```

The measured noise is 0.8 to 1.1 times the profile. After a merge of 5 frames, the ratio is about 0.2. And all values in the DNG are whole 10-bit numbers. So the DNG is one single frame of the burst. The JPEG gets 5 frames, the DNG only one.

# The whole pipeline

![The phone's pipeline as a column of boxes. 5 frames, 10 bits, dark on purpose. Merge the 5 frames. Lens shading. White balance. Color matrix to Display P3. Exposure with the ADRC gain. S-curve and more saturation. Local tone mapping. Sharpening. JPEG. The DNG branches off after the first box: one raw frame.](pipeline.svg)

The DNG branches off at the very start. It holds one frame and the recipe for the first steps: lens shading, white balance and colors. The rest is the phone's own taste: the merge, the exposure boost, the S-curve, the saturation, the local tone mapping and the sharpening. None of it is in the DNG.

So a DNG from this phone is not a "better JPEG". It is darker, noisier and softer, and it is not the same photo. But it has more room: the highlights that the phone compresses are still there, and no decision is final.

# A replica of the phone

To test the measurements, I developed the DNG again with all of them. dcraw cannot do this alone: it ignores the gain maps, and it has no tone curve from data, no local contrast and no sharpening. So dcraw only demosaics, as before, and the script applies the rest:

```python
def replica(lin, structure, sat, sharpen):
    y = luma(lin)
    base = gaussian_filter(np.log2(y), 30)                   # the regions of the image
    log_y = base + structure * (np.log2(y) - base)           # more contrast in each region
    target = decode(np.interp(log_y, curve[:, 0], curve[:, 2]))   # the measured tone curve
    rgb = lin * (target / y)[..., None]
    y = luma(rgb)[..., None]
    rgb = y + sat * (rgb - y)                                 # saturation
    out = encode(rgb)
    return out + sharpen * (out - gaussian_filter(out, (1.5, 1.5, 0)))   # sharpening
```

The tone curve and the exposure come from the measurements above. The script finds the three strengths with a small search: the values that bring the replica closest to the phone. The best values are 1.2 for the local contrast, 1.15 for the saturation and 1 for the sharpening. On the left, the replica. On the right, the phone's JPEG:

![Two versions of the mural, side by side. Left: the replica made from the DNG. Right: the phone's JPEG. The two are very close in brightness, contrast and color.](replica-compare.jpg)

At this size, the two are hard to tell apart. On average, a pixel of the replica is 10.9 values away from the phone, out of 255. The plain render of step 7 was 13.6 values away. Most of the difference that remains is at 100%:

![Close-up of the boy's ear, two versions. Left: the replica, sharp but covered in fine colored grain. Right: the phone, sharp and clean.](replica-ear.jpg)

![Close-up of a black letter on a brick and stone wall, two versions. Left: the replica, with grain in the black paint and the stones. Right: the phone, clean.](replica-shadow.jpg)

The replica has the same sharpness, but much more grain. It is the noise of one frame, made stronger by the sharpening. The phone merges 5 frames before it sharpens, so its noise is lower to start with. This is the one step that no development of the DNG can copy: the DNG has only one frame.

# Doing this with your own photos

The method works with any phone or camera that saves a raw and a JPEG of the same shot:

1. Read the metadata of both files with exiftool. Look for a maker note: some phones say a lot.
2. Develop the raw yourself, as plainly as you can: black level, white level, demosaicing, lens shading, white balance, color matrix. Use a script, not an editor, so that nothing is added behind your back.
3. Make sure the two images align, with a phase correlation on a few tiles.
4. Compare pixel by pixel: the overall exposure, the tone curve per brightness group, the variation of the curve across the image, the saturation, and the detail at several sizes.
5. Compare the noise of the raw with its `NoiseProfile`. A ratio near 1 means one frame. A much lower ratio means a merge.

The measurements are statistics, not the phone's real settings. They tell you what the phone does, not how its algorithms work. That is enough to understand the photos, and to develop the DNG your own way.
