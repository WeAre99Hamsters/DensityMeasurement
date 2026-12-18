"""App settings and live balance monitor. Only one serial operation may run at a time."""
from queue import Queue, Empty
from threading import Thread
import tkinter as tk
from tkinter import font, ttk
import scale
from time import monotonic
from voice import WORDS
from pathlib import Path


def set_window_icon(window):
    icon = Path(__file__).with_name("density.ico")
    if window.tk.call("tk", "windowingsystem") == "win32" and icon.is_file():
        window.iconbitmap(str(icon.resolve()))


class ScaleWindow:
    def __init__(self, parent, current, locked, select, closed, word, choose_word, voice_on, mic_test):
        self.select, self.closed = select, closed
        self.failures = 0
        self.reopened = False
        self.unavailable = False
        self.locked = locked
        self.link = None
        self.job = self.waiting = self.timer = None
        self.closing = self.verified = False
        self.results = Queue()
        self.devices = scale.ports()
        w = self.window = tk.Toplevel(parent)
        w.title("Settings")
        set_window_icon(w)
        w.transient(parent)
        w.resizable(False,False)
        w.protocol("WM_DELETE_WINDOW",self.close)
        w.bind("<Escape>",lambda e:self.close())
        bg,ink,muted = "#eff4f6","#123445","#456172"
        compact = w.winfo_screenheight() < 900 and w.winfo_fpixels("1i") > 108
        tight = compact and w.winfo_fpixels("1i") >= 135
        w.configure(bg=bg,padx=22,pady=6 if tight else 8 if compact else 16)
        # Wrap text in proportion to the font instead of a fixed pixel width.
        column = font.Font(w,family="Segoe UI",size=10).measure("0") * 66

        def text(parent,title,size=10,color=ink,bold=False,**kwargs):
            return tk.Label(parent,text=title,bg=parent["bg"],fg=color,justify="left",
                            font=("Segoe UI",size,"bold" if bold else "normal"),**kwargs)

        def button(parent,title,cmd,primary=False):
            return tk.Button(parent,text=title,command=cmd,font=("Segoe UI",11,"bold"),
                             cursor="hand2",relief="flat",bd=0,padx=14,pady=7,
                             fg="white" if primary else ink,bg="#006c61" if primary else "#dbe8ec")

        text(w,"Settings",17,bold=True).pack(anchor="w",pady=(0,3 if tight else 10))
        # Let the notebook manage page sizing and focus. Draw the selector
        # separately so the theme cannot shift a selected tab or its label.
        style = ttk.Style(w)
        style.layout("Settings.TNotebook.Tab", [])
        style.layout("Settings.TNotebook", [("Notebook.client", {"sticky":"nswe"})])
        style.configure("Settings.TNotebook",background=bg,borderwidth=0,
                        bordercolor=bg,lightcolor=bg,darkcolor=bg,tabmargins=0)
        rail = tk.Frame(w,bg="#d9e8ea",padx=3,pady=3)
        rail.pack(fill="x",pady=(0,6))
        self.tabs = ttk.Notebook(w,style="Settings.TNotebook",takefocus=False)
        self.tabs.pack(fill="both",expand=True,pady=(0,2 if tight else 8))
        scale_page = tk.Frame(self.tabs,bg=bg,padx=4,pady=5 if compact else 12)
        app_page = tk.Frame(self.tabs,bg=bg,padx=4,pady=5 if compact else 12)
        self.tab_buttons = []
        for index,(title,page) in enumerate((("Scale",scale_page),("App",app_page))):
            self.tabs.add(page,text=title)
            rail.columnconfigure(index,weight=1,uniform="section")
            tab = tk.Button(rail,text=title,command=lambda i=index:self.tabs.select(i),
                            font=("Segoe UI",11,"bold"),anchor="center",width=1,pady=5 if compact else 8,
                            cursor="hand2",relief="flat",overrelief="flat",bd=0,
                            highlightthickness=1,highlightcolor="#47b6aa",takefocus=True)
            tab.grid(row=0,column=index,sticky="nsew")
            tab.bind("<Left>",lambda event:self.move_tab(-1))
            tab.bind("<Right>",lambda event:self.move_tab(1))
            tab.bind("<Return>",lambda event:event.widget.invoke())
            self.tab_buttons.append(tab)
        self.paint_tabs()
        text(app_page,"Measurement word",14,ink,True).pack(anchor="w")
        text(app_page,"Choose the word that triggers one measurement. Your choice is saved for this Windows user.",
             11,muted,wraplength=column).pack(anchor="w",pady=(4,12))
        self.word = tk.StringVar(w,value=word)
        self.chosen = word
        self.choose_word = choose_word
        self.voice_on = voice_on
        self.changed_at = monotonic()
        self.heard = 0
        options = tk.Frame(app_page,bg=bg)
        options.pack(fill="x")
        self.options = {}
        for i,value in enumerate(WORDS):
            options.columnconfigure(i,weight=1,uniform="word")
            option = tk.Radiobutton(options,text=value,variable=self.word,value=value,
                                    command=self.select_word,indicatoron=False,relief="flat",bd=0,
                                    bg="white",fg=ink,selectcolor="#99e4ce",activebackground="#d7eee9",
                                    font=("Segoe UI",13,"bold"),cursor="hand2",pady=12)
            option.grid(row=0,column=i,padx=3,sticky="ew")
            self.options[value] = option
        self.word_message = text(app_page,"",10,"#006c61",True,wraplength=column)
        self.word_message.pack(anchor="w",pady=(8,12))
        self.mic_test = mic_test
        self.testing = tk.BooleanVar(w,value=False)
        self.mic_toggle = tk.Checkbutton(
            app_page,text="Test microphone",variable=self.testing,command=self.toggle_mic,
            font=("Segoe UI",12,"bold"),bg=bg,fg=ink,activebackground=bg,
            activeforeground=ink,cursor="hand2",highlightthickness=0)
        self.mic_toggle.pack(anchor="w")
        self.meter = tk.Canvas(app_page,height=20,width=435,bg=bg,highlightthickness=0)
        self.meter.pack(fill="x",pady=(6,2))
        self.bars = [self.meter.create_rectangle(i*17,1,i*17+14,19,fill="#c9d9df",outline="")
                     for i in range(25)]
        self.meter.bind("<Configure>",self.fit_meter)
        self.level_text = text(app_page,"Test off   •   Default Windows microphone",10,muted,wraplength=column)
        self.level_text.pack(anchor="w",pady=(0,6))
        self.tabs.bind("<<NotebookTabChanged>>",self.tab_changed)
        w.bind("<Control-Tab>",lambda event:self.move_tab(1))
        self.preview = text(app_page,"",11,ink,wraplength=column)
        self.preview.pack(anchor="w",pady=2 if tight else 4)
        self.word_hint()
        text(app_page,"Settings is for testing only. After a complete trial, say your word or “Next” "
             "to weigh the tube for the next trial.",
             10,muted,wraplength=column).pack(anchor="w",pady=(4 if tight else 14,0))
        self.done = button(w,"Done",self.close,True)
        self.done.pack(anchor="e")
        text(scale_page,"MT-SICS    •    9600 baud    /    8N1    /    XON/XOFF",10,muted).pack(anchor="w",pady=(0,12))
        bar = tk.Frame(scale_page,bg=bg)
        bar.pack(fill="x")
        self.choice = ttk.Combobox(bar,width=12,font=("Segoe UI",12),values=list(self.devices))
        self.choice.set(current)
        self.choice.pack(side="left",ipady=3)
        self.connect_button = button(bar,"Connect",self.toggle,True)
        self.connect_button.pack(side="left",padx=8)
        self.refresh = button(bar,"Refresh ports",self.list_devices)
        self.refresh.pack(side="right")
        self.detail = text(scale_page,"",10,muted,wraplength=column)
        self.detail.pack(anchor="w",pady=(4,9))
        self.choice.bind("<<ComboboxSelected>>",lambda event:self.describe())
        self.choice.bind("<Return>",lambda event:self.toggle())
        self.choice.bind("<KeyRelease>",lambda event:self.describe())
        self.describe()
        card = tk.Frame(scale_page,bg="white",pady=3 if compact else 10)
        card.pack(fill="x")
        self.state = text(card,"Disconnected",11,muted,True,wraplength=column)
        self.state.pack()
        self.display = text(card,"—",26 if tight else 30,ink,True)
        self.display.pack()
        if not tight:
            text(card,"Live weight preview",10,muted).pack()
        actions = tk.Frame(scale_page,bg=bg)
        actions.pack(fill="x",pady=(12,5))
        self.zero = button(actions,"Zero",lambda:self.change("Z"))
        self.tare = button(actions,"Tare",lambda:self.change("T"))
        self.zero.pack(side="left",expand=True,fill="x",padx=(0,5))
        self.tare.pack(side="right",expand=True,fill="x",padx=(5,0))
        help_text = ("Trial in progress. Finish the trial before changing ports, zeroing or taring."
                     if locked else "Zero the empty pan to clear tare. Tare only a holder you want to exclude. "
                     "Do this before placing the tube with reagent on the pan.")
        text(scale_page,help_text,10,muted,wraplength=column).pack(anchor="w",pady=(2,6))
        self.message = text(scale_page,"",10,wraplength=column,height=2 if compact else 3,width=66,anchor="w")
        self.message.pack(fill="x")
        self.ui()
        w.update_idletasks()
        x = max(0,parent.winfo_rootx()+(parent.winfo_width()-w.winfo_reqwidth())//2)
        y = max(0,parent.winfo_rooty()+(parent.winfo_height()-w.winfo_reqheight())//2)
        # Reserve room for both pages, including status messages.
        y = min(y, max(0,w.winfo_screenheight()-w.winfo_reqheight()-82))
        x = min(x, max(0,w.winfo_screenwidth()-w.winfo_reqwidth()-16))
        w.geometry(f"{w.winfo_reqwidth()}x{w.winfo_reqheight()}+{x}+{y}")
        w.grab_set()
        if current in self.devices:
            self.toggle()
        elif not locked and len(usb := [p for p,info in self.devices.items() if info.vid is not None])==1:
            self.choice.set(usb[0])
            self.describe()
            self.note("One USB adapter found. Click Connect to check whether it is the balance.")
        else:
            self.note("Choose a COM port or type its number, then click Connect.")

    def word_hint(self):
        self.word_message.configure(text=f"Selected    •    {self.chosen}",fg="#006c61")
        hint = (f"Say “{self.chosen}” or “Next” to test recognition here." if self.voice_on or self.testing.get() else
                "Check Test microphone to try the word without enabling hands-free measurements.")
        self.preview.configure(text=hint,fg="#123445")

    def move_tab(self,delta):
        index = (self.tabs.index("current") + delta) % len(self.tab_buttons)
        self.tabs.select(index)
        self.tab_buttons[index].focus_set()
        return "break"

    def paint_tabs(self):
        selected = self.tabs.index("current")
        for i,tab in enumerate(self.tab_buttons):
            active = i==selected
            fill = "#006c61" if active else "#ffffff"
            ink = "#ffffff" if active else "#255562"
            tab.configure(bg=fill,fg=ink,highlightbackground=fill,activeforeground=ink,
                          activebackground=fill if active else "#e6f6f2")

    def tab_changed(self,event):
        self.paint_tabs()
        if self.tabs.index("current")!=1:
            self.stop_test()

    def stop_test(self):
        if self.testing.get():
            self.testing.set(False)
            self.toggle_mic()

    def toggle_mic(self):
        enabled = self.testing.get()
        self.heard = 0
        self.changed_at = monotonic()
        self.draw_level(0)
        self.level_text.configure(text="Starting microphone…" if enabled else "Test off   •   Default Windows microphone",fg="#456172")
        if not self.mic_test(enabled):
            self.testing.set(False)
            if self.level_text["text"]=="Starting microphone…":
                self.level_text.configure(text="Microphone test canceled.")
        self.word_hint()

    def mic_error(self,reason):
        self.testing.set(False)
        self.voice_on = False
        self.draw_level(0)
        self.level_text.configure(text=f"Microphone unavailable. {reason[:110]}",fg="#a44018")
        self.word_hint()

    def fit_meter(self,event):
        spacing = event.width / len(self.bars)
        for i,bar in enumerate(self.bars):
            self.meter.coords(bar,round(i*spacing),1,round((i+1)*spacing)-3,19)

    def draw_level(self,level):
        for i,bar in enumerate(self.bars):
            color = "#00806d" if i<19 else "#d39313" if i<23 else "#c54934"
            self.meter.itemconfigure(bar,fill=color if level>i*4 else "#c9d9df")

    def audio_level(self,value):
        if not self.testing.get():
            return
        level = min(100,max(0,value))
        self.draw_level(level)
        if not level:
            hint = "Quiet • Speak into the microphone"
        elif level<10:
            hint = "Low signal"
        elif level>=95:
            hint = "Near maximum"
        else:
            hint = "Sound detected"
        self.level_text.configure(text=f"Mic active    {level} / 100    •    {hint}",fg="#123445")

    def select_word(self):
        value = self.word.get()
        try:
            self.choose_word(value)
        except OSError:
            self.word.set(self.chosen)
            self.word_message.configure(text="Could not save the word. Check your profile permissions.",fg="#a44018")
            return
        self.chosen = value
        self.heard = 0
        self.changed_at = monotonic()
        self.word_hint()

    def preview_word(self,word,received):
        if self.tabs.index("current")==1 and received>=self.changed_at and word in (self.chosen,"Next"):
            self.heard += 1
            self.preview.configure(text=f"Heard “{word}”   •   Test {self.heard}",fg="#006c61")

    def describe(self):
        info = self.devices.get(self.choice.get().strip().upper())
        self.detail.configure(text=info.description[:65] if info else "Select a port or type its number.")

    def list_devices(self):
        self.devices = scale.ports()
        self.choice.configure(values=list(self.devices))
        self.describe()

    def note(self,msg,error=False):
        self.message.configure(text=msg,fg="#a44018" if error else "#006c61")

    def ui(self):
        active = self.link is not None or self.job=="connect"
        changing = self.job in ("Z","T") or self.waiting in ("Z","T")
        self.choice.configure(state="disabled" if active or self.locked else "normal")
        self.refresh.configure(state="disabled" if active else "normal")
        self.connect_button.configure(text="Disconnect" if active else "Connect",
                                      state="disabled" if changing or self.closing else "normal")
        enabled = self.verified and not self.unavailable and not self.locked and not changing and not self.closing
        for b in (self.zero,self.tare):
            b.configure(state="normal" if enabled else "disabled")
        self.done.configure(state="disabled" if changing or self.closing else "normal")

    def toggle(self):
        if self.link is not None or self.job:
            self.disconnect()
            return
        try:
            self.name = scale.port_name(self.choice.get())
        except ValueError as exc:
            self.note(str(exc),True)
            return
        self.choice.set(self.name)
        self.describe()
        self.state.configure(text=f"Checking {self.name}…",fg="#456172")
        self.note("Waiting for an MT-SICS weight response…")
        self.failures = 0
        self.reopened = self.unavailable = False
        self.start("connect")

    def start(self,job):
        self.timer = None
        self.job = job
        self.ui()
        link = self.link
        def work():
            try:
                if job=="connect":
                    result = scale.connect(self.name)
                elif job=="live":
                    if self.failures:
                        # Drop late or partial replies only when recovering a live preview.
                        link.reset_input_buffer()
                    result = scale.weight(link,live=True)
                else:
                    result = scale.adjust(link,job)
            except Exception as exc:
                result = exc
            self.results.put(result)
        Thread(target=work,daemon=True).start()
        self.window.after(40,self.poll)

    def recover(self, error):
        """Recover read-only polling. Never replay a queued Zero or Tare."""
        canceled = self.waiting in ("Z","T")
        self.waiting = None
        self.unavailable = True
        self.display.configure(text="—")
        if isinstance(error,scale.BalanceStatus):
            self.failures = 0
            state = "Balance responding"
            delay = 700
        else:
            self.failures += 1
            if self.failures >= 3 or isinstance(error,OSError):
                if self.reopened:
                    self.disconnect()
                    self.note(f"{self.name} did not recover. Check the connection. {error}"[:175],True)
                    return
                self.link.close()
                self.link = None
                self.reopened = True
                self.failures = 0
                self.verified = False
                self.state.configure(text=f"Reconnecting to {self.name}…",fg="#a44018")
                self.note("Live readings paused. Reopening the serial port once.",True)
                self.start("connect")
                return
            state = "Retrying live weight"
            delay = 450*self.failures
        self.state.configure(text=f"{self.name}   •   {state}",fg="#a44018")
        reason = "Waiting for a fresh reading." if "No complete reply" in str(error) else str(error)
        self.note(("Pending adjustment canceled. " if canceled else "")+reason,True)
        self.ui()
        self.timer = self.window.after(delay,lambda:self.start("live"))

    def poll(self):
        try:
            result = self.results.get_nowait()
        except Empty:
            self.window.after(40,self.poll)
            return
        job,self.job = self.job,None
        if job=="connect" and not isinstance(result,Exception):
            self.link = result
        if self.closing or self.waiting=="disconnect":
            self.disconnect()
            return
        if isinstance(result,Exception):
            if job=="live" and isinstance(result,(ValueError,OSError)):
                self.recover(result)
                return
            self.waiting = None
            self.disconnect()
            prefix = {"Z":"Zero not confirmed. ","T":"Tare not confirmed. "}.get(job,"")
            self.note(f"{prefix}{self.name} • {result}"[:180],True)
            return
        if job=="connect":
            self.start("live")
            return
        if job=="live":
            if self.unavailable:
                self.note(f"{self.name} live readings restored.")
            self.failures = 0
            self.reopened = self.unavailable = False
            if not self.verified:
                self.verified = True
                try:
                    self.select(self.name,self.devices.get(self.name))
                    self.note(f"{self.name} selected for measurements. Click Done to return.")
                except OSError:
                    self.note(f"Using {self.name} for this session. Could not save the preference.",True)
            status = "Stable" if result.stable else "Unstable"
            self.state.configure(text=f"Connected   •   {self.name}   •   {status}",
                                 fg="#006c61" if result.stable else "#a44018")
            self.display.configure(text=f"{result.grams:.5f} g")
            if self.waiting:
                self.change(self.waiting)
                return
        else:
            self.note(result)
            self.start("live")
            return
        self.ui()
        self.timer = self.window.after(400,lambda:self.start("live"))

    def change(self,command):
        if self.unavailable or self.waiting=="disconnect" or self.locked or not self.verified or self.closing or self.job in ("Z","T"):
            return
        self.note("Waiting for the balance to confirm zero…" if command=="Z" else
                  "Waiting for the balance to confirm tare…")
        if self.job=="live":
            self.waiting = command
            self.ui()
            return
        self.waiting = None
        if self.timer:
            self.window.after_cancel(self.timer)
        self.display.configure(text="—")
        self.state.configure(text="Waiting for stability…",fg="#456172")
        self.start(command)

    def disconnect(self):
        if self.job in ("Z","T") or self.waiting in ("Z","T"):
            return
        if self.job:
            self.waiting = "disconnect"
            self.ui()
            return
        if self.timer:
            self.window.after_cancel(self.timer)
        if self.link is not None:
            self.link.close()
        self.timer = self.waiting = self.link = None
        self.verified = False
        if self.closing:
            self.window.destroy()
            self.closed()
            return
        self.state.configure(text="Disconnected",fg="#456172")
        self.display.configure(text="—")
        self.note("Select a port and connect to verify it.")
        self.ui()

    def close(self):
        if self.job in ("Z","T") or self.waiting in ("Z","T"):
            self.window.bell()
            return
        self.stop_test()
        self.closing = True
        self.disconnect()
