#!/usr/bin/env python3
"""Generate and run a ninja build of VoidLink for arm64 iOS on Linux.

Uses xtool's Darwin Swift SDK and the swiftly toolchain. Xcode-only resource
compilers (ibtool, actool, momc, metal, xcstringstool) don't exist on Linux;
see linux/README.md for what replaces each one.
"""
import argparse
import glob
import os
import shlex
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import pbx  # noqa: E402

SDKB = os.path.expanduser('~/.swiftpm/swift-sdks/darwin.artifactbundle')
SDK = f'{SDKB}/Developer/Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk'
SWIFTRES = f'{SDKB}/Developer/Toolchains/XcodeDefault.xctoolchain/usr/lib/swift'
TC = subprocess.run(['swiftly', 'use', '--print-location'], capture_output=True, text=True).stdout.strip()
BIN = f'{TC}/usr/bin'
TARGET = 'arm64-apple-ios17.0'
V = 'linux/vendor'
OPENSSL_FW = f'{V}/OpenSSL/OpenSSL.xcframework/ios-arm64'


def q(s):
    """Quote a path for ninja + shell."""
    return shlex.quote(s).replace('$', '$$')


def esc(s):
    """Escape a path for a ninja build line."""
    return s.replace('$', '$$').replace(' ', '$ ').replace(':', '$:')


def write_if_changed(path, text):
    """Keep the old timestamp when nothing changed, because ninja rebuilds everything that depends on it."""
    if os.path.exists(path):
        with open(path) as f:
            if f.read() == text:
                return
    with open(path, 'w') as f:
        f.write(text)


def walk_dirs(top, skip=()):
    out = []
    for d, sub, files in os.walk(top):
        sub[:] = sorted(x for x in sub if not any(s in os.path.join(d, x) for s in skip))
        if any(f.endswith('.h') for f in files):
            out.append(d)
    return out


def collect_sources(prj):
    t = prj.target('VoidLink')
    src = {'swift': [], 'c': []}
    for ref, flags in prj.phase_files(t, 'PBXSourcesBuildPhase'):
        p = prj.path_of(ref)
        ext = p.rsplit('.', 1)[-1]
        if ext == 'swift':
            src['swift'].append(p)
        elif ext in ('m', 'mm', 'c', 'cpp', 'cc'):
            src['c'].append((p, flags))
    src['swift'] += sorted(glob.glob('VoidLink/ThirdParty/SwiftCollections/**/*.swift', recursive=True))
    # Xcode folder-synchronised group: these five join the VoidLink target via membership exceptions.
    src['swift'] += [f'VoidLinkPreview/{n}.swift' for n in
                     ('AbstractGamepadView', 'RadialMenuView', 'VirtualKeyboardView', 'WidgetPickerView', 'WidgetPickerViewController')]
    # The project lists a few files twice in the Sources phase.
    src['swift'] = list(dict.fromkeys(src['swift']))
    src['c'] = list(dict(src['c']).items())
    return src


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--debug', action='store_true', help='-Onone Swift, -O0 C (faster builds, slower stream)')
    ap.add_argument('--bundle-id', default=None)
    ap.add_argument('-k', type=int, default=0, help='ninja: keep going after N failures (0 = all)')
    ap.add_argument('--no-run', action='store_true')
    ap.add_argument('--target', default='all')
    a = ap.parse_args()
    os.chdir(ROOT)

    cfg = 'debug' if a.debug else 'release'
    B = f'linux/build/{cfg}'
    os.makedirs(B, exist_ok=True)
    # OpenSSL ships as a framework; the sources also include it as <openssl/...>.
    os.makedirs(f'{B}/include', exist_ok=True)
    for alias in ('openssl',):
        lnk = f'{B}/include/{alias}'
        if not os.path.islink(lnk):
            os.symlink(os.path.abspath(f'{OPENSSL_FW}/OpenSSL.framework/Headers'), lnk)
    # Module maps (SwiftPM synthesises these upstream).
    cl_ = f'{V}/CocoaLumberjack/Sources/CocoaLumberjack'
    sv_ = f'{V}/SVGKit/Source'
    for mod, umbrella in (('CocoaLumberjack', f'{cl_}/include/CocoaLumberjack'), ('SVGKit', f'{sv_}/include')):
        os.makedirs(f'{B}/modules/{mod}', exist_ok=True)
        write_if_changed(f'{B}/modules/{mod}/module.modulemap',
                         f'module {mod} {{\n  umbrella "{os.path.abspath(umbrella)}"\n  export *\n  module * {{ export * }}\n}}\n')

    gen = f'{B}/gen'
    subprocess.run([sys.executable, '-I', f'{HERE}/gen_coredata.py', 'VoidLink/Limelight.xcdatamodeld', gen], check=True)

    prj = pbx.Project('VoidLink.xcodeproj')
    src = collect_sources(prj)
    common = pbx.Project('moonlight-common/moonlight-common.xcodeproj')
    ct = common.target('moonlight-common')
    common_src = ['moonlight-common/' + common.path_of(r) for r, _ in common.phase_files(ct, 'PBXSourcesBuildPhase')]

    app_incdirs = (walk_dirs('VoidLink') + walk_dirs('ImGui') + ['linux/shim', gen]
                   + ['third_party/moonlight-audio-haptics/include', 'third_party/imgui',
                      'third_party/moonlight-audio-haptics/src',
                      'moonlight-common/moonlight-common-c/src', 'libs/FFmpeg/include', 'libs/SDL2/include',
                      'libs/opus/include/opus', 'libs/opus/include',
                      'X1Kit/Sources/X1Kit'])
    svg_mod = f'{B}/modules'
    inc = ' '.join(f'-iquote {q(d)} -I {q(d)}' for d in app_incdirs)
    inc += f' -I {q(svg_mod)} -F {q(OPENSSL_FW)} -I {q(SDK)}/usr/include/libxml2 -I {q(B)}'

    # ENABLE_APP_STORE_RESTRICTIONS only hides Steam for App Review, so it's left off here.
    defs = '-DNDEBUG' if not a.debug else '-DDEBUG=1'
    defs += ' -DVL_LINUX_BUILD=1'
    # Matches the project's Release ENABLE_NS_ASSERTIONS = NO. SVGKit's asserts are fatal otherwise.
    opt = '-O0 -g' if a.debug else '-O2 -g -DNS_BLOCK_ASSERTIONS=1'
    base = (f'-target {TARGET} -isysroot {q(SDK)} -fobjc-arc -fmodules -fcxx-modules -fcommon '
            f'-fmodules-cache-path=linux/build/modulecache -fblocks -fvisibility=hidden -Wno-everything '
            f'-ffunction-sections -fdata-sections -I {B}/include -I {B}/modules {opt}')

    n = open(f'{B}/build.ninja', 'w')
    n.write(f'''builddir = {B}
rule cc
  command = {BIN}/clang -MMD -MF $out.d {base} $flags -c $in -o $out
  depfile = $out.d
  deps = gcc
  description = CC $in
rule swift
  command = {BIN}/swiftc -module-name VoidLink -target {TARGET} -sdk {q(SDK)} -resource-dir {q(SWIFTRES)} -swift-version 5 -wmo -num-threads 0 -parse-as-library {'-Onone -g' if a.debug else '-O -g'} -import-objc-header VoidLink/VoidLink-Bridging-Header.h -emit-objc-header-path {B}/VoidLink-Swift.h.new -emit-module-path {B}/VoidLink.swiftmodule -c $flags @{B}/swift.rsp -o {B}/VoidLink-swift.o && (cmp -s {B}/VoidLink-Swift.h.new {B}/VoidLink-Swift.h || cp {B}/VoidLink-Swift.h.new {B}/VoidLink-Swift.h)
  description = SWIFT (whole module)
  restat = 1
  pool = console
rule ar
  command = rm -f $out && {BIN}/llvm-ar crs $out @$out.rsp
  rspfile = $out.rsp
  rspfile_content = $in_newline
  description = AR $out
rule link
  command = {BIN}/clang -target {TARGET} -isysroot {q(SDK)} -fuse-ld=lld -B{q(SDKB)}/toolset/bin -fobjc-arc -fobjc-link-runtime -dead_strip -L{q(SWIFTRES)}/iphoneos -L{q(SDK)}/usr/lib/swift -Wl,-rpath,@executable_path/Frameworks -Wl,-rpath,/usr/lib/swift @$out.rsp $flags -o $out
  rspfile = $out.rsp
  rspfile_content = $in_newline
  description = LINK $out
  pool = console
''')

    objs = {}

    def compile_group(group, files, flags):
        res = []
        for f, fl in files:
            o = f'{B}/obj/{group}/' + f.replace('/', '_').replace(' ', '_') + '.o'
            order = f' || {B}/VoidLink-Swift.h' if group == 'app' else ''
            n.write(f'build {esc(o)}: cc {esc(f)}{order}\n  flags = {flags} {fl}\n')
            res.append(o)
        objs[group] = res
        return res

    # moonlight-common-c: Xcode lists it per file; nanors and reed-solomon come in via rswrapper.c.
    cm = 'moonlight-common/moonlight-common-c'
    cflags = (f'-std=gnu99 -D__APPLE_USE_RFC_3542 -DHAS_SOCKLEN_T=1 -I {cm}/enet/include -I {cm}/nanors -I {cm}/nanors/deps '
              f'-I {cm}/nanors/deps/obl -I {cm}/nanors/deps/simde -I {q(OPENSSL_FW)}/OpenSSL.framework/Headers '
              f'-F {q(OPENSSL_FW)} -iquote {cm}/src -I libs/opus/include/opus')
    compile_group('common', [(s, '') for s in common_src if not s.endswith('win32.c')], cflags)
    n.write(f"build {B}/libmoonlight-common.a: ar {' '.join(esc(o) for o in objs['common'])}\n")

    # CocoaLumberjack (SVGKit dependency)
    cl = f'{V}/CocoaLumberjack/Sources/CocoaLumberjack'
    clsrc = sorted(glob.glob(f'{cl}/*.m') + glob.glob(f'{cl}/Extensions/*.m') + glob.glob(f'{cl}/CLI/*.m'))
    compile_group('lumberjack', [(s, '') for s in clsrc], f'-I {cl}/include -I {cl}/include/CocoaLumberjack -iquote {cl} -iquote {cl}/CLI')
    n.write(f"build {B}/libCocoaLumberjack.a: ar {' '.join(esc(o) for o in objs['lumberjack'])}\n")

    # SVGKit
    sv = f'{V}/SVGKit/Source'
    svinc = ' '.join(f'-iquote {q(d)}' for d in walk_dirs(sv, skip=('SwiftUI', 'AppKit'))) + f' -I {q(sv)}/include -I {cl}/include'
    svsrc = [f for f in glob.glob(f'{sv}/**/*.m', recursive=True) if 'SwiftUI additions' not in f and 'AppKit additions' not in f]
    svsrc.sort()
    compile_group('svgkit', [(s, '') for s in svsrc], f'{svinc} -I {q(SDK)}/usr/include/libxml2')
    n.write(f"build {B}/libSVGKit.a: ar {' '.join(esc(o) for o in objs['svgkit'])}\n")

    # App sources: project phase + Linux shims + SVGKit includes for ObjC
    shims = sorted(glob.glob('linux/shim/*.m') + glob.glob(f'{gen}/*.m'))
    # Built-in remote tunnel (embedded Tailscale, linux/tunnel): needs Go; the app builds without it otherwise.
    tunnel = shutil.which('go') is not None
    if tunnel:
        shims += sorted(glob.glob('linux/tunnel/objc/*.m'))
        gosrc = sorted(glob.glob('linux/tunnel/*.go')) + ['linux/tunnel/go.mod', 'linux/tunnel/go.sum', 'linux/tunnel/build.sh']
        n.write(f"rule gotunnel\n  command = linux/tunnel/build.sh $out {BIN}/clang {q(SDK)}\n  description = GO tunnel\n  pool = console\n")
        n.write(f"build {B}/libvltunnel.a: gotunnel | {' '.join(esc(s) for s in gosrc)}\n")
    else:
        print('warning: go not found, building without the remote tunnel (linux/tunnel)')
    appflags = (f'{inc} {defs} -include VoidLink/Limelight-Prefix.pch -std=gnu17 -I {q(sv)}/include -I {cl}/include')
    cxx = []
    plain = []
    for f, fl in src['c'] + [(s, '') for s in shims]:
        (cxx if f.endswith(('.cpp', '.cc', '.mm')) else plain).append((f, fl))
    # -std per language: gnu++20 for C++ family (a file's own COMPILER_FLAGS comes last and wins)
    res1 = compile_group('app', plain, appflags)
    res2 = compile_group('appxx', cxx, appflags.replace('-std=gnu17', '-std=gnu++20'))

    # Swift
    swift_o = f'{B}/VoidLink-swift.o'
    write_if_changed(f'{B}/swift.rsp', '\n'.join(q(s) for s in src['swift']) + '\n')
    xcc = ' '.join(f'-Xcc -I -Xcc {q(d)} -Xcc -iquote -Xcc {q(d)}' for d in app_incdirs)
    sflags = (f'{xcc} -I {q(svg_mod)} -Xcc -I -Xcc {q(sv)}/include -Xcc -I -Xcc {cl}/include -F {q(OPENSSL_FW)} '
              f'-Xcc -I -Xcc {q(SDK)}/usr/include/libxml2 -Xcc -DVL_LINUX_BUILD=1 -D VL_LINUX_BUILD '
              f'-Xcc -include -Xcc VoidLink/Limelight-Prefix.pch -module-cache-path linux/build/modulecache '
              f'-Xcc -Wno-everything -suppress-warnings -I {B}/modules -Xcc -I -Xcc {B}/modules -Xcc -I -Xcc {B}/include')
    n.write(f"build {swift_o} | {B}/VoidLink-Swift.h: swift {' '.join(esc(s) for s in src['swift'])} | {B}/modules/SVGKit/module.modulemap\n  flags = {sflags}\n")

    # Link
    inputs = [swift_o] + res1 + res2 + [f'{B}/libmoonlight-common.a', f'{B}/libSVGKit.a', f'{B}/libCocoaLumberjack.a']
    if tunnel:
        inputs.append(f'{B}/libvltunnel.a')
    ldflags = (f'-Llibs/FFmpeg/lib/iOS -Llibs/SDL2/lib/iOS -Llibs/opus/lib/iOS -lavcodec -lavformat -lavutil -lSDL2 -lopus '
               f'-lxml2 -lz -lbz2 -liconv -lc++ -F {q(OPENSSL_FW)} -framework OpenSSL '
               f'-framework UIKit -framework Foundation -framework CoreData -framework CoreGraphics -framework CoreMotion '
               f'-framework ExternalAccessory -framework GameController -framework StoreKit -framework CoreFoundation '
               f'-framework Metal -framework MetalKit -framework QuartzCore -framework AVFoundation -framework AudioToolbox '
               f'-framework CoreAudio -framework CoreVideo -framework CoreMedia -framework VideoToolbox -framework CoreHaptics '
               f'-framework SwiftUI -framework Combine -framework Security -framework CoreBluetooth -framework ImageIO '
               f'-framework MobileCoreServices -framework UniformTypeIdentifiers -framework CoreText -framework OpenGLES')
    if tunnel:
        ldflags += ' -lresolv -framework SystemConfiguration -framework Network'
    exe = f'{B}/VoidLink'
    n.write(f"build {exe}: link {' '.join(esc(i) for i in inputs)}\n  flags = {ldflags}\n")
    n.write(f'default {exe}\n')
    n.close()

    if a.no_run:
        return
    tgt = [] if a.target == 'all' else [a.target]
    env = dict(os.environ, PATH=f"{BIN}:{os.environ['PATH']}")
    rc = subprocess.run(['ninja', '-f', f'{B}/build.ninja', '-k', str(a.k)] + tgt, env=env).returncode
    sys.exit(rc)


if __name__ == '__main__':
    main()
