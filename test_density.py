"""Offline tests. No connection to a physical balance is made."""
import unittest
from itertools import count
from unittest.mock import patch
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from zipfile import ZipFile
import tkinter as tk
from xml.etree import ElementTree as ET
from density import Run, weigh
from density_app import App
from report import write_report


class Tests(unittest.TestCase):
    def test_balance(self):
        for data in (b"S S    33.51818 g\r\n", b"S I\r\n", b"S D 10 g\r\n", b"ES\r\n",
                     b"S S 10 mg\r\n", b"S S 10 g", b"", b"S S nan g\r\n"):
            with patch("scale.serial.Serial") as serial, patch("balance_test.monotonic",side_effect=count()):
                port=serial.return_value.__enter__.return_value
                port.write.return_value=3
                port.read.side_effect=BytesIO(data).read
                if data.startswith(b"S S    33"):
                    self.assertEqual(weigh(),(33.51818,data.decode()))
                else:
                    self.assertRaises(ValueError,weigh)
                port.write.assert_called_once_with(b"S\r\n")
                serial.return_value.__exit__.assert_called_once()

    def test_calculation(self):
        for volume in (0, -1, float("nan"), float("inf")):
            self.assertRaises(ValueError,Run,"Sample",volume)
        self.assertRaises(ValueError,Run,"  ",100)
        run = Run("A/B & sample",100)
        run.record(3)
        self.assertRaises(ValueError,run.record,3)
        run.record(2.9)
        self.assertRaises(ValueError,run.record,2.85)
        self.assertEqual(next(run.stats())[0],0)
        self.assertEqual(list(run.rows())[0][7],1)
        run.record(3.001)
        self.assertEqual(next(run.rows())[-1],"Mass gain")
        run.undo()
        run.record(2.999)
        for g in (2.999,2.889,2.997):
            run.record(g)
        out,back,combined = run.stats()
        self.assertAlmostEqual(out[1],1.05)
        self.assertAlmostEqual(back[1],1.035)
        self.assertAlmostEqual(combined[1],1.0425)
        self.assertAlmostEqual(combined[2],.095/2**.5)
        self.assertAlmostEqual(combined[3],combined[2]/1.0425)
        self.assertEqual(combined[0],2)
        self.assertEqual(out[0],2)
        self.assertAlmostEqual(out[2],.1/2**.5)
        self.assertEqual(next(run.rows())[6],1)
        data = BytesIO()
        write_report(run,data)
        with ZipFile(data) as z:
            self.assertIsNone(z.testzip())
            for path in z.namelist():
                ET.fromstring(z.read(path))
            results = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            self.assertAlmostEqual(float(results.find(".//*[@r='E2']/{*}v").text),1.05)
            self.assertEqual(results.find(".//*[@r='A2']/{*}is/{*}t").text,run.name)
            self.assertEqual(results.find(".//*[@r='C4']/{*}is/{*}t").text,"Combined")
            self.assertAlmostEqual(float(results.find(".//*[@r='E4']/{*}v").text),1.0425)
            trials = ET.fromstring(z.read("xl/worksheets/sheet2.xml"))
            self.assertEqual(trials.find(".//*[@r='J1']/{*}is/{*}t").text,"Loss %")
            styles = ET.fromstring(z.read("xl/styles.xml"))
            for ref,expected in (("J2",1/100),("J3",2/110)):
                cell = trials.find(f".//*[@r='{ref}']")
                self.assertAlmostEqual(float(cell.findtext("{*}v")),expected)
                fmt_id = styles.find("{*}cellXfs")[int(cell.get("s"))].get("numFmtId")
                self.assertIn("%", styles.find(f"./{{*}}numFmts/{{*}}numFmt[@numFmtId='{fmt_id}']").get("formatCode"))

    def test_loss_and_partial_trials(self):
        run = Run("Reference",100)
        for g in (2.93088,2.83113,2.93086):
            run.record(g)
        self.assertAlmostEqual(next(run.rows())[9],0.02/99.75)
        self.assertAlmostEqual(list(run.stats())[2][1],.9974)
        run.record(3)
        run.record(2.9)
        self.assertIsNone(list(run.rows())[1][9])
        self.assertEqual(list(run.stats())[2][0],1)
        run.record(3.001)
        self.assertAlmostEqual(list(run.rows())[1][9],-.01)
        run.undo()
        self.assertIsNone(list(run.rows())[1][9])
        self.assertAlmostEqual(list(run.stats())[2][1],.9974)
        run.record(3)
        self.assertEqual(list(run.rows())[1][9],0)


    def test_room_conditions(self):
        for rh in (-1,101,float("nan"),float("inf")):
            self.assertRaises(ValueError,Run,"Sample",100,humidity_rh=rh)
        self.assertRaises(ValueError,Run,"Sample",100,temperature_c=float("nan"))
        with TemporaryDirectory() as folder:
            p = Path(folder)
            (p/"session.json").write_text('{"name":"Legacy","volume":100,"events":[]}')
            legacy = Run.load(p)
            self.assertIsNone(legacy.temperature_c)
            self.assertIsNone(legacy.humidity_rh)
            for temp,rh in [(22.7,46.5),(0,0),(-2,100),(None,None)]:
                run = Run("Test",100,temperature_c=temp,humidity_rh=rh)
                for x in [3,2.9,2.99]:
                    run.record(x)
                run.save(p)
                self.assertEqual(Run.load(p),run)
                self.assertAlmostEqual(list(run.stats())[2][1],.95)
                buf = BytesIO()
                write_report(run,buf)
                with ZipFile(buf) as book:
                    for sheet,refs in [(1,("H4","I4")),(3,("B5","B6"))]:
                        root = ET.fromstring(book.read(f"xl/worksheets/sheet{sheet}.xml"))
                        for ref,value in zip(refs,(temp,rh)):
                            cell = root.find(f".//*[@r='{ref}']")
                            if value is None:
                                self.assertIsNone(cell)
                            else:
                                self.assertEqual(float(cell.findtext("{*}v")),value)

    def test_interface(self):
        sequence=iter([ValueError("busy"),3,2.9,3,2.8,2.69,2.8,3,2.95,3])
        def read():
            v=next(sequence)
            if isinstance(v,Exception):
                raise v
            return v,"test"
        root=tk.Tk()
        root.attributes("-alpha",0)
        self.addCleanup(root.destroy)
        with TemporaryDirectory() as folder:
            app=App(root,Path(folder),read)
            def click():
                app.ready.invoke()
                app.request()
                timeout=monotonic()+3
                while app.busy and monotonic()<timeout:
                    root.update()
                    sleep(.01)
                self.assertFalse(app.busy)
                root.update()
            root.update()
            app.ready.invoke()
            self.assertFalse(app.busy)
            app.name.set("My custom liquid / α")
            app.temperature.set("22,5")
            app.humidity.set("101")
            app.ready.invoke()
            self.assertFalse(app.busy)
            self.assertIn("humidity",app.status["text"])
            app.humidity.set("48.2")
            for i in range(7):
                click()
                if not i:
                    self.assertIsNone(app.run)
                    self.assertFalse(list(Path(folder).iterdir()))
                    continue
                self.assertEqual(len(app.run.active),i)
                self.assertEqual(Run.load(app.directory),app.run)
                self.assertTrue((app.directory/"Density.xlsx").is_file())
                if i==3:
                    self.assertEqual(app.ready["text"],"Start next trial")
                    self.assertIn("TRIAL 2",app.step["text"])
                if i==4:
                    first, second = list(app.run.rows())
                    self.assertEqual(first[1:4], [3,2.9,3])
                    self.assertEqual(second[1:4], [2.8,None,None])
                    self.assertEqual(app.run.phase,1)
                    self.assertEqual(app.cards[0][2]["text"],"2.80000 g")
                    self.assertEqual(app.ready["text"],"Ready")
                if i==2:
                    app.new()
                    app.resume(next(Path(folder).glob("*/session.json")))
                    self.assertEqual(app.run.phase,2)
                    self.assertEqual(app.temperature.get(),"22.5")
                    self.assertEqual(app.humidity.get(),"48.2")
                    self.assertEqual(str(app.humidity_entry["state"]),"readonly")
                    self.assertEqual(app.name.get(),"My custom liquid / α")
            self.assertEqual(app.ready["text"],"Start next trial")
            self.assertEqual(list(app.run.rows())[1][1:4], [2.8,2.69,2.8])
            self.assertEqual(len(app.run.active),6)
            self.assertAlmostEqual(next(app.run.stats())[1],1.05)
            self.assertIn("1.05000 g/mL",app.summary["text"])
            self.assertEqual(app.trials.set(app.trials.get_children()[0],"Loss %"),"0.000%")
            with patch("density_app.messagebox.askyesno",return_value=True):
                app.undo()
            self.assertEqual(len(app.run.active),5)
            self.assertEqual(len(app.run.events),6)
            original=app.directory
            app.new_button.invoke()
            self.assertEqual(app.temperature.get(),"")
            self.assertEqual(app.humidity.get(),"")
            app.name.set("Second liquid")
            app.volume.set("50")
            for i in range(3):
                click()
            self.assertNotEqual(original,app.directory)
            self.assertEqual(len(Run.load(original).active),5)
            self.assertEqual(app.metrics[0]["text"],"1.00000 g/mL")
            self.assertEqual(app.metrics[1]["text"],"1.00000 g/mL")
            self.assertGreater(app.trials.winfo_height(),70)
            print("UI size",root.winfo_reqwidth(),root.winfo_reqheight(),"History",app.trials.winfo_height())


if __name__=="__main__":
    unittest.main()
