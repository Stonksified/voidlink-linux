#!/usr/bin/env python3
"""Assemble VoidLink.app and an unsigned IPA from a finished build.

Usage: package.py <build dir> [--bundle-id ID]
Resource compilers that only exist in Xcode are replaced here (see linux/README.md).
"""
import argparse
import glob
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIN_OS = '17.0'


def rasterize(src, dest, scale, base_w, base_h):
    """Render a vector image to PNG at scale times its point size."""
    w, h = round(base_w * scale), round(base_h * scale)
    if src.endswith('.svg'):
        subprocess.run(['rsvg-convert', '-w', str(w), '-h', str(h), '-o', dest, src], check=True)
    else:
        subprocess.run(['pdftocairo', '-png', '-singlefile', '-transp', '-scale-to-x', str(w), '-scale-to-y', str(h),
                        src, dest[:-4]], check=True)


def vector_size(src):
    if src.endswith('.svg'):
        out = subprocess.run(['rsvg-convert', '--version'], capture_output=True)
        text = open(src, errors='replace').read()
        m = re.search(r'<svg[^>]*>', text, re.S)
        tag = m[0] if m else ''
        ws, hs = re.search(r'\bwidth="([\d.]+)', tag), re.search(r'\bheight="([\d.]+)', tag)
        if ws and hs:
            return float(ws[1]), float(hs[1])
        vb = re.search(r'viewBox="[\d.\-]+[ ,]+[\d.\-]+[ ,]+([\d.]+)[ ,]+([\d.]+)', tag)
        if vb:
            return float(vb[1]), float(vb[2])
        return 64.0, 64.0
    out = subprocess.run(['pdfinfo', src], capture_output=True, text=True).stdout
    m = re.search(r'Page size:\s+([\d.]+) x ([\d.]+)', out)
    return float(m[1]), float(m[2])


def compile_assets(xcassets, res):
    """actool replacement: loose PNGs plus Assets/index.plist, read by VLRuntimeShims.m."""
    outdir = f'{res}/Assets'
    os.makedirs(outdir, exist_ok=True)
    index = {}
    for setdir in sorted(glob.glob(f'{xcassets}/*.imageset')):
        name = os.path.basename(setdir)[:-len('.imageset')]
        with open(f'{setdir}/Contents.json') as f:
            meta = json.load(f)
        rendering = meta.get('properties', {}).get('template-rendering-intent')
        safe = re.sub(r'[^A-Za-z0-9_.-]', '_', name)
        images = [i for i in meta.get('images', []) if i.get('filename')
                  and i.get('idiom', 'universal') in ('universal', 'ipad', 'iphone')]
        # Prefer iPad art when a set has per-idiom variants.
        images.sort(key=lambda i: i.get('idiom') == 'ipad')

        def is_dark(i):
            return any(a.get('value') == 'dark' for a in i.get('appearances', []))

        def copy_scales(variant, suffix):
            scales = {}
            for img in variant:
                src = f"{setdir}/{img['filename']}"
                ext = src.rsplit('.', 1)[-1].lower()
                if ext in ('svg', 'pdf'):
                    bw, bh = vector_size(src)
                    for s in (1, 2, 3):
                        dest = f'{safe}{suffix}@{s}x.png'
                        rasterize(src, f'{outdir}/{dest}', s, bw, bh)
                        scales[str(s)] = dest
                else:
                    s = int(img.get('scale', '1x')[0])
                    dest = f'{safe}{suffix}@{s}x.{ext}'
                    shutil.copyfile(src, f'{outdir}/{dest}')
                    scales[str(s)] = dest
            return scales

        scales = copy_scales([i for i in images if not is_dark(i)], '')
        dark = copy_scales([i for i in images if is_dark(i)], '-dark')
        if scales:
            entry = {'scales': scales}
            if dark:
                entry['dark'] = dark
            if rendering:
                entry['rendering'] = rendering
            index[name] = entry
    with open(f'{outdir}/index.plist', 'wb') as f:
        plistlib.dump(index, f)
    return len(index)


def compile_appicon(iconset, res):
    """Loose app icons named the way CFBundleIcons expects."""
    with open(f'{iconset}/Contents.json') as f:
        meta = json.load(f)
    names = {}
    for img in meta.get('images', []):
        fn = img.get('filename')
        if not fn or img.get('idiom') == 'ios-marketing':
            continue
        size, scale = img['size'], img['scale']
        idiom = img.get('idiom')
        base = f'AppIcon{size}'
        suffix = '~ipad' if idiom == 'ipad' else ''
        shutil.copyfile(f'{iconset}/{fn}', f'{res}/{base}@{scale}{suffix}.png')
        names.setdefault(idiom, set()).add(base)
    iphone = sorted(names.get('iphone', set()))
    ipad = sorted(names.get('ipad', set()) | set(iphone))
    prim = lambda files: {'CFBundlePrimaryIcon': {'CFBundleIconFiles': files, 'CFBundleIconName': 'AppIcon', 'UIPrerenderedIcon': False}}
    return prim(iphone), prim(ipad)


def compile_strings(xcstrings, res):
    """xcstringstool replacement for Localizable: one .strings file per language."""
    with open(xcstrings) as f:
        d = json.load(f)
    source = d.get('sourceLanguage', 'en')
    langs = {source}
    for v in d['strings'].values():
        langs.update(v.get('localizations', {}))
    q = lambda s: '"' + s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'
    for lang in sorted(langs):
        lines = []
        for key, v in d['strings'].items():
            unit = v.get('localizations', {}).get(lang, {}).get('stringUnit', {})
            val = unit.get('value')
            if val is None and lang == source:
                val = key
            if val is not None:
                lines.append(f'{q(key)} = {q(val)};')
        os.makedirs(f'{res}/{lang}.lproj', exist_ok=True)
        with open(f'{res}/{lang}.lproj/Localizable.strings', 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    return len(langs)


def info_plist(src, dest, bundle_id, icons):
    with open(src, 'rb') as f:
        p = plistlib.load(f)
    subs = {'EXECUTABLE_NAME': 'VoidLink', 'PRODUCT_BUNDLE_IDENTIFIER': bundle_id, 'PRODUCT_NAME': 'VoidLink',
            'MARKETING_VERSION': '0.0.1', 'CURRENT_PROJECT_VERSION': '1', 'DEVELOPMENT_LANGUAGE': 'en',
            'PRODUCT_BUNDLE_PACKAGE_TYPE': 'APPL',
            # Deeplink.xcconfig picks this per store bundle ID; xcconfigs aren't read here.
            'VOIDLINK_DEEPLINK_SCHEME': 'orbit'}

    def var(m):
        # An empty value can crash at runtime (an empty URL scheme did), so stop the build instead.
        if m[1] not in subs:
            sys.exit(f'{src}: no value for ${{{m[1]}}}; add it to info_plist() in linux/package.py')
        return subs[m[1]]

    def expand(v):
        if isinstance(v, str):
            return re.sub(r'\$[({](\w+)(?::\w+)?[)}]', var, v)
        if isinstance(v, list):
            return [expand(x) for x in v]
        if isinstance(v, dict):
            return {k: expand(x) for k, x in v.items()}
        return v
    p = expand(p)
    # The storyboards aren't compiled, so UIKit mustn't try to load them itself.
    for k in ('UIMainStoryboardFile', 'UIMainStoryboardFile~ipad', 'UILaunchStoryboardName'):
        p.pop(k, None)
    p['UILaunchScreen'] = {}
    p['UIRequiredDeviceCapabilities'] = ['arm64']
    p['MinimumOSVersion'] = MIN_OS
    p['UIDeviceFamily'] = [1, 2]
    p['CFBundleSupportedPlatforms'] = ['iPhoneOS']
    p['DTPlatformName'] = 'iphoneos'
    p['DTSDKName'] = 'iphoneos27.2'
    p['DTPlatformVersion'] = '27.2'
    p['CFBundleIcons'], p['CFBundleIcons~ipad'] = icons
    with open(dest, 'wb') as f:
        plistlib.dump(p, f, fmt=plistlib.FMT_BINARY)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('build')
    ap.add_argument('--bundle-id', default='com.maxphilpott.voidlink')
    a = ap.parse_args()
    os.chdir(ROOT)
    B = a.build
    payload = f'{B}/Payload'
    app = f'{payload}/VoidLink.app'
    shutil.rmtree(payload, ignore_errors=True)
    os.makedirs(app)

    shutil.copyfile(f'{B}/VoidLink', f'{app}/VoidLink')
    os.chmod(f'{app}/VoidLink', 0o755)

    fw = f'{app}/Frameworks/OpenSSL.framework'
    shutil.copytree('linux/vendor/OpenSSL/OpenSSL.xcframework/ios-arm64/OpenSSL.framework', fw)
    shutil.rmtree(f'{fw}/_CodeSignature', ignore_errors=True)
    shutil.rmtree(f'{fw}/Headers', ignore_errors=True)
    shutil.rmtree(f'{fw}/Modules', ignore_errors=True)

    n = compile_assets('VoidLink/Images.xcassets', app)
    icons = compile_appicon('VoidLink/Images.xcassets/AppIcon.appiconset', app)
    langs = compile_strings('VoidLink/Localization/Localizable.xcstrings', app)
    info_plist('VoidLink/Limelight-Info.plist', f'{app}/Info.plist', a.bundle_id, icons)
    with open(f'{app}/PkgInfo', 'w') as f:
        f.write('APPL????')

    os.makedirs(f'{app}/Storyboards')
    for s in ('iPad', 'iPhone'):
        shutil.copyfile(f'VoidLink/Base.lproj/{s}.storyboard', f'{app}/Storyboards/{s}.storyboard')
    os.makedirs(f'{app}/Shaders')
    for s in glob.glob('VoidLink/Metal/*.metal'):
        shutil.copyfile(s, f'{app}/Shaders/{os.path.basename(s)}')
    for s in glob.glob('VoidLink/SVGs/*.svg') + glob.glob('VoidLink/PresetConfigs/*.bin') + glob.glob('VoidLink/ThirdParty/*.bin'):
        shutil.copyfile(s, f'{app}/{os.path.basename(s)}')
    os.makedirs(f'{app}/en.lproj', exist_ok=True)
    shutil.copyfile('VoidLink/en.lproj/InfoPlist.strings', f'{app}/en.lproj/InfoPlist.strings')

    ipa = f'{B}/VoidLink.ipa'
    with zipfile.ZipFile(ipa, 'w', zipfile.ZIP_DEFLATED) as z:
        for d, _, files in os.walk(payload):
            for fn in files:
                full = os.path.join(d, fn)
                info = zipfile.ZipInfo(os.path.relpath(full, B))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (os.stat(full).st_mode & 0xFFFF) << 16
                with open(full, 'rb') as f:
                    z.writestr(info, f.read())
    print(f'{ipa}: {os.path.getsize(ipa) >> 20} MB, {n} image sets, {langs} languages, bundle id {a.bundle_id}')


if __name__ == '__main__':
    sys.exit(main())
