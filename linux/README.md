# Building Orbit on Linux

The Xcode target, Swift module and source folders keep upstream's `VoidLink` names so upstream merges stay clean;
only the user-facing branding is Orbit.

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

- **Drawing Toolkit:** gated on the store's bundle IDs and a paid add-on upstream; `IAPManager.swift`,
  `PublicUtils.swift` and `OnScreenWidgetView.swift` treat a non-store bundle ID as owning the Pencil Pro Pack.
- **GameSir G8 rumble:** `isProductionBuild` turns it off for this bundle ID.

Installed directly, the app has its own Info.plist, so iOS shows Game Mode: On. In LiveContainer the host's plist
applies instead, and that has no `GCSupportsGameMode` or `_nvstream._tcp`.

## Running in LiveContainer (optional)

Turn LiveContainer's multitask mode off for VoidLink. VoidLink hides the status bar and lays out for that,
but in multitask mode the host window still draws one over the toolbar. `ipadctl` keeps this setting
(`MultitaskSpecified = 1` in `LCAppInfo.plist`) across updates.

## Running every test

    python3 linux/test_all.py              # everything, with no one at the iPad or the PC
    python3 linux/test_all.py --no-stream  # leave the PC alone

It needs the iPad unlocked on USB and, for streams, a display on and Sunshine running, and it stops at once if not.
It puts the everyday copy back at the end and exits non-zero if anything failed.

| Check | How it's proved |
|---|---|
| Keyboard, mouse, touch, controller | Sent through the app, then read from Sunshine's virtual device on the PC |
| Nothing reaches the desktop | The devices are grabbed first, and a second reader fails the test if it sees an event |
| Audio | A 1 kHz tone played into Sunshine's sink is measured, with its pitch, as the app hands it to iOS |
| 60 fps under motion | A small spinning cube on the PC for a few seconds, read from the app's own stats |
| PC discovery | The app's mDNS browser has to find the PC |

The frame rate needs a free GPU. If another program has it over 50% busy, such as a local model, a low figure is
reported as "not checked" and doesn't fail the run.

Limits: the agent can touch for real and iOS provides a real virtual controller, but it can't create hardware
keyboard or mouse events, so those start at the app's handlers, not at the Bluetooth or USB device. Audio is
measured before iOS plays it, so nothing checks the speakers. Nothing judges picture quality.

## Tests that affect the PC

`linux/tests/stream.json` starts a real session on the host. On Max-PC, Launch can start "iPad laptop", whose
Sunshine prep script turns the physical displays off until the app is quit on the host. Only run it when the
user has agreed and isn't using the PC. If a run leaves the displays off, `~/.local/bin/ipad-laptop-undo.fish`
restores them. Stream tests fail with a `Connection Error` if the PC has no display on. `stream-desktop.json` uses the `desktop` app, which has no prep scripts and leaves the displays
alone, though it does move the PC's audio to Sunshine's sink for the session. Both stream tests resume a session
that was left running, and quit it when they finish, which ends the session and restores the audio straight away.
If a test is killed first, Sunshine takes about a minute to notice. `stream-input.json` does the same and also shows the small cube for a few seconds. `test_all.py` never runs
`stream.json`. `smoke.json`, `layout-editor.json` and `discovery.json` don't start a stream.

## Rebuilding after a toolchain update

See the compat library notes for swiftly's toolchain; `swift` won't start on CachyOS without them.

## Built-in remote tunnel (`linux/tunnel`)

VoidLink can't make a system VPN (NetworkExtension needs a paid team), so it embeds Tailscale (`tsnet`, userspace
WireGuard) and forwards Sunshine's ports (TCP 47984/47989/48010, UDP 47998-48002/48010) from `127.0.0.1` to the PC's
tailnet address. `objc/VLTunnel.m` swizzles `DiscoveryWorker` so `127.0.0.1` is the last address tried for a paired
PC, and `TemporaryHost rememberAddress:` so it's never saved to the host's address pool, asks once to sign in to Tailscale, and shows "Remote tunnel: direct/relayed"
when a stream goes through it. 127.0.0.1 isn't a private address, so moonlight-common-c streams in remote mode (1024-byte
packets). Tailscale chooses direct UDP or its HTTPS (TCP 443) relays by itself.

- Needs `go` at build time; without it the app builds without the tunnel. `build.sh` cross-compiles a c-archive.
- Node `voidlink-ipad`; state and `tunnel.log` in Library/Application Support/VLTunnel:
  `ipadctl logs --file "../Library/Application Support/VLTunnel/tunnel.log" com.maxphilpott.voidlink.G76SB49F95`
- Off switch: user default `vlTunnelEnabled = NO` (also the "Turn off remote access" button in the sign-in prompt).
- One PC only: the target is the first paired host seen (matched by name, then by known tailnet address).
