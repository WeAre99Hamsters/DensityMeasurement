"""Opt-in, local Windows speech input. Only status, level and candidate keywords reach the app."""
import os
from pathlib import Path
import tkinter as tk
from tkinter import messagebox
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
from time import monotonic


WORDS = ("Ready", "Okay", "Go")
COMMANDS = {word.upper() for word in WORDS} | {"NEXT"}
PROFILE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "DensityMeasurement"


def load_word(path):
    try:
        word = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return WORDS[0]
    return word if word in WORDS else WORDS[0]


# Windows PowerShell includes .NET Framework System.Speech. No microphone
# is opened when importing this module or constructing the controller.
GRAMMAR = r"""
$ErrorActionPreference = 'Stop'
$engine = $null
try {
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    Add-Type -AssemblyName System.Speech
    $en = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
        Where-Object { $_.Culture.TwoLetterISOLanguageName -eq 'en' } |
        Select-Object -First 1
    if (-not $en) { throw 'In Windows Language options, install English speech recognition, then try again.' }
    [Threading.Thread]::CurrentThread.CurrentUICulture = $en.Culture
    [Threading.Thread]::CurrentThread.CurrentCulture = $en.Culture
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($en)
    $builder = [System.Speech.Recognition.GrammarBuilder]::new()
    $builder.Culture = $en.Culture
    $words = [string[]]@('ready','okay','go','next')
    $builder.Append([System.Speech.Recognition.Choices]::new($words))
    $engine.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
    # Give similar words and negative phrases a rejection path instead of
    # forcing every sound to compete against only one possible utterance.
    $reject = [System.Speech.Recognition.GrammarBuilder]::new()
    $reject.Culture = $en.Culture
    $reject.Append([System.Speech.Recognition.Choices]::new([string[]]@(
        'not ready','no','not yet','almost ready','are you ready','get ready',
        'already','steady','really','reagent','new reagent','zero','tare',
        'ready now','ready ready','measure','cancel','stop',
        'not next','not okay','okay okay','okay now','do not go',"don't go",'go ahead','go go','go now'
    )))
    $engine.LoadGrammar([System.Speech.Recognition.Grammar]::new($reject))
    $engine.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(250)
    $engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(450)
    function Send-Result($match) {
        $minimum = if ($match.Text -ieq 'okay') { 0.70 } else { 0.80 }
        if ($match -and $words -contains $match.Text -and $match.Confidence -ge $minimum) {
            $duration = [int]$match.Audio.Duration.TotalMilliseconds
            [Console]::WriteLine($match.Text.ToUpperInvariant() + " " + $duration)
        }
    }
"""

LISTEN = r"""
    $parent = [Diagnostics.Process]::GetProcessById(PARENT_ID)
    try { $engine.SetInputToDefaultAudioDevice() }
    catch { throw 'Check the default microphone and allow desktop microphone access in Windows Settings.' }
    Register-ObjectEvent -InputObject $engine -EventName SpeechRecognized -SourceIdentifier Keyword | Out-Null
    Register-ObjectEvent -InputObject $engine -EventName RecognizeCompleted -SourceIdentifier Finished | Out-Null
    Register-ObjectEvent -InputObject $engine -EventName AudioLevelUpdated -SourceIdentifier Meter | Out-Null
    $engine.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
    [Console]::WriteLine('LISTENING')
    while (-not $parent.HasExited) {
        Start-Sleep -Milliseconds 75
        $level = $engine.AudioLevel
        $finished = $false
        foreach ($eventItem in @(Get-Event)) {
            switch ($eventItem.SourceIdentifier) {
                'Keyword' { Send-Result $eventItem.SourceEventArgs.Result }
                'Meter' { $level = [Math]::Max($level, $eventItem.SourceEventArgs.AudioLevel) }
                'Finished' { $finished = $true }
            }
            Remove-Event -EventIdentifier $eventItem.EventIdentifier
        }
        [Console]::WriteLine("LEVEL $level")
        if ($finished) { throw 'Microphone input ended. Check the Windows input device.' }
    }
} catch {
    [Console]::WriteLine('ERROR ' + $_.Exception.GetBaseException().Message)
} finally {
    if ($engine) { $engine.Dispose() }
}
"""


def launch(script):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.Popen(
        [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW, text=True, encoding="utf-8", errors="replace"
    )


class Listener:
    def __init__(self):
        self.events = Queue()
        self.process = launch(GRAMMAR + LISTEN.replace("PARENT_ID", str(os.getpid())))
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        with self.process.stdout as output:
            for line in output:
                message = line.strip()
                if message == "LISTENING" or message.startswith(("ERROR ", "LEVEL ")) or message.partition(" ")[0] in COMMANDS:
                    self.events.put((monotonic(), message))
        self.events.put((monotonic(), "ERROR Speech recognition stopped. Check the default microphone and Windows microphone permissions."))

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=2)


class VoiceControl:
    """Consume commands on the Tk thread, never queue them for a later step."""
    def __init__(self, app, listener_factory=Listener):
        self.app = app
        self.factory = listener_factory
        self.ack_path = PROFILE / "microphone-v1.txt"
        self.word_path = PROFILE / "measurement-word.txt"
        self.word = load_word(self.word_path)
        self.acknowledged = False
        self.listener = self.timer = None
        self.listening = False
        self.accept_after = 0
        self.started = 0

    def set_word(self, word):
        if word not in WORDS:
            raise ValueError("Unknown measurement word.")
        self.word_path.parent.mkdir(parents=True, exist_ok=True)
        self.word_path.write_text(word, encoding="utf-8")
        self.word = word
        self.block()

    def confirm_microphone(self):
        if self.acknowledged or self.ack_path.is_file():
            return True
        allowed = messagebox.askyesno(
            "Use the microphone?",
            f'Allow Density Measurement to check sound levels and listen for “{self.word}” and “Next” on the default microphone?\n\n'
            f'With voice enabled, “{self.word}” takes one measurement. “Next” starts a new trial only after a completed trial. Settings is for testing only. '
            'Speech is processed on this PC. The app does not save audio.\n\n'
            'Uncheck the box to release the microphone, even when commands are paused. '
            'The app starts with voice off each time. Windows microphone permissions still apply.',
            parent=self.app.root)
        if allowed:
            self.acknowledged = True
            try:
                self.ack_path.parent.mkdir(parents=True, exist_ok=True)
                self.ack_path.write_text("Microphone information acknowledged.", encoding="utf-8")
            except OSError:
                pass  # A read-only profile will ask again at the next launch.
        return allowed

    def toggle(self):
        if not self.app.voice_enabled.get():
            self.stop()
            return
        self.start()

    def microphone_test(self, enable):
        if enable:
            self.start()
            return self.listener is not None
        if not self.app.voice_enabled.get():
            self.stop()
        return True

    def start(self):
        if self.listener:
            return
        if not self.confirm_microphone():
            self.app.voice_enabled.set(False)
            return
        try:
            self.listener = self.factory()
        except (OSError, KeyError):
            self.fail("Windows PowerShell could not start. Check availability with IT.")
            return
        self.started = monotonic()
        self.block()
        self.poll()

    def block(self, delay=0.35):
        # Discard speech started before a measurement, dialog or edit ended.
        self.accept_after = monotonic() + delay

    def available(self):
        a = self.app
        if a.busy or a.settings or a.root.grab_current() or not a.port:
            return False
        try:
            focus = a.root.focus_get()
        except (KeyError, tk.TclError):
            return False
        return (focus is not None and focus.winfo_toplevel() == a.root
                and bool(a.name.get().strip()) and bool(a.volume.get().strip())
                and a.ready["state"] != "disabled")

    def poll(self):
        if not self.listener:
            return
        now = monotonic()
        if not self.available():
            self.block()
        while True:
            try:
                received, message = self.listener.events.get_nowait()
            except Empty:
                break
            if message.startswith("ERROR "):
                self.fail(message[6:])
                return
            if message.startswith("LEVEL "):
                if self.app.settings is not None and message[6:].isdigit():
                    self.app.settings.audio_level(int(message[6:]))
                continue
            if message == "LISTENING":
                self.listening = True
                continue
            command, _, millis = message.partition(" ")
            if self.listening and command in (self.word.upper(), "NEXT"):
                try:
                    duration = int(millis) / 1000
                except ValueError:
                    continue
                if self.app.settings is not None:
                    if duration > 0 and now - received < 0.8:
                        self.app.settings.preview_word(command.title(),received)
                    continue
                # "Next" can only take a fresh baseline after a complete row.
                if command == "NEXT" and not self.app.between_trials:
                    continue
                # Account for the end-of-speech silence and reject stale events.
                if (self.app.voice_enabled.get() and duration > 0 and now - received < 0.8
                        and received - duration - 0.25 >= self.accept_after
                        and self.available()):
                    self.app.ready.invoke()
        if not self.listening and now - self.started > 15:
            self.fail("Startup timed out. Check Windows speech and microphone settings.")
            return
        if not self.listening:
            status = "Starting…"
        elif not self.app.voice_enabled.get():
            status = "Testing"
        elif not self.available() or monotonic() < self.accept_after:
            status = "Paused"
        else:
            status = "Listening"
        self.app.voice_status.configure(text=status,fg="#8cf0cc" if status=="Listening" else "#c9e5ec")
        self.timer = self.app.root.after(80,self.poll)

    def fail(self, reason):
        self.stop()
        if self.app.settings is not None:
            self.app.settings.mic_error(reason)
        self.app.status.configure(text=f"Voice off. {reason[:155]} You can still measure by clicking.",fg="#a44018")

    def stop(self):
        if self.timer:
            self.app.root.after_cancel(self.timer)
            self.timer = None
        self.listening = False
        self.app.voice_enabled.set(False)
        self.app.voice_status.configure(text="Off",fg="#c9e5ec")
        if self.listener:
            self.listener.stop()
            self.listener = None


CHECK = r"""
    [Console]::WriteLine("OK " + $en.Culture.Name)
} catch {
    [Console]::WriteLine("ERROR " + $_.Exception.GetBaseException().Message)
} finally {
    if ($engine) { $engine.Dispose() }
}
"""


def check_support():
    """Installer preflight. Loads the exact grammar without opening a microphone."""
    try:
        process = launch(GRAMMAR + CHECK)
        try:
            output, _ = process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            return False, "Speech support check timed out."
    except (OSError, KeyError):
        return False, "Windows PowerShell is unavailable."
    result = output.strip()
    if process.returncode == 0 and result.startswith("OK "):
        return True, result
    return False, result[:240] or "No compatible Windows speech engine available."


if __name__ == "__main__":
    if sys.argv[1:] != ["--check"]:
        raise SystemExit("Usage: python voice.py --check")
    supported, detail = check_support()
    print(detail)
    raise SystemExit(0 if supported else 1)
