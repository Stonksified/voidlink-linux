<p align="center"><img src="branding/orbit-icon.png" width="128" alt="Orbit icon"></p>

# Orbit - a Moonlight fork

Orbit streams games and the desktop from a PC running [Sunshine](https://github.com/LizardByte/Sunshine)
(or GeForce Experience) to an iPad or iPhone. It is a personal fork of
[VoidLink](https://github.com/The-Fried-Fish/VoidLink-previously-moonlight-zwm), which is itself a fork of
[Moonlight for iOS](https://github.com/moonlight-stream/moonlight-ios). Everything VoidLink does, Orbit does too;
the changes below are what this fork adds.

## What's different from VoidLink

- **New name and look.** Orbit has its own icon, a violet accent colour (`#7B6CF6`) and a simpler About screen
  that credits both upstream projects.
- **Built entirely on Linux.** No Mac or Xcode needed: `linux/` builds the Xcode project with the Swift toolchain
  and a Darwin SDK, replaces Xcode's resource compilers with runtime shims, packages an IPA and signs it.
  See [linux/README.md](linux/README.md).
- **Built-in remote tunnel.** Orbit embeds Tailscale (userspace WireGuard), so you can reach your PC from networks
  that block VPN apps or need a captive-portal login (eduroam and similar), without installing anything else.
  It is only used when the PC can't be reached directly.
- **Trackpad gestures.** Trackpad pinches and three-finger swipes on the screen are forwarded to the PC (as held
  F23/F22 plus scrolling) for a host-side helper to turn back into desktop gestures.
- **Drawing Toolkit unlocked.** The Pencil settings and pressure curve, a paid add-on in the App Store build, are
  available in this build.
- **Fully automated tests.** `linux/test_all.py` installs a test build on a connected iPad and checks start-up,
  PC discovery, the layout editor, and a real stream: keyboard, mouse, touch, controller, audio and frame rate,
  read back from the PC.

This branch tracks VoidLink's latest `Integration` branch, including its wired (USB) streaming, Shortcuts/deep-link
targets and orientation lock while streaming.

## Building and installing

    python3 linux/update.py               # build, package and install to the connected device
    python3 linux/update.py --no-install  # only build: linux/build/release/VoidLink.ipa
    python3 linux/test_all.py --no-stream # run the tests that don't start a stream on the PC

Requirements, signing and the full test list are in [linux/README.md](linux/README.md). The app icon is generated
by `branding/make_icon.py`.

Internally the Xcode target, Swift module and folders keep the `VoidLink` name so that upstream changes merge
cleanly.

## License

GPL-3.0, the same as Moonlight and VoidLink. See [LICENSE.txt](LICENSE.txt).

## Credits

Orbit would not exist without these projects and the people behind them.

**Moonlight** - the open-source GameStream client that started it all.
[moonlight-stream/moonlight-ios](https://github.com/moonlight-stream/moonlight-ios) and
[moonlight-common-c](https://github.com/moonlight-stream/moonlight-common-c), by Cameron Gutman and
[all Moonlight contributors](https://github.com/moonlight-stream/moonlight-ios/graphs/contributors).

**VoidLink** - the redesigned, heavily extended Moonlight fork Orbit is built on.
[The-Fried-Fish/VoidLink-previously-moonlight-zwm](https://github.com/The-Fried-Fish/VoidLink-previously-moonlight-zwm),
by True砖家 (True Zhuanjia) ([@TrueZhuangJia](https://github.com/TrueZhuangJia)) and contributors
[@stefanilijev97](https://github.com/stefanilijev97), [@Acaki](https://github.com/Acaki),
[@seastwood](https://github.com/seastwood), [@Danos0100](https://github.com/Danos0100),
[@xzzpig](https://github.com/xzzpig) and [@King0fSpace](https://github.com/King0fSpace).
VoidLink is also [on the App Store](https://apps.apple.com/app/voidlink/id6747717070); please support it there.
