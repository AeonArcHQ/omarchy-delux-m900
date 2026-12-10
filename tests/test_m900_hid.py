import errno
import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("m900_hid", str(ROOT / "m900-hid"))
spec = importlib.util.spec_from_loader("m900_hid", loader)
m900_hid = importlib.util.module_from_spec(spec)
loader.exec_module(m900_hid)

# Receiver interfaces as seen on 2026-10-22: hidraw1 is the mouse itself,
# hidraw2 the vendor interface with input report 3.
MOUSE_DESCRIPTOR = bytes.fromhex("05010902a1010901a100850105091901")
VENDOR_DESCRIPTOR = bytes.fromhex(
    "05010980a10185010501198129831500250195037501810695017505810 1c0"
    "050c0901a1018502150026800319002a8003751095018100c0"
    "050a0900a101850319a029a0150025007508950481 02c0".replace(" ", ""))


def make_node(sysfs, name, hid_id, descriptor):
    device = sysfs / name / "device"
    device.mkdir(parents=True)
    (device / "uevent").write_text(f"DRIVER=hid-generic\nHID_ID={hid_id}\n")
    (device / "report_descriptor").write_bytes(descriptor)


class FindDeviceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sysfs = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_picks_the_vendor_interface_of_the_receiver(self):
        make_node(self.sysfs, "hidraw1", m900_hid.HID_ID, MOUSE_DESCRIPTOR)
        make_node(self.sysfs, "hidraw2", m900_hid.HID_ID, VENDOR_DESCRIPTOR)
        self.assertEqual(m900_hid.find_devices(self.sysfs), ["/dev/hidraw2"])

    def test_ignores_other_devices_with_the_same_collection(self):
        make_node(self.sysfs, "hidraw0", "0003:0000046D:0000C52B", VENDOR_DESCRIPTOR)
        self.assertEqual(m900_hid.find_devices(self.sysfs), [])

    def test_reports_every_receiver_candidate(self):
        make_node(self.sysfs, "hidraw2", m900_hid.HID_ID, VENDOR_DESCRIPTOR)
        make_node(self.sysfs, "hidraw4", m900_hid.HID_ID, VENDOR_DESCRIPTOR)
        self.assertEqual(m900_hid.find_devices(self.sysfs), ["/dev/hidraw2", "/dev/hidraw4"])


class DecodeTest(unittest.TestCase):
    # Real reports from 2026-10-22 (docs/re/findings.md).
    def test_on_battery(self):
        self.assertEqual(m900_hid.decode(bytes.fromhex("033d40014d")),
                         {"event": "power", "state": "discharging", "level": 77})

    def test_charging_keeps_the_level(self):
        self.assertEqual(m900_hid.decode(bytes.fromhex("033d400346")),
                         {"event": "power", "state": "charging", "level": 70})

    def test_full_reads_as_100(self):
        self.assertEqual(m900_hid.decode(bytes.fromhex("033d400200")),
                         {"event": "power", "state": "full", "level": 100})

    def test_other_events_and_bad_levels_are_skipped(self):
        self.assertIsNone(m900_hid.decode(bytes.fromhex("033d500004")))  # ACK
        self.assertIsNone(m900_hid.decode(bytes.fromhex("033d400100")))
        self.assertIsNone(m900_hid.decode(bytes.fromhex("033d4001")))

    # 2026-10-22: the DPI button cycled 03 3d 10 04 00, 03 3d 10 05 00...
    def test_dpi_button_reports_the_stage(self):
        self.assertEqual(m900_hid.decode(bytes.fromhex("033d100400")),
                         {"event": "dpi", "stage": 4})
        self.assertIsNone(m900_hid.decode(bytes.fromhex("033d100900")))

    def test_rate_shortcut_reports_the_index(self):
        self.assertEqual(m900_hid.decode(bytes.fromhex("033d204400")),
                         {"event": "polling", "index": 3})

    def test_reports_from_another_model_are_ignored(self):
        self.assertIsNone(m900_hid.decode(bytes.fromhex("0310400107")))
        self.assertIsNone(m900_hid.decode(bytes.fromhex("0310100400")))
        self.assertIsNone(m900_hid.decode(bytes.fromhex("0310204400")))

    def test_dpi_and_polling_accept_model_zero(self):
        self.assertEqual(m900_hid.decode(bytes.fromhex("0300100400")),
                         {"event": "dpi", "stage": 4})
        self.assertEqual(m900_hid.decode(bytes.fromhex("0300204400")),
                         {"event": "polling", "index": 3})


class CommandTest(unittest.TestCase):
    def test_ack_names_the_report_and_status(self):
        self.assertEqual(m900_hid.ack_for(bytes.fromhex("033d500006")), (0x06, 0))
        self.assertIsNone(m900_hid.ack_for(bytes.fromhex("033d40014d")))

    def test_ack_ignores_another_model_and_accepts_model_zero(self):
        self.assertEqual(m900_hid.ack_for(bytes.fromhex("0300500006")), (0x06, 0))
        self.assertIsNone(m900_hid.ack_for(bytes.fromhex("0310500006")))

    def test_only_known_reports_with_a_matching_length_are_sent(self):
        self.assertEqual(m900_hid.parse_packet("06090144bb00000000")[0], 0x06)
        for bad in ("06090144bb", "08030100", "zz", ""):
            with self.assertRaises(ValueError, msg=bad):
                m900_hid.parse_packet(bad)

    def test_bad_arguments_never_touch_the_device(self):
        self.assertEqual(m900_hid.apply([]), {"ok": False, "error": "invalid"})
        self.assertEqual(m900_hid.apply(["{}"]), {"ok": False, "error": "invalid"})
        self.assertEqual(m900_hid.apply(["[]", "06090144bb00000000"]), {"ok": False, "error": "invalid"})
        self.assertEqual(m900_hid.apply(["{}", "0803010000"]), {"ok": False, "error": "invalid"})

    def test_profile_is_written_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "delux-m900" / "profile.json"
            m900_hid.save_profile({"polling": 3}, path)
            self.assertEqual(path.read_text(), '{\n  "polling": 3\n}\n')
            self.assertFalse(path.with_suffix(".tmp").exists())

    def test_ioctl_number_matches_the_one_used_on_hardware(self):
        self.assertEqual(m900_hid.hidiocsfeature(9), 0xC0094806)

    def test_packets_are_sent_on_the_given_descriptor_without_reopening(self):
        selects = iter([([], [], []), ([7], [], [])])
        packet = bytes.fromhex("06090144bb00000000")
        with mock.patch.object(m900_hid.os, "open") as open_path, \
             mock.patch.object(m900_hid.os, "close") as close, \
             mock.patch.object(m900_hid.os, "read", return_value=bytes.fromhex("033d500006")), \
             mock.patch.object(m900_hid.select, "select", side_effect=lambda *args: next(selects)), \
             mock.patch.object(m900_hid.fcntl, "ioctl") as ioctl:
            error = m900_hid.send_packets(7, [packet])

        self.assertIsNone(error)
        ioctl.assert_called_once_with(7, m900_hid.hidiocsfeature(9), bytearray(packet))
        open_path.assert_not_called()
        close.assert_not_called()

    def test_a_vanished_descriptor_returns_missing_before_writing_and_never_reopens(self):
        packet = bytes.fromhex("06090144bb00000000")
        with mock.patch.object(m900_hid.os, "open") as open_path, \
             mock.patch.object(m900_hid.os, "close") as close, \
             mock.patch.object(m900_hid.os, "read",
                               side_effect=OSError(errno.ENODEV, "device gone")), \
             mock.patch.object(m900_hid.select, "select", return_value=([7], [], [])), \
             mock.patch.object(m900_hid.fcntl, "ioctl") as ioctl:
            error = m900_hid.send_packets(7, [packet])

        self.assertEqual(error, "missing")
        ioctl.assert_not_called()
        open_path.assert_not_called()
        close.assert_not_called()


class ConfirmM900Test(unittest.TestCase):
    def test_an_m900_report_returns_the_open_descriptor_without_writing(self):
        opened = []

        def open_node(path, flags):
            opened.append((path, flags))
            return 7

        with mock.patch.object(m900_hid.os, "read", return_value=bytes.fromhex("033d40014d")), \
             mock.patch.object(m900_hid.os, "close") as close, \
             mock.patch.object(m900_hid.fcntl, "ioctl") as ioctl:
            result = m900_hid.confirm_m900(["/dev/hidraw2"], open_node=open_node,
                                           select_ready=lambda fds, _w, _x, _t: (fds, [], []),
                                           clock=lambda: 0.0)

        self.assertEqual(result, (7, None))
        self.assertEqual(opened, [("/dev/hidraw2", m900_hid.os.O_RDWR | m900_hid.os.O_NONBLOCK)])
        ioctl.assert_not_called()
        # The caller writes through this descriptor and owns closing it.
        close.assert_not_called()

    def test_the_only_candidate_with_another_model_stops_early_as_other_mouse(self):
        selects = []

        def select_ready(fds, _w, _x, timeout):
            selects.append(timeout)
            return fds, [], []

        with mock.patch.object(m900_hid.os, "open", return_value=7), \
             mock.patch.object(m900_hid.os, "read", return_value=bytes.fromhex("0310400107")), \
             mock.patch.object(m900_hid.os, "close"), \
             mock.patch.object(m900_hid.fcntl, "ioctl") as ioctl:
            result = m900_hid.confirm_m900(["/dev/hidraw2"], select_ready=select_ready, clock=lambda: 0.0)

        self.assertEqual(result, (None, "other-mouse"))
        self.assertEqual(len(selects), 1)
        ioctl.assert_not_called()

    def test_with_two_receivers_another_model_does_not_win_and_the_m900_is_chosen(self):
        fds_by_path = {"/dev/hidraw2": 7, "/dev/hidraw4": 8}
        reports = {7: bytes.fromhex("0310400107"), 8: bytes.fromhex("033d40014d")}
        opened = []
        selects = []

        def open_node(path, flags):
            opened.append(path)
            return fds_by_path[path]

        def select_ready(fds, _w, _x, _timeout):
            selects.append(list(fds))
            return ([7], [], []) if len(selects) == 1 else ([8], [], [])

        with mock.patch.object(m900_hid.os, "read", side_effect=lambda fd, _length: reports[fd]), \
             mock.patch.object(m900_hid.os, "close") as close:
            result = m900_hid.confirm_m900(["/dev/hidraw2", "/dev/hidraw4"], open_node=open_node,
                                           select_ready=select_ready, clock=lambda: 0.0)

        self.assertEqual(result, (8, None))
        self.assertEqual(opened, ["/dev/hidraw2", "/dev/hidraw4"])
        self.assertEqual(len(selects), 2)
        # Only the descriptor of the node that did not confirm is closed.
        close.assert_called_once_with(7)

    def test_several_candidates_with_only_other_models_wait_for_the_budget(self):
        times = iter([0.0, 0.0, 1.0, 2.0])
        selects = []

        def select_ready(fds, _w, _x, _timeout):
            selects.append(list(fds))
            return fds, [], []

        with mock.patch.object(m900_hid.os, "open", side_effect=[7, 8]), \
             mock.patch.object(m900_hid.os, "read", return_value=bytes.fromhex("0310400107")), \
             mock.patch.object(m900_hid.os, "close"):
            result = m900_hid.confirm_m900(["/dev/hidraw2", "/dev/hidraw4"], budget=2.0,
                                           select_ready=select_ready, clock=lambda: next(times))

        self.assertEqual(result, (None, "other-mouse"))
        self.assertEqual(len(selects), 2)

    def test_two_candidates_with_one_silent_end_as_timeout_without_writing(self):
        times = iter([0.0, 0.0, 1.0, 2.0])

        def select_ready(_fds, _w, _x, _timeout):
            return [8], [], []

        with mock.patch.object(m900_hid.os, "open", side_effect=[7, 8]), \
             mock.patch.object(m900_hid.os, "read", return_value=bytes.fromhex("0310400107")) as read, \
             mock.patch.object(m900_hid.os, "close"), \
             mock.patch.object(m900_hid.os, "write") as write, \
             mock.patch.object(m900_hid.fcntl, "ioctl") as ioctl:
            result = m900_hid.confirm_m900(["/dev/hidraw2", "/dev/hidraw4"], budget=2.0,
                                           select_ready=select_ready, clock=lambda: next(times))

        self.assertEqual(result, (None, "timeout"))
        self.assertEqual({call.args[0] for call in read.call_args_list}, {8})
        write.assert_not_called()
        ioctl.assert_not_called()

    def test_two_candidates_both_reporting_another_model_end_as_other_mouse(self):
        times = iter([0.0, 0.0, 2.0])
        reports = {7: bytes.fromhex("0310400107"), 8: bytes.fromhex("0322400150")}

        with mock.patch.object(m900_hid.os, "open", side_effect=[7, 8]), \
             mock.patch.object(m900_hid.os, "read", side_effect=lambda fd, _length: reports[fd]), \
             mock.patch.object(m900_hid.os, "close"), \
             mock.patch.object(m900_hid.fcntl, "ioctl") as ioctl:
            result = m900_hid.confirm_m900(["/dev/hidraw2", "/dev/hidraw4"], budget=2.0,
                                           select_ready=lambda fds, _w, _x, _t: (fds, [], []),
                                           clock=lambda: next(times))

        self.assertEqual(result, (None, "other-mouse"))
        ioctl.assert_not_called()

    def test_no_report_before_the_budget_is_a_timeout(self):
        times = iter([0.0, 2.9, 3.0])
        with mock.patch.object(m900_hid.os, "open", return_value=7), \
             mock.patch.object(m900_hid.os, "close") as close:
            result = m900_hid.confirm_m900(["/dev/hidraw2"], budget=3.0,
                                           select_ready=lambda _fds, _w, _x, _t: ([], [], []),
                                           clock=lambda: next(times))

        self.assertEqual(result, (None, "timeout"))
        close.assert_called_once_with(7)


class ApplyTest(unittest.TestCase):
    PACKET = "06090144bb00000000"

    def test_apply_writes_nothing_when_the_only_receiver_is_another_mouse(self):
        with mock.patch.object(m900_hid, "find_devices", return_value=["/dev/hidraw2"]), \
             mock.patch.object(m900_hid, "confirm_m900", return_value=(None, "other-mouse")), \
             mock.patch.object(m900_hid, "send_packets") as send, \
             mock.patch.object(m900_hid, "save_profile") as save:
            self.assertEqual(m900_hid.apply(['{"polling": 3}', self.PACKET]), {"ok": False, "error": "other-mouse"})
        send.assert_not_called()
        save.assert_not_called()

    def test_apply_writes_through_the_confirmed_descriptor_and_never_reopens_the_path(self):
        events = []

        def confirm_first(candidates):
            events.append("confirm")
            return 7, None

        def send_second(fd, packets):
            events.append("send")
            self.assertEqual(fd, 7)
            return None

        with mock.patch.object(m900_hid, "find_devices", return_value=["/dev/hidraw2", "/dev/hidraw4"]), \
             mock.patch.object(m900_hid, "confirm_m900", side_effect=confirm_first) as confirm, \
             mock.patch.object(m900_hid, "send_packets", side_effect=send_second) as send, \
             mock.patch.object(m900_hid, "save_profile"), \
             mock.patch.object(m900_hid.os, "open") as open_path, \
             mock.patch.object(m900_hid.os, "close") as close:
            self.assertEqual(m900_hid.apply(['{"polling": 3}', self.PACKET]), {"ok": True})
        confirm.assert_called_once_with(["/dev/hidraw2", "/dev/hidraw4"])
        send.assert_called_once_with(7, [bytes.fromhex(self.PACKET)])
        self.assertEqual(events, ["confirm", "send"])
        open_path.assert_not_called()
        close.assert_called_once_with(7)

    def test_apply_returns_missing_and_does_not_reopen_when_the_confirmed_descriptor_fails(self):
        packet = bytes.fromhex(self.PACKET)
        with mock.patch.object(m900_hid, "find_devices", return_value=["/dev/hidraw2"]), \
             mock.patch.object(m900_hid, "confirm_m900", return_value=(7, None)), \
             mock.patch.object(m900_hid, "send_packets",
                               side_effect=OSError(errno.ENODEV, "device gone")) as send, \
             mock.patch.object(m900_hid, "save_profile") as save, \
             mock.patch.object(m900_hid.os, "open") as open_path, \
             mock.patch.object(m900_hid.os, "close") as close:
            self.assertEqual(m900_hid.apply(['{"polling": 3}', self.PACKET]),
                             {"ok": False, "error": "missing"})
        send.assert_called_once_with(7, [packet])
        open_path.assert_not_called()
        close.assert_called_once_with(7)
        save.assert_not_called()

    def test_apply_uses_only_the_confirmed_descriptor_until_the_device_vanishes(self):
        report = "033d400125"
        ack = "033d500006"
        selected = [([7], [], []), ([], [], []), ([7], [], []),
                    ([7], [], []), ([], [], []), ([7], [], [])]
        with mock.patch.object(m900_hid, "find_devices", return_value=["/dev/hidraw2"]), \
             mock.patch.object(m900_hid.os, "open", side_effect=[7, 8]) as open_path, \
             mock.patch.object(m900_hid.os, "read",
                               side_effect=[bytes.fromhex(report)] + [bytes.fromhex(ack)] * 3) as read, \
             mock.patch.object(m900_hid.select, "select", side_effect=selected), \
             mock.patch.object(m900_hid.fcntl, "ioctl",
                               side_effect=[None, OSError(errno.ENODEV, "device gone")]) as ioctl, \
             mock.patch.object(m900_hid.os, "close") as close, \
             mock.patch.object(m900_hid, "save_profile") as save:
            self.assertEqual(m900_hid.apply(['{"polling": 3}', self.PACKET, self.PACKET]),
                             {"ok": False, "error": "missing"})

        open_path.assert_called_once_with("/dev/hidraw2",
                                          m900_hid.os.O_RDWR | m900_hid.os.O_NONBLOCK)
        self.assertEqual([call.args[0] for call in ioctl.call_args_list], [7, 7])
        self.assertEqual({call.args[0] for call in read.call_args_list}, {7})
        close.assert_called_once_with(7)
        save.assert_not_called()

    def test_apply_writes_nothing_when_no_m900_report_arrives(self):
        with mock.patch.object(m900_hid, "find_devices", return_value=["/dev/hidraw2"]), \
             mock.patch.object(m900_hid, "confirm_m900", return_value=(None, "timeout")), \
             mock.patch.object(m900_hid, "send_packets") as send, \
             mock.patch.object(m900_hid, "save_profile") as save, \
             mock.patch.object(m900_hid.os, "close") as close:
            self.assertEqual(m900_hid.apply(['{"polling": 3}', self.PACKET]), {"ok": False, "error": "timeout"})
        send.assert_not_called()
        save.assert_not_called()
        close.assert_not_called()


class WatchTest(unittest.TestCase):
    def test_watch_reads_m900_reports_from_the_candidate_that_carries_them(self):
        fds = {7: "/dev/hidraw2", 8: "/dev/hidraw4"}
        selects = []

        def select_then_stop(fds_ready, _w, _x, _timeout):
            selects.append(list(fds_ready))
            if len(selects) == 1:
                return [8], [], []
            raise KeyboardInterrupt

        with mock.patch.object(m900_hid, "find_devices", return_value=["/dev/hidraw2", "/dev/hidraw4"]), \
             mock.patch.object(m900_hid, "_open_inputs", return_value=fds), \
             mock.patch.object(m900_hid, "emit") as emit, \
             mock.patch.object(m900_hid.select, "select", side_effect=select_then_stop), \
             mock.patch.object(m900_hid.os, "read", return_value=bytes.fromhex("033d400125")), \
             mock.patch.object(m900_hid.os, "close"):
            with self.assertRaises(KeyboardInterrupt):
                m900_hid.watch()

        messages = [call.args[0] for call in emit.call_args_list]
        self.assertIn({"ok": True, "device": "/dev/hidraw4", "event": "power",
                       "state": "discharging", "level": 37}, messages)

    def watch_report_then_silence(self, report):
        fds = {7: "/dev/hidraw2", 8: "/dev/hidraw4"}
        times = iter([0.0, 0.0, 1.0, 6.5])
        selects = []

        def select_then_stop(fds_ready, _w, _x, _timeout):
            selects.append(list(fds_ready))
            if len(selects) == 1:
                return [8], [], []
            if len(selects) == 2:
                return [], [], []
            raise KeyboardInterrupt

        with mock.patch.object(m900_hid, "find_devices", return_value=["/dev/hidraw2", "/dev/hidraw4"]), \
             mock.patch.object(m900_hid, "_open_inputs", return_value=fds), \
             mock.patch.object(m900_hid, "emit") as emit, \
             mock.patch.object(m900_hid.select, "select", side_effect=select_then_stop), \
             mock.patch.object(m900_hid.os, "read", return_value=bytes.fromhex(report)), \
             mock.patch.object(m900_hid.os, "close"), \
             mock.patch.object(m900_hid.time, "monotonic", side_effect=lambda: next(times)):
            with self.assertRaises(KeyboardInterrupt):
                m900_hid.watch()
        return [call.args[0] for call in emit.call_args_list]

    def test_watch_ignores_another_model_when_timing_the_m900_silence(self):
        messages = self.watch_report_then_silence("0310400107")
        self.assertIn({"ok": False, "error": "asleep"}, messages)
        self.assertNotIn({"ok": True, "device": "/dev/hidraw4", "event": "power",
                          "state": "discharging", "level": 70}, messages)

    def test_watch_m900_reports_refresh_the_silence_timer(self):
        messages = self.watch_report_then_silence("033d400146")
        self.assertNotIn({"ok": False, "error": "asleep"}, messages)

    def test_watch_keeps_the_descriptor_bound_to_a_path_when_a_new_candidate_appears(self):
        fds_by_path = {"/dev/hidraw2": 7, "/dev/hidraw4": 8}
        opened = []
        selects = []

        def open_inputs(devices, open_node=None):
            opened.append(list(devices))
            return {fds_by_path[path]: path for path in devices}

        def select_then_stop(fds_ready, _w, _x, _timeout):
            selects.append(list(fds_ready))
            if len(selects) == 1:
                return [7], [], []
            raise KeyboardInterrupt

        with mock.patch.object(m900_hid, "find_devices",
                               side_effect=[["/dev/hidraw2"], ["/dev/hidraw2", "/dev/hidraw4"]]), \
             mock.patch.object(m900_hid, "_open_inputs", side_effect=open_inputs), \
             mock.patch.object(m900_hid, "emit"), \
             mock.patch.object(m900_hid.select, "select", side_effect=select_then_stop), \
             mock.patch.object(m900_hid.os, "read", return_value=bytes.fromhex("033d400125")), \
             mock.patch.object(m900_hid.os, "close") as close:
            with self.assertRaises(KeyboardInterrupt):
                m900_hid.watch()

        # hidraw2 was already open on descriptor 7, so only the new path is opened.
        self.assertEqual(opened, [["/dev/hidraw2"], ["/dev/hidraw4"]])
        closed = [call.args[0] for call in close.call_args_list]
        self.assertEqual(sorted(closed), [7, 8])

    def test_watch_drops_a_vanished_descriptor_without_reopening_the_others(self):
        fds_by_path = {"/dev/hidraw2": 7, "/dev/hidraw4": 8}
        opened = []
        selects = []

        def open_inputs(devices, open_node=None):
            opened.append(list(devices))
            return {fds_by_path[path]: path for path in devices}

        def select_then_stop(fds_ready, _w, _x, _timeout):
            selects.append(list(fds_ready))
            if len(selects) == 1:
                return [8], [], []
            raise KeyboardInterrupt

        with mock.patch.object(m900_hid, "find_devices",
                               side_effect=[["/dev/hidraw2", "/dev/hidraw4"], ["/dev/hidraw2"]]), \
             mock.patch.object(m900_hid, "_open_inputs", side_effect=open_inputs), \
             mock.patch.object(m900_hid, "emit"), \
             mock.patch.object(m900_hid.select, "select", side_effect=select_then_stop), \
             mock.patch.object(m900_hid.os, "read", return_value=b""), \
             mock.patch.object(m900_hid.os, "close") as close:
            with self.assertRaises(KeyboardInterrupt):
                m900_hid.watch()

        # Descriptor 8 failed; descriptor 7 stayed bound and was not reopened.
        self.assertEqual(opened, [["/dev/hidraw2", "/dev/hidraw4"]])
        closed = [call.args[0] for call in close.call_args_list]
        self.assertEqual(sorted(closed), [7, 8])


if __name__ == "__main__":
    unittest.main()
