"""Proves the recorder against a real kernel input device, so a broken grab can't pass unnoticed."""
import os
import sys
import time
import unittest

import evdev

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import host_input

SAMPLE = '''I: Bus=0003 Vendor=0000
N: Name="libvirtualhid Keyboard"
H: Handlers=sysrq kbd event21 rfkill

I: Bus=0003 Vendor=1038
N: Name="SteelSeries Arctis"
H: Handlers=event5

I: Bus=0003 Vendor=045e
N: Name="Sunshine (libvirtualhid) X-Box Series Controller"
H: Handlers=event30 js1
'''


def wait_until(test, seconds=2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not test():
        time.sleep(0.01)
    return test()


class VirtualDeviceTests(unittest.TestCase):
    def test_finds_only_streaming_devices(self):
        self.assertEqual(host_input.virtual_devices(SAMPLE), {
            'event21': 'libvirtualhid Keyboard',
            'event30': 'Sunshine (libvirtualhid) X-Box Series Controller'})


class RealDeviceTests(unittest.TestCase):
    def press(self, device):
        device.write(evdev.ecodes.EV_KEY, evdev.ecodes.KEY_F13, 1)
        device.syn()
        device.write(evdev.ecodes.EV_KEY, evdev.ecodes.KEY_F13, 0)
        device.syn()

    def make(self, name):
        capabilities = {evdev.ecodes.EV_KEY: [evdev.ecodes.KEY_F13]}
        return evdev.UInput(capabilities, name=name)

    def test_grabbed_device_is_recorded_and_nothing_else_can_read_it(self):
        with self.make('libvirtualhid Test') as device, host_input.Recorder() as recorder:
            self.assertTrue(wait_until(lambda: 'libvirtualhid Test' in recorder.grabbed()))
            outsider = evdev.InputDevice(device.device.path)
            self.press(device)
            self.assertTrue(wait_until(lambda: len(recorder.events) >= 2))
            time.sleep(0.1)
            self.assertIsNone(outsider.read_one())
            self.assertEqual(recorder.leaked, [])
            outsider.close()

    def test_an_ungrabbed_device_counts_as_a_leak(self):
        with self.make('libvirtualhid Test') as device, host_input.Recorder() as recorder:
            self.assertTrue(wait_until(lambda: 'libvirtualhid Test' in recorder.grabbed()))
            for fd in recorder._fds.values():
                if recorder._names[fd] == 'libvirtualhid Test':
                    host_input.fcntl.ioctl(fd, host_input.EVIOCGRAB, 0)
            self.press(device)
            self.assertTrue(wait_until(lambda: recorder.leaked))

    def test_a_device_already_on_the_pc_is_left_alone(self):
        with self.make('X-Box Test Pad') as device, host_input.Recorder() as recorder:
            time.sleep(0.1)
            self.assertNotIn('X-Box Test Pad', recorder.grabbed())
            self.press(device)
            time.sleep(0.1)
            self.assertEqual(recorder.events, [])

    def test_a_controller_appearing_later_is_grabbed(self):
        with host_input.Recorder() as recorder, self.make('Sunshine X-Box Test Pad'):
            self.assertTrue(wait_until(lambda: 'Sunshine X-Box Test Pad' in recorder.grabbed()))


if __name__ == '__main__':
    unittest.main()
