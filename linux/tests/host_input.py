"""Record what a stream sends to Sunshine's virtual input devices, without it reaching the desktop.

Each device is grabbed with EVIOCGRAB as soon as it appears, so its events come to this process only and the
compositor sees nothing. The grabs end when the process does, however it ends. A second, ungrabbed reader on
each device proves it: the kernel gives a grabbed device's events to the grabber alone, so anything that reader
sees could also have reached the desktop, and is counted in `leaked`.
"""
import fcntl
import os
import re
import select
import struct
import threading
import time

EVIOCGRAB = 0x40044590
EVENT = struct.Struct('llHHi')
EV_KEY, EV_REL, EV_ABS = 1, 2, 3
NAMES = re.compile(r'libvirtualhid|sunshine|x-box|xbox|dualsense|dualshock|nintendo|moonlight', re.I)


def virtual_devices(text=None):
    """{event node name: device name} for the devices a stream can send to."""
    if text is None:
        with open('/proc/bus/input/devices') as f:
            text = f.read()
    found = {}
    for block in text.split('\n\n'):
        name = re.search(r'^N: Name="(.*)"', block, re.M)
        node = re.search(r'^H: Handlers=.*\b(event\d+)', block, re.M)
        if name and node and NAMES.search(name[1]):
            found[node[1]] = name[1]
    return found


class Recorder:
    def __init__(self):
        self.events = []
        self.leaked = []
        self._watchers = {}
        self.failed = {}
        # Anything already here that isn't Sunshine's is a real controller on the PC, so leave it alone.
        self._ignored = {node for node, name in virtual_devices().items() if 'libvirtualhid' not in name}
        self._fds = {}
        self._names = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._scan()
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join(2)
        for fd in [*self._fds.values(), *self._watchers.values()]:
            os.close(fd)

    def _scan(self):
        devices = virtual_devices()
        for node, fd in list(self._fds.items()):
            if node not in devices:
                os.close(fd)
                del self._fds[node]
                os.close(self._watchers.pop(node))
        for node, name in devices.items():
            if node in self._fds or node in self._ignored:
                continue
            try:
                fd = os.open(f'/dev/input/{node}', os.O_RDONLY | os.O_NONBLOCK)
            except OSError as e:
                self.failed[name] = str(e)
                continue
            try:
                fcntl.ioctl(fd, EVIOCGRAB, 1)
            except OSError as e:
                os.close(fd)
                self.failed[name] = str(e)
                continue
            self.failed.pop(name, None)
            self._fds[node] = fd
            self._names[fd] = name
            watcher = os.open(f'/dev/input/{node}', os.O_RDONLY | os.O_NONBLOCK)
            self._watchers[node] = watcher
            self._names[watcher] = name

    def _read(self, fd):
        try:
            data = os.read(fd, EVENT.size * 64)
        except OSError:
            return []
        events = []
        for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _, _, kind, code, value = EVENT.unpack_from(data, offset)
            if kind in (EV_KEY, EV_REL, EV_ABS):
                events.append((time.monotonic(), self._names[fd], kind, code, value))
        return events

    def _run(self):
        while not self._stop.is_set():
            self._scan()
            grabs = set(self._fds.values())
            everything = [*grabs, *self._watchers.values()]
            if not everything:
                time.sleep(0.01)
                continue
            for fd in select.select(everything, [], [], 0.01)[0]:
                (self.events if fd in grabs else self.leaked).extend(self._read(fd))

    def grabbed(self):
        return sorted(self._names[fd] for fd in self._fds.values())

    def mark(self):
        return len(self.events)

    def since(self, mark):
        return self.events[mark:]
