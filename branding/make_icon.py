#!/usr/bin/env python3
"""Draws the Orbit app icon and writes every size the asset catalog uses.
Run from the repo root: python3 branding/make_icon.py"""
import json, os
from PIL import Image, ImageDraw, ImageFilter

S = 4096                      # supersampled canvas
BG_TOP, BG_BOT = (16, 20, 46), (34, 30, 78)
RING = (196, 190, 255)
MOON = (244, 243, 255)
ACCENT = (123, 108, 246)      # #7B6CF6, the app's accent colour

def icon():
    bg = Image.new('RGB', (1, 2)); bg.putpixel((0, 0), BG_TOP); bg.putpixel((0, 1), BG_BOT)
    im = bg.resize((S, S), Image.BILINEAR).convert('RGBA')
    c = S / 2
    import math
    glow = Image.new('RGBA', (S, S)); ImageDraw.Draw(glow).ellipse(
        (c - S * .23, c - S * .23, c + S * .23, c + S * .23), fill=ACCENT + (150,))
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(S * .05)))
    # orbit: an ellipse drawn flat, split into the half behind the moon and the half in front, then tilted
    rx, ry, w, tilt = S * 0.40, S * 0.15, int(S * 0.028), 24
    ring = Image.new('RGBA', (S, S))
    ImageDraw.Draw(ring).ellipse((c - rx, c - ry, c + rx, c + ry), outline=RING + (255,), width=w)
    back, front = ring.copy(), ring.copy()
    ImageDraw.Draw(back).rectangle((0, c, S, S), fill=(0, 0, 0, 0))
    ImageDraw.Draw(front).rectangle((0, 0, S, c), fill=(0, 0, 0, 0))
    # satellite on the front half of the ring
    t = math.radians(35); x, y, sr = c + rx * math.cos(t), c + ry * math.sin(t), S * 0.05
    ImageDraw.Draw(front).ellipse((x - sr, y - sr, x + sr, y + sr), fill=ACCENT + (255,),
                                  outline=MOON + (255,), width=int(S * .012))
    rot = lambda l: l.rotate(tilt, resample=Image.BICUBIC, center=(c, c))
    im.alpha_composite(rot(back))
    r = S * 0.19
    ImageDraw.Draw(im).ellipse((c - r, c - r, c + r, c + r), fill=MOON + (255,))
    im.alpha_composite(rot(front))
    return im.convert('RGB')

def main():
    big = icon()
    sets = 'VoidLink/Images.xcassets'
    cat = f'{sets}/AppIcon.appiconset'
    for img in json.load(open(f'{cat}/Contents.json'))['images']:
        if 'filename' not in img: continue
        px = round(float(img['size'].split('x')[0]) * float(img['scale'].rstrip('x')))
        big.resize((px, px), Image.LANCZOS).save(f'{cat}/{img["filename"]}')
    big.resize((360, 360), Image.LANCZOS).save(f'{sets}/AppIconMedium.imageset/AppIconMedium.png')
    big.resize((1024, 1024), Image.LANCZOS).save('branding/orbit-icon.png')

if __name__ == '__main__':
    main()
