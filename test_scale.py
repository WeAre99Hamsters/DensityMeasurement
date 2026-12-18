"""Offline tests for scale setup. No serial device is opened."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import tkinter as tk
from types import SimpleNamespace
import unittest
from itertools import count as ticks
from unittest.mock import patch
from io import BytesIO
import scale
from density_app import App
from report import tables


class FakeLink:
    def __init__(self):
        self.writes = []
        self.closed = False
        self.replies = {b"SI\r\n": b"S D   2.30000 g\r\n",
                        b"S\r\n": b"S S   2.30000 g\r\n",
                        b"Z\r\n": b"Z A\r\n", b"T\r\n": b"T S   2.30000 g\r\n"}

    def write(self, data):
        self.writes.append(data)
        self.stream = BytesIO(self.replies[data])
        return len(data)

    def read(self, n):
        return self.stream.read(n)

    def reset_input_buffer(self):
        self.stream = BytesIO()

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.close()


def info(serial_number="abc", manufacturer="Generic"):
    return SimpleNamespace(vid=1,pid=2,serial_number=serial_number,
                           description="USB serial adapter",manufacturer=manufacturer)


class ScaleTests(unittest.TestCase):
    def test_protocol(self):
        link = FakeLink()
        self.assertFalse(scale.weight(link,live=True).stable)
        self.assertTrue(scale.weight(link).stable)
        self.assertIn("confirmed",scale.adjust(link,"Z"))
        self.assertIn("2.30000",scale.adjust(link,"T"))
        for cmd,reply in [("Z",b"Z I\r\n"),("T",b"T +\r\n"),("Z",b"S S 1 g\r\n"),("T",b"")]:
            count = len(link.writes)
            link.replies[cmd.encode()+b"\r\n"] = reply
            with patch("balance_test.monotonic",side_effect=ticks()), self.assertRaises(ValueError):
                scale.adjust(link,cmd)
            self.assertEqual(len(link.writes),count+1)
        self.assertEqual(scale.port_name(" com15 "),"COM15")
        self.assertEqual(scale.port_name("8"),"COM8")
        for invalid in ("COM0","x","COM8/1",""):
            self.assertRaises(ValueError,scale.port_name,invalid)

    def test_find_adapter(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"settings.json"
            self.assertEqual(scale.preferred(path,{"COM4":info("4","METTLER TOLEDO")}),"COM4")
            path.write_text(json.dumps({"port":"COM8","adapter":scale.adapter(info())}))
            self.assertEqual(scale.preferred(path,{"COM8":info("other"),"COM11":info()}),"COM11")
            self.assertEqual(scale.preferred(path,{"COM8":info("other")}),"")

    def wait(self, predicate):
        end = monotonic()+4
        while not predicate() and monotonic()<end:
            self.root.update()
            sleep(.01)
        self.root.update()
        self.assertTrue(predicate())

    def test_read_deadline(self):
        link = FakeLink()
        parts = iter([b"",b"S",b"",b" ",b"S",b" ",b"1",b" ",b"g",b"\r",b"\n"])
        link.read = lambda n: next(parts)
        self.assertEqual(scale.weight(link,live=True).grams,1)
        self.assertFalse(hasattr(link,"timeout"))

    def test_recovery(self):
        self.root = tk.Tk()
        self.root.attributes("-alpha",0)
        self.addCleanup(self.root.destroy)
        first,second = FakeLink(),FakeLink()
        with TemporaryDirectory() as tmp, patch("scale.ports",return_value={"COM8":info()}), \
                patch("scale.serial.Serial",side_effect=[first,second]) as serial:
            app = App(self.root,Path(tmp))
            self.root.update()
            app.open_scale()
            d = app.settings
            d.window.attributes("-alpha",0)
            self.wait(lambda:d.verified)
            first.replies[b"SI\r\n"] = b""
            with patch("balance_test.monotonic",side_effect=ticks()):
                self.wait(lambda:d.failures==1)
            self.assertEqual(d.display["text"],"—")
            self.assertEqual(d.zero["state"],"disabled")
            first.replies[b"SI\r\n"] = b"S I\r\n"
            self.wait(lambda:"responding" in d.state["text"])
            self.assertFalse(first.closed)
            first.replies[b"SI\r\n"] = b"S S 3.21 g\r\n"
            self.wait(lambda:d.display["text"]=="3.21000 g")
            self.assertEqual(serial.call_count,1)
            first.replies[b"SI\r\n"] = b"ES\r\n"
            self.wait(lambda:d.link is second and d.verified)
            self.assertTrue(first.closed)
            self.assertEqual(serial.call_count,2)
            self.assertEqual(set(first.writes+second.writes),{b"SI\r\n"})
            d.close()
            self.wait(lambda:app.settings is None)
            self.assertTrue(second.closed)

    def test_dialog(self):
        self.root = tk.Tk()
        self.root.attributes("-alpha",0)
        self.addCleanup(self.root.destroy)
        live, manual, measurement, locked = [FakeLink() for _ in range(4)]
        with TemporaryDirectory() as tmp, patch("scale.ports",return_value={"COM8":info(),"COM12":info("xyz")}), \
                patch("scale.serial.Serial",side_effect=[live,manual,measurement,locked]) as serial:
            app = App(self.root,Path(tmp))
            self.root.update()
            app.scale_button.invoke()
            d = app.settings
            d.window.attributes("-alpha",0)
            self.wait(lambda:d.verified)
            self.assertIn("Unstable",d.state["text"])
            self.assertEqual(d.display["text"],"2.30000 g")
            self.assertEqual(live.writes,[b"SI\r\n"])
            self.assertIsNone(app.run)
            def tab_bounds():
                return [(tab.winfo_x(),tab.winfo_y(),tab.winfo_width(),tab.winfo_height())
                        for tab in d.tab_buttons]
            original = tab_bounds()
            self.assertEqual(original[0][1:],original[1][1:])
            self.assertGreater(original[0][2],100)
            for index in (1,0):
                d.tab_buttons[index].invoke()
                self.root.update()
                self.assertEqual(d.tabs.index("current"),index)
                self.assertEqual(tab_bounds(),original)
                self.assertEqual(d.tab_buttons[index]["bg"],"#006c61")
            d.connect_button.invoke()
            self.assertTrue(live.closed)
            d.choice.set("12")
            d.connect_button.invoke()
            self.wait(lambda:d.verified)
            self.assertEqual(app.port,"COM12")
            self.assertEqual(scale.preferred(app.preference,scale.ports()),"COM12")
            manual.replies[b"SI\r\n"] = b"S S 0.00000 g\r\n"
            d.zero.invoke()
            self.wait(lambda:"Zero confirmed" in d.message["text"] and d.job is None)
            self.assertIn("Stable",d.state["text"])
            self.assertEqual(d.display["text"],"0.00000 g")
            d.tare.invoke()
            self.wait(lambda:"Tare confirmed" in d.message["text"] and d.job is None)
            self.assertEqual(manual.writes.count(b"T\r\n"),1)
            self.assertEqual(manual.writes.count(b"Z\r\n"),1)
            d.done.invoke()
            self.wait(lambda:app.settings is None)
            self.assertTrue(manual.closed)
            app.name.set("Test reagent")
            app.ready.invoke()
            self.wait(lambda:not app.busy)
            self.assertEqual(serial.call_args.args[0],"COM12")
            self.assertEqual(measurement.writes,[b"S\r\n"])
            self.assertEqual(app.run.active[-1]["port"],"COM12")
            self.assertEqual(list(tables(app.run))[-1][2][0][-1],"COM12")
            app.open_scale()
            d = app.settings
            d.window.attributes("-alpha",0)
            self.wait(lambda:d.verified)
            self.assertTrue(d.locked)
            self.assertEqual(str(d.choice["state"]),"disabled")
            d.zero.invoke()
            d.tare.invoke()
            self.assertEqual(locked.writes,[b"SI\r\n"])
            d.close()
            self.wait(lambda:app.settings is None)
            self.assertTrue(locked.closed)


if __name__=="__main__":
    unittest.main()
