# Density Measurement — Windows deployment

## What to package

- Bundle a tested Python runtime, Tkinter with its Tcl/Tk resources, PySerial from requirements.txt, and all application modules including voice.py, scale_window.py, scale.py and balance_test.py. The last module contains the shared serial reader. The Excel writer uses the Python standard library.
- Include density.ico beside scale_window.py in the application resources and use it as the Windows executable and shortcut icon.
- Start the packaged application directly. Start Density.cmd and the local .venv are for source development only. Do not copy a developer's virtual environment, Runs folder, adapter identity, measurements, or personal preferences into a release.
- Use a per-user writable data location for frozen builds. Test under a standard user account. Keep existing run folders when updating or uninstalling.
- Verify the USB serial adapter driver with the team's hardware. Port numbers can differ. Use Settings → Scale to identify the balance and verify a live weight on each PC.

## Optional English voice input

Voice defaults to off on every launch. On first opt-in the app asks for confirmation and stores the acknowledgment in the current Windows user's local app data. Either the main listening checkbox or Settings → App → Test microphone can start microphone access. Test-only listening ends when the user unchecks it, leaves the App tab or closes Settings. Test the level bar with quiet and spoken input before measuring. The listener uses local Windows PowerShell and System.Speech with an English desktop speech recognizer and the default Windows recording device. The app stores no audio or transcripts. Paused means commands are ignored while the listener may still have the microphone open. Uncheck the box to release it.

1. Include a setup check that calls voice.check_support() from the bundled runtime. For a source deployment run python voice.py --check. This loads the recognizer and grammar without microphone input. Success returns exit code 0 and the selected English locale. The check does not test microphone permissions or hardware.
2. On failure, keep manual measurement available. Offer an optional Windows prerequisite step. For missing English speech recognition, use Windows language options or ask IT to deploy the supported English Speech Feature on Demand with dependencies for that Windows release. Re-run the capability check. Do not copy Windows speech binaries or language models between PCs.
3. If Windows PowerShell or System.Speech is restricted, keep voice off and show the diagnostic to IT. Do not change execution policies or grant microphone permissions silently.
4. Let each operator choose the default input in Windows Sound settings and permit microphone access for desktop apps. On first use, enter a test reagent and volume, choose Ready, Okay or Go in Settings → App, enable the main Listen checkbox, and wait for Listening. Say the selected word once per step. After three readings, either the selected word or “Next” records the first weight of a new trial for the same reagent. Check that “Next” does nothing during an incomplete trial. The word is saved per Windows user in local app data. Confirm one reading per utterance, no measurements while Settings is open, and microphone release when unchecked or closed.
5. Test a PC without an English speech recognizer and a non-English Windows display language. Confirm that speech failure leaves mouse control and export usable. Test with the actual microphones and typical room noise before release.

## Windows references

- [Speech language components and dependencies](https://learn.microsoft.com/windows-hardware/manufacture/desktop/features-on-demand-language-fod?view=windows-11)
- [Microphone access for desktop apps](https://support.microsoft.com/en-us/windows/privacy/turn-on-app-permissions-for-your-microphone-in-windows)
