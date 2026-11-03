# Building VoidLink on Linux

`xtool dev` only builds SwiftPM projects, and VoidLink is an Xcode project whose Swift and
Objective-C call each other, so it can't be a SwiftPM package. This directory builds it directly with
xtool's Darwin SDK and the swiftly toolchain. [`ipadctl`](../../ipadctl/README.md) signs and installs it.

    python3 linux/update.py                     # build, package and install the everyday copy
    python3 linux/update.py --test smoke        # test with the agent, then put the everyday copy back if it passes
    python3 linux/update.py --test smoke --keep-agent   # leave the agent copy installed afterwards
    python3 linux/update.py --no-install        # only build and package

Rebuilds are incremental: under 2 seconds after editing a shim or Objective-C file, and about 100 seconds after
editing Swift, which compiles as one unit. Objective-C only rebuilds if the generated Swift header changed.

The installed app is `com.maxphilpott.voidlink.G76SB49F95`. Don't use `xtool install`, because it would delete
the certificate SideStore uses; see the ipadctl README.

The source list comes from `VoidLink.xcodeproj`, so files added to the Xcode project are picked up.
Dependencies are pinned to the project's `Package.resolved` and live in `linux/vendor/` (gitignored):
SVGKit 3.0.0, CocoaLumberjack 3.9.0 and the OpenSSL 3.3.2000 xcframework.

## What replaces Xcode's resource compilers

| Xcode tool | Replacement | Where |
|---|---|---|
| ibtool | Storyboard XML is shipped and interpreted at runtime through swizzled UIKit entry points | `shim/VLStoryboard.m` |
| actool | Loose PNGs plus `Assets/index.plist`, with `UIImage imageNamed:` swizzled; SVG/PDF sets are rasterised at 1x-3x | `package.py`, `shim/VLRuntimeShims.m` |
| momc | Generated model classes and a programmatic `NSManagedObjectModel` | `gen_coredata.py` |
| metal | Shader source is compiled on the device at first use | `shim/VLRuntimeShims.m` |
| xcstringstool | `Localizable.xcstrings` becomes per-language `.strings` files | `package.py` |
| compiler-rt | `__isPlatformVersionAtLeast` is implemented in the shim | `shim/VLRuntimeShims.m` |

The only upstream source edit is the `VL_LINUX_BUILD` block in `VoidLink/Metal/MetalVideoRenderer.m`.

## Known differences from an Xcode build

- `mul.lproj/*.xcstrings` (storyboard translations) aren't applied, so storyboard text is English.
- The launch screen is the blank `UILaunchScreen`.
- Minimum OS is raised from 14.0 to 17.0 to avoid Swift back-deployment libraries.
- `ENABLE_APP_STORE_RESTRICTIONS` is off, so the default Steam entry isn't hidden.
- The storyboard runtime covers only elements these storyboards use. Unhandled ones log
  `[VLStoryboard]`; watch for them with `idevicesyslog | grep VLStoryboard`.

## Differences from the App Store app

Compared against com.voidlinkextreme.iOS 3.5.12 (550) on the iPad.

- **Drawing Toolkit:** the Pencil settings section and pressure curve are gated on the store's bundle IDs and tied
  to a paid add-on, so they stay hidden here. They haven't been patched open.
- **GameSir G8 rumble:** `isProductionBuild` turns it off for this bundle ID.

Installed directly, the app has its own Info.plist, so iOS shows Game Mode: On. In LiveContainer the host's plist
applies instead, and that has no `GCSupportsGameMode` or `_nvstream._tcp`.

## Running in LiveContainer (optional)

Turn LiveContainer's multitask mode off for VoidLink. VoidLink hides the status bar and lays out for that,
but in multitask mode the host window still draws one over the toolbar. `ipadctl` keeps this setting
(`MultitaskSpecified = 1` in `LCAppInfo.plist`) across updates.

## Tests that affect the PC

`linux/tests/stream.json` starts a real session on the host. On Max-PC, Launch can start "iPad laptop", whose
Sunshine prep script turns the physical displays off until the app is quit on the host. Only run it when the
user has agreed and isn't using the PC. If a run leaves the displays off, `~/.local/bin/ipad-laptop-undo.fish`
restores them. Stream tests fail with a `Connection Error` if the PC has no display on. `stream-desktop.json` uses the `desktop` app, which has no prep scripts and leaves the displays
alone, though it does move the PC's audio to Sunshine's sink for the session. Both stream tests resume a session
that was left running, and quit it when they finish, which ends the session and restores the audio straight away.
If a test is killed first, Sunshine takes about a minute to notice. `smoke.json` and `layout-editor.json` don't start a stream.

## Rebuilding after a toolchain update

See the compat library notes for swiftly's toolchain; `swift` won't start on CachyOS without them.
