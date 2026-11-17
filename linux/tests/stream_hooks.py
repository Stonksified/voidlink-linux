"""PC-side checks for stream-input.json. Each one sends something through the app and looks for it on the PC.

Input never reaches the desktop, because host_input grabs Sunshine's virtual devices first. Nothing is sent
unless the keyboard and mouse are grabbed, which input_is_captured checks.
"""
import glob
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import host_input  # noqa: E402
from host_input import EV_KEY  # noqa: E402

sys.path.insert(0, os.path.expanduser('~/Projects/ipadctl'))
from ipadctl_core.runner import StepFailed  # noqa: E402

BTN_LEFT, BTN_SOUTH, KEY_F13 = 272, 304, 183
HID_F13 = 0x68
TONE_HZ = 1000
MIN_FPS_UNDER_MOTION = 50
BUSY_GPU_PERCENT = 50
recorder = None
motion = None


def setup(run):
    global recorder
    recorder = host_input.Recorder().__enter__()


def teardown(run):
    if motion and motion.poll() is None:
        motion.terminate()
    if recorder:
        recorder.__exit__()


def _agent(run, cmd, **params):
    reply = run.client.call(cmd, **params)
    if not reply.get('ok'):
        raise StepFailed(f'{cmd}: {reply.get("error")}')
    return reply


def _wait_for(mark, test, what, seconds=4):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = [e for e in recorder.since(mark) if test(e)]
        if found:
            return found
        time.sleep(0.05)
    seen = sorted({(e[1], e[2], e[3]) for e in recorder.since(mark)})
    raise StepFailed(f'{what} never reached the PC; saw {seen or "nothing"}')


def input_is_captured(run, step):
    grabbed = recorder.grabbed()
    for needed in ('libvirtualhid Keyboard', 'libvirtualhid Mouse'):
        if needed not in grabbed:
            raise StepFailed(f'{needed} isn\'t grabbed, so input would reach the desktop: {grabbed} {recorder.failed}')
    return {'grabbed': grabbed}


def keyboard(run, step):
    mark = recorder.mark()
    _agent(run, 'key', **{'class': 'StreamView', 'keyCode': HID_F13})
    found = _wait_for(mark, lambda e: e[2] == EV_KEY and e[3] == KEY_F13, 'the key press')
    _wait_for(mark, lambda e: e[2] == EV_KEY and e[3] == KEY_F13 and e[4] == 0, 'the key release')
    return {'device': found[0][1]}


def mouse(run, step):
    mark = recorder.mark()
    reply = _agent(run, 'mouse', **{'class': 'StreamFrameViewController', 'key': '_controllerSupport',
                                    'selector': 'registerMouseCallbacks:', 'dx': 400, 'dy': 300, 'click': True})
    if not reply.get('clicked'):
        raise StepFailed(f'the app didn\'t take the mouse button: {reply}')
    if reply.get('moved'):
        _wait_for(mark, lambda e: e[2] == host_input.EV_REL, 'mouse movement')
    _wait_for(mark, lambda e: e[2] == EV_KEY and e[3] == BTN_LEFT, 'the mouse click')
    return {'moved': reply.get('moved')}


def touch(run, step):
    mark = recorder.mark()
    _agent(run, 'touch', fingers=[[1000, 350]], to=[[1040, 390]], duration=0.3, allowStream=True)
    found = _wait_for(mark, lambda e: True, 'the touch')
    return {'devices': sorted({e[1] for e in found})}


KEY_F22, REL_HWHEEL_HI_RES, REL_WHEEL_HI_RES = 194, 12, 11


def swipe3(run, step):
    """Three fingers swiping left: F22 held, horizontal scrolling in between, and no touches."""
    mark = recorder.mark()
    _agent(run, 'touch', fingers=[[500, 400], [600, 400], [700, 400]], to=[[300, 400], [400, 400], [500, 400]],
           duration=0.4, allowStream=True)
    time.sleep(1.5)
    events = recorder.since(mark)
    summary = sorted({(e[1], e[2], e[3]) for e in events})
    down = [e for e in events if e[2] == EV_KEY and e[3] == KEY_F22 and e[4] == 1]
    up = [e for e in events if e[2] == EV_KEY and e[3] == KEY_F22 and e[4] == 0]
    if not down or not up:
        raise StepFailed(f'F22 press/release missing ({len(down)}/{len(up)}); saw {summary or "nothing"}')
    travel = sum(e[4] for e in events if e[2] == host_input.EV_REL and e[3] == REL_HWHEEL_HI_RES
                 and down[0][0] <= e[0] <= up[-1][0])
    vertical = sum(e[4] for e in events if e[2] == host_input.EV_REL and e[3] == REL_WHEEL_HI_RES)
    if abs(travel) < 100:
        raise StepFailed(f'no horizontal scrolling while F22 was held: {travel}; saw {summary}')
    touches = [e for e in events if 'Touchscreen' in e[1]]
    if touches:
        raise StepFailed(f'{len(touches)} touch events reached the PC during the swipe')
    return {'hwheel': travel, 'wheel': vertical}


def two_fingers_still_touch(run, step):
    mark = recorder.mark()
    _agent(run, 'touch', fingers=[[500, 400], [700, 400]], to=[[450, 400], [750, 400]], duration=0.3, allowStream=True)
    found = _wait_for(mark, lambda e: 'Touchscreen' in e[1], 'the two-finger touch')
    time.sleep(0.5)
    if any(e[2] == EV_KEY and e[3] == KEY_F22 for e in recorder.since(mark)):
        raise StepFailed('two fingers were taken for a swipe')
    return {'events': len(found)}


def gamepad(run, step):
    mark = recorder.mark()
    _agent(run, 'gamepad', action='connect')
    time.sleep(2.5)
    for _ in range(3):
        _agent(run, 'gamepad', action='press', element='GCInputButtonA')
        time.sleep(0.5)
    try:
        found = _wait_for(mark, lambda e: e[2] == EV_KEY and e[3] == BTN_SOUTH, 'the controller button')
    finally:
        _agent(run, 'gamepad', action='disconnect')
    return {'device': found[0][1]}


def _tone_file(directory):
    path = os.path.join(directory, 'tone.wav')
    rate = 48000
    with wave.open(path, 'wb') as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(rate)
        frames = bytearray()
        for i in range(rate * 3):
            sample = int(9000 * math.sin(2 * math.pi * TONE_HZ * i / rate)).to_bytes(2, 'little', signed=True)
            frames += sample + sample
        f.writeframes(bytes(frames))
    return path


def audio(run, step):
    sink = subprocess.run(['pactl', 'get-default-sink'], capture_output=True, text=True, check=True).stdout.strip()
    if 'sunshine' not in sink:
        raise StepFailed(f'the default sink is {sink}, so the tone wouldn\'t be streamed')
    _agent(run, 'audioProbe', action='start')
    time.sleep(0.5)
    with tempfile.TemporaryDirectory() as work:
        _agent(run, 'audioProbe', action='start')
        subprocess.run(['pw-play', '--target', sink, _tone_file(work)], check=True, timeout=10)
    reply = _agent(run, 'audioProbe', action='read')
    if reply['buffers'] < 50 or reply['peak'] < 0.02:
        raise StepFailed(f'the tone didn\'t reach the app\'s player: {reply}')
    if not TONE_HZ * 0.85 < reply['hz'] < TONE_HZ * 1.15:
        raise StepFailed(f'the app played the wrong pitch, wanted {TONE_HZ} Hz: {reply}')
    return {'peak': round(reply['peak'], 3), 'hz': round(reply['hz']), 'buffers': reply['buffers']}


def _rendering_fps(run):
    text = _agent(run, 'call', **{'class': 'StreamFrameViewController', 'key': '_streamMan',
                                  'selector': 'getStatsOverlayText:', 'arg': 3}).get('result', '')
    match = re.search(r'Rendering FPS: \d+x\d+ ([\d.]+)', text)
    if not match:
        raise StepFailed(f'no frame rate in the stats: {text[:200]!r}')
    return float(match[1])


def nothing_leaked(run, step):
    if recorder.leaked:
        kinds = sorted({(e[1], e[2], e[3]) for e in recorder.leaked})
        raise StepFailed(f'{len(recorder.leaked)} events got past the grab and could have reached the desktop: {kinds}')
    return {'recorded': len(recorder.events)}


def discovery(run, step):
    """The app's own mDNS browser has to have found the PC, separately from its saved address."""
    deadline = time.monotonic() + step.get('timeout', 30)
    found = ''
    while time.monotonic() < deadline:
        found = _agent(run, 'call', **{'class': 'MainFrameViewController', 'key': '_discMan._mdnsMan.services',
                                       'selector': 'description'}).get('result', '')
        if '_nvstream._tcp' in found:
            return {'found': found.count('_nvstream._tcp')}
        time.sleep(1)
    raise StepFailed(f'mDNS found nothing in {step.get("timeout", 30)}s: {found!r}')


def _gpu_busy():
    """The busiest GPU's load, from a few samples over a second, or 0 if the PC doesn't report one."""
    readings = []
    for _ in range(5):
        for path in glob.glob('/sys/class/drm/card*/device/gpu_busy_percent'):
            with open(path) as f:
                readings.append(int(f.read()))
        time.sleep(0.2)
    return max(readings, default=0)


def video_under_motion(run, step):
    busy = _gpu_busy()
    global motion
    # A small spinning cube, closed again below, so the desktop changes on every frame. `timeout` also ends it.
    motion = subprocess.Popen(['timeout', '25', 'vkcube', '--width', '240', '--height', '240'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(5)
        if motion.poll() is not None:
            raise StepFailed('the cube that makes the motion wouldn\'t start')
        samples = []
        for _ in range(6):
            samples.append(_rendering_fps(run))
            time.sleep(1.5)
    finally:
        motion.terminate()
        motion.wait(5)
    best = max(samples)
    if best < MIN_FPS_UNDER_MOTION and busy >= BUSY_GPU_PERCENT:
        # Something else on the PC, such as a local model, is using the encoder's GPU. That says nothing about
        # the app, so neither pass nor fail it, and say so rather than hide it.
        run.log(f'WARNING frame rate not checked: {best:.0f} fps, but another program had the GPU {busy}% busy')
        return {'fps': samples, 'gpuBusy': busy, 'inconclusive': True}
    if best < MIN_FPS_UNDER_MOTION:
        raise StepFailed(f'only {best:.0f} fps under motion, wanted {MIN_FPS_UNDER_MOTION}: {samples}')
    return {'fps': samples, 'gpuBusy': busy}
