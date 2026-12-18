"""Voice events drive the actual Tk button with a simulated balance. No microphone."""
import tkinter as tk
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import voice
from unittest import TestCase
from unittest.mock import patch, Mock

from density_app import App



class TestSpeech(TestCase):
    def setUp(self):
        shell = patch("voice.launch",side_effect=AssertionError("Real speech input forbidden in UI tests"))
        self.launch = shell.start()
        self.addCleanup(shell.stop)
        self.addCleanup(self.launch.assert_not_called)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = self.root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.samples = iter([3, 2.9, 2.999, 2.998])
        self.app = App(root, Path(folder.name), lambda:(next(self.samples),"fake"))
        self.app.port = "COM8"
        self.app.name.set("Lab test")
        self.events = Queue()
        self.stopped = False
        self.voice = self.app.voice
        self.voice.factory = lambda:self
        self.voice.word_path = Path(folder.name) / "measurement-word.txt"
        self.voice.word = "Ready"
        self.voice.ack_path = Path(folder.name) / "ack.txt"
        confirm = patch("voice.messagebox.askyesno",return_value=True)
        self.confirm = confirm.start()
        self.addCleanup(confirm.stop)
        self.addCleanup(self.voice.stop)
        self.focus = patch.object(root,"focus_get",return_value=self.app.name_entry)
        self.focus.start()
        self.addCleanup(self.focus.stop)

    def stop(self):
        self.stopped = True

    def emit(self, *messages, age=0):
        for msg in messages:
            self.events.put((voice.monotonic()-age,msg))
        if self.voice.timer:
            self.root.after_cancel(self.voice.timer)
        self.voice.poll()

    def enable(self):
        self.assertFalse(self.app.voice_enabled.get())
        self.app.voice_check.invoke()
        self.emit("LISTENING")
        self.voice.accept_after = monotonic()-2

    def test_three_steps_and_new_trial(self):
        self.enable()
        for i in range(1,5):
            self.voice.accept_after = monotonic()-2
            self.emit("READY 500","READY 500")
            self.assertTrue(self.app.busy)
            self.emit("READY 500")
            end = monotonic()+3
            while self.app.busy and monotonic()<end:
                self.root.update()
                sleep(.01)
            self.assertFalse(self.app.busy)
            self.assertEqual(len(self.app.run.active),i)
            self.emit("READY 500")
            self.assertFalse(self.app.busy)
        self.assertEqual(self.app.run.active[-1]["trial"],2)
        self.assertEqual(self.app.run.active[-1]["g"],2.998)
        self.app.voice_check.invoke()
        self.assertTrue(self.stopped)
        self.emit("READY 500")
        self.assertFalse(self.app.busy)

    def test_okay_and_next_between_trials(self):
        self.samples = iter([3,2.9,2.99,2.98,2.87,2.97,2.96])
        self.app.choose_word("Okay")
        self.enable()
        for i in range(7):
            # A command starts 50 ms after saving, followed by 550 ms of
            # speech and 250 ms end silence. Do not force the guard to pass.
            with patch("voice.monotonic", return_value=monotonic()+0.85):
                if i in (3,6):
                    self.assertIn("“Okay” or “Next”",self.app.note["text"])
                else:
                    self.emit("NEXT 550")
                    self.assertFalse(self.app.busy)
                self.emit("NEXT 550" if i==3 else "OKAY 550")
                self.assertTrue(self.app.busy)
                self.emit("NEXT 550","OKAY 550")
            end=monotonic()+3
            while self.app.busy and monotonic()<end:
                self.root.update()
                sleep(.01)
            self.assertFalse(self.app.busy)
            self.assertEqual(len(self.app.run.active),i+1)
            self.emit("NEXT 550","OKAY 550")
            self.assertFalse(self.app.busy)
        self.assertEqual([r[1:4] for r in self.app.run.rows()],
                         [[3,2.9,2.99],[2.98,2.87,2.97],[2.96,None,None]])
        self.assertEqual(next(self.app.run.stats())[0],2)
        self.assertEqual(len(list(self.app.folder.glob("*/session.json"))),1)

    def test_no_other_action(self):
        self.enable()
        self.emit("TARE","ZERO","NEW","NOT READY","READY abc")
        self.emit("READY 500",age=3)
        self.assertFalse(self.app.busy)
        self.app.settings = Mock()
        self.emit("READY 500")
        self.assertFalse(self.app.busy)
        self.app.settings = None
        self.voice.accept_after = monotonic()-2
        with patch.object(self.root,"focus_get",return_value=None):
            self.emit("READY 500")
        self.assertFalse(self.app.busy)
        self.app.port = ""
        with patch.object(self.app,"open_scale") as settings:
            self.emit("READY 500")
            settings.assert_not_called()
        self.assertIsNone(self.app.run)

    def test_settings_and_commands(self):
        from voice import load_word
        self.enable()
        with patch("scale.ports",return_value={}), patch("scale.connect",side_effect=AssertionError):
            self.app.scale_button.invoke()
            dialog = self.app.settings
            self.assertEqual(dialog.window.title(),"Settings")
            self.assertEqual([dialog.tabs.tab(i,"text").strip() for i in (0,1)],["Scale","App"])
            dialog.tabs.select(1)
            self.root.update()
            self.assertEqual(set(dialog.options),{"Ready","Okay","Go"})
            dialog.mic_toggle.invoke()
            self.emit("LEVEL 99")
            self.assertIn("Near maximum",dialog.level_text["text"])
            dialog.mic_toggle.invoke()
            self.assertFalse(self.stopped)
            for word in ("Go","Ready","Okay"):
                dialog.options[word].invoke()
                self.assertEqual(load_word(self.voice.word_path),word)
                self.assertIn(word,self.app.voice_check["text"])
                self.emit(word.upper()+" 450")
                self.assertIn("Heard",dialog.preview["text"])
                self.assertEqual(dialog.preview["text"],f"Heard “{word}”   •   Test 1")
                self.emit(word.upper()+" 450")
                self.assertEqual(dialog.preview["text"],f"Heard “{word}”   •   Test 2")
                self.assertFalse(self.app.busy)
            self.emit("NEXT 550")
            self.assertIn("Heard “Next”",dialog.preview["text"])
            self.assertIsNone(self.app.run)
            dialog.done.invoke()
        self.assertIsNone(self.app.settings)
        with patch("voice.PROFILE",self.voice.word_path.parent),patch("scale.ports",return_value={}):
            restart = tk.Toplevel(self.root)
            restart.withdraw()
            try:
                reopened = App(restart,self.app.folder)
                self.assertIn("Okay",reopened.voice_check["text"])
                self.assertFalse(reopened.voice_enabled.get())
            finally:
                restart.destroy()
        self.assertTrue(self.app.voice_enabled.get())
        self.voice.accept_after = monotonic()-2
        self.emit("READY 500","GO 450")
        self.assertFalse(self.app.busy)
        self.emit("OKAY 570")
        self.assertTrue(self.app.busy)
        end = monotonic()+3
        while self.app.busy and monotonic()<end:
            self.root.update()
            sleep(.01)
        self.assertEqual(len(self.app.run.active),1)
        self.app.choose_word("Go")
        self.voice.accept_after = monotonic()-2
        self.emit("OKAY 570","READY 500")
        self.assertFalse(self.app.busy)
        self.emit("GO 460")
        end = monotonic()+3
        while self.app.busy and monotonic()<end:
            self.root.update()
            sleep(.01)
        self.assertEqual(len(self.app.run.active),2)

    def test_microphone_meter(self):
        with patch("scale.ports",return_value={}),patch("scale.connect",side_effect=AssertionError):
            self.app.open_scale()
            dialog = self.app.settings
            dialog.tabs.select(1)
            self.root.update()
            dialog.mic_toggle.invoke()
            self.assertTrue(dialog.testing.get())
            self.assertFalse(self.app.voice_enabled.get())
            self.emit("LISTENING","LEVEL 64","READY 500")
            self.assertIn("64 / 100",dialog.level_text["text"])
            self.assertIn("Heard",dialog.preview["text"])
            self.assertEqual(dialog.meter.itemcget(dialog.bars[15],"fill"),"#00806d")
            self.assertEqual(dialog.meter.itemcget(dialog.bars[16],"fill"),"#c9d9df")
            self.emit("LEVEL 0")
            self.assertIn("Quiet",dialog.level_text["text"])
            self.assertIsNone(self.app.run)
            dialog.tabs.select(0)
            self.root.update()
            self.assertTrue(self.stopped)
            self.assertIsNone(self.voice.listener)
            dialog.tabs.select(1)
            self.root.update()
            dialog.mic_toggle.invoke()
            self.emit("ERROR Check Windows input")
            self.assertFalse(dialog.testing.get())
            self.assertIn("Check Windows input",dialog.level_text["text"])
            dialog.mic_toggle.invoke()
            dialog.done.invoke()
            self.assertIsNone(self.voice.listener)
            self.assertFalse(self.app.voice_enabled.get())

    def test_confirm_once(self):
        self.confirm.return_value = False
        self.app.voice_check.invoke()
        self.assertFalse(self.app.voice_enabled.get())
        self.assertIsNone(self.voice.listener)
        self.assertFalse(self.voice.ack_path.exists())
        self.confirm.return_value = True
        self.enable()
        self.app.voice_check.invoke()
        self.voice.acknowledged = False
        self.enable()
        self.assertEqual(self.confirm.call_count,2)

    def test_missing_recognizer(self):
        self.enable()
        self.emit("ERROR English speech recognition missing")
        self.assertFalse(self.app.voice_enabled.get())
        self.assertTrue(self.stopped)
        self.assertIn("English speech",self.app.status["text"])
        self.assertEqual(self.app.ready["state"],"normal")
