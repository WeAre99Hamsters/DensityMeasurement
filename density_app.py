"""Run with the project venv or double-click Start Density.cmd."""
import os
from copy import deepcopy
from datetime import datetime
from queue import Queue, Empty
from threading import Thread
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from pathlib import Path
import json
import scale
from scale_window import ScaleWindow, set_window_icon
from density import Run, RUNS, PHASES, PORT, weigh, atomic
from report import export
from voice import VoiceControl

BG, INK, MUTED, GREEN, WHITE, ALERT = "#eff4f6","#123445","#456172","#006c61","#ffffff","#a44018"
FONT = "Segoe UI"


def panel(parent, bg=WHITE, **kw):
    return tk.Frame(parent, bg=bg, **kw)


def label(parent, text="", size=11, color=INK, bold=False, **kw):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color, anchor="w",
                    justify="left", font=(FONT,size,"bold" if bold else "normal"), **kw)


def button(parent, title, action, primary=False):
    return tk.Button(parent, text=title, command=action, cursor="hand2", relief="flat",
                     font=(FONT,12 if primary else 10,"bold"), padx=16, pady=7,
                     bg=GREEN if primary else "#deebef", fg=WHITE if primary else INK,
                     activebackground="#104f50", activeforeground=WHITE, bd=0)


def fmt(x, spec=".5f"):
    return "—" if x is None else format(x, spec)


def optional_number(text, field):
    text = text.strip()
    if not text:
        return None
    try:
        return float(text.replace(",", "."))
    except ValueError:
        raise ValueError(f"Enter a number for {field} or leave it blank.") from None


class App:
    def __init__(self, root, folder=RUNS, reader=None):
        self.root, self.folder, self.reader = root, folder, reader
        self.busy = False
        self.queue = Queue()
        self.settings = None
        self.preference = folder / "scale.json"
        self.port = scale.preferred(self.preference,scale.ports())
        self.root.title("Density Measurement")
        set_window_icon(self.root)
        large_text = self.root.winfo_fpixels("1i") > 108
        self.root.geometry("1080x710" if large_text else "1080x682")
        self.root.minsize(1080 if large_text else 960,682 if large_text else 630)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", rowheight=27, background=WHITE, foreground=INK,
                        fieldbackground=WHITE, borderwidth=0, font=(FONT,10))
        style.configure("Treeview.Heading", background="#dbe8ec", foreground=INK,
                        font=(FONT,10,"bold"), relief="flat", padding=5)
        self.run = self.directory = None
        self.name = tk.StringVar()
        self.volume = tk.StringVar(value="100")
        self.temperature = tk.StringVar()
        self.humidity = tk.StringVar()
        self.voice_enabled = tk.BooleanVar(root, value=False)
        self.voice = VoiceControl(self)
        for field in (self.name, self.volume, self.temperature, self.humidity):
            field.trace_add("write", lambda *_: self.voice.block())
        self.build()
        self.voice_enabled.trace_add("write",lambda *_:self.update_instruction())
        self.refresh()
        self.name_entry.focus_set()

    def build(self):
        compact = self.root.winfo_fpixels("1i") > 108
        top = panel(self.root, INK, padx=24, pady=6 if compact else 12)
        top.pack(fill="x")
        label(top,"Density Measurement",17,WHITE,True).pack(side="left")
        self.scale_button = button(top,"Settings",self.open_scale)
        self.scale_button.pack(side="right")
        self.port_label = label(top,"",10,"#c9e5ec")
        self.port_label.pack(side="right",padx=14)
        self.voice_status = label(top,"Off",10,"#c9e5ec",width=10)
        self.voice_status.pack(side="right")
        self.voice_check = tk.Checkbutton(
            top,text=f"Listen for “{self.voice.word}”",variable=self.voice_enabled,
            command=self.voice.toggle,bg=INK,fg=WHITE,selectcolor=GREEN,
            activebackground=INK,activeforeground=WHITE,font=(FONT,11,"bold"),
            cursor="hand2",highlightthickness=0)
        self.voice_check.pack(side="right",padx=(4,7))
        self.show_port()
        body = panel(self.root,BG,padx=24,pady=6 if compact else 14)
        body.pack(fill="both",expand=True)
        fields = panel(body,BG)
        fields.pack(fill="x")
        fields.columnconfigure(0, weight=1)
        self.run_fields = []
        for i,(title,var,width) in enumerate((
                ("Reagent name",self.name,16), ("Volume (µL)",self.volume,8),
                ("Room temp (°C)",self.temperature,9), ("Humidity (% RH)",self.humidity,9))):
            label(fields,title,10,MUTED,True).grid(row=0,column=i,sticky="w",padx=(0,12))
            entry = ttk.Entry(fields,textvariable=var,font=(FONT,13),width=width)
            entry.grid(row=1,column=i,sticky="ew",ipady=4,padx=(0,12))
            self.run_fields.append(entry)
        self.name_entry,self.volume_entry,self.temp_entry,self.humidity_entry = self.run_fields
        self.new_button = button(fields,"New reagent",self.new)
        self.open_button = button(fields,"Open run",self.resume)
        self.new_button.grid(row=1,column=4,padx=(0,8))
        self.open_button.grid(row=1,column=5)
        hero = panel(body,padx=20,pady=6 if compact else 13)
        hero.pack(fill="x",pady=(7 if compact else 15,0))
        self.ready = button(hero,"Measure",self.request,True)
        self.ready.configure(font=(FONT,16,"bold"),width=14,pady=16)
        self.ready.bind("<Double-Button-1>",lambda event:"break")
        self.ready.pack(side="right",padx=(8,0))
        self.step = label(hero,"",10,GREEN,True)
        self.step.pack(anchor="w")
        self.prompt = label(hero,"",17,INK,True,wraplength=625)
        self.prompt.pack(anchor="w")
        self.note = label(hero,"",10,MUTED,wraplength=640)
        self.note.pack(anchor="w")

        cards = panel(body,BG)
        cards.pack(fill="x",pady=(10,0))
        self.cards = []
        for j,caption in enumerate(PHASES):
            cards.columnconfigure(j,weight=1,uniform="reading")
            card = panel(cards,padx=14,pady=4 if compact else 8)
            card.grid(row=0,column=j,sticky="nsew",padx=(0,9 if j<2 else 0))
            header = label(card,f"0{j+1}    {caption}",10,MUTED,True)
            header.pack(anchor="w")
            reading = label(card,"—",18,INK,True)
            reading.pack(anchor="w")
            self.cards.append((card,header,reading))

        results = panel(body,"#d7eee9",padx=14,pady=4 if compact else 8)
        results.pack(fill="x",pady=(10,0))
        self.metrics = []
        for j,caption in enumerate(("Aspirated density","Dispensed density","Net mass loss")):
            results.columnconfigure(j,weight=1,uniform="metric")
            label(results,caption,10,GREEN,True).grid(row=0,column=j,sticky="w")
            metric = label(results,"—",15,INK,True)
            metric.grid(row=1,column=j,sticky="w")
            self.metrics.append(metric)
        self.status = label(body,"",10,MUTED,wraplength=880)
        self.status.pack(fill="x",pady=4)
        toolbar = panel(body,BG)
        toolbar.pack(fill="x",pady=(0,7))
        self.summary = label(toolbar,"",10,INK,True)
        self.summary.pack(side="left")
        self.files = button(toolbar,"Run folder",self.show_folder)
        self.save_excel = button(toolbar,"Save Excel",self.report)
        self.undo_button = button(toolbar,"Undo last",self.undo)
        for control in (self.files,self.save_excel,self.undo_button):
            control.pack(side="right",padx=(7,0))
        self.notice = label(body,"",10,MUTED,wraplength=890)
        self.notice.pack(side="bottom",fill="x",pady=(5,0))
        table = panel(body)
        table.pack(fill="both",expand=True)
        cols = ["Trial","Before g","After asp. g","After disp. g","Out mg","Back mg",
                "Out g/mL","Back g/mL","Loss %","Status"]
        self.trials = ttk.Treeview(table,columns=cols,show="headings",height=4)
        for key,w in zip(cols,(49,87,103,104,78,79,87,92,87,99)):
            self.trials.heading(key,text=key)
            self.trials.column(key,width=w,anchor="center")
        scroll = ttk.Scrollbar(table,orient="vertical",command=self.trials.yview)
        scroll.pack(side="right",fill="y")
        self.trials.configure(yscrollcommand=scroll.set)
        self.trials.pack(fill="both",expand=True)
        self.trials.tag_configure("Mass gain",background="#fff0ce",foreground=ALERT)
        self.trials.tag_configure("Incomplete",background="#e0f5ee",foreground=GREEN)

    def show_port(self):
        self.port_label.configure(text=(self.port or "Choose port")+"    /    9600    8N1")

    def select_port(self, name, info):
        self.port = name
        self.show_port()
        data = json.dumps({"port":name, "adapter":scale.adapter(info)})
        self.folder.mkdir(parents=True,exist_ok=True)
        atomic(self.preference,lambda p:p.write_text(data,encoding="utf-8"))

    def choose_word(self, word):
        self.voice.set_word(word)
        self.voice_check.configure(text=f"Listen for “{word}”")
        self.update_instruction()

    def open_scale(self):
        if self.busy or self.settings:
            return
        locked = bool(self.run and self.run.phase)
        current = self.port if locked else scale.preferred(self.preference,scale.ports())
        self.settings = ScaleWindow(self.root,current,locked,self.select_port,self.scale_closed,
                                    self.voice.word,self.choose_word,self.voice_enabled.get(),
                                    self.voice.microphone_test)
        self.controls()

    def scale_closed(self):
        self.voice.microphone_test(False)
        self.settings = None
        self.voice.block()
        self.controls()

    def controls(self):
        self.scale_button.configure(state="disabled" if self.busy or self.settings else "normal")
        for field in self.run_fields:
            field.configure(state="readonly" if self.run or self.busy else "normal")
        for item in (self.ready,self.new_button,self.open_button):
            item.configure(state="disabled" if self.busy or self.settings else "normal")
        for item in (self.save_excel,self.files):
            item.configure(state="normal" if self.run and not self.busy else "disabled")
        self.undo_button.configure(state="normal" if self.run and self.run.active and not self.busy else "disabled")

    @property
    def between_trials(self):
        return bool(self.run and self.run.active and self.run.phase == 0)

    def update_instruction(self):
        word = self.voice.word
        if self.between_trials:
            note = (f"Say “{word}” or “Next” to record a fresh starting weight."
                    if self.voice_enabled.get() else
                    "Click Start next trial to record a fresh starting weight for this reagent.")
        else:
            phase = self.run.phase if self.run else 0
            trigger = f"Say “{word}”" if self.voice_enabled.get() else ("Click Ready" if phase else "Click Measure")
            note = (f"{trigger} before aspirating. Keep the same tare throughout.",
                    f"Keep the liquid in the tip, clear of the tube. {trigger} to weigh.",
                    f"Withdraw the tip. {trigger} to finish this trial.")[phase]
        self.note.configure(text=note)

    def refresh(self):
        self.controls()
        rows = list(self.run.rows()) if self.run else []
        phase = self.run.phase if self.run else 0
        row = rows[-1] if rows else [None]*11
        done = self.between_trials
        volume = format(self.run.volume,".12g") if self.run else ""
        if done:
            step = f"TRIAL {len(rows)} SAVED     /     NEXT UP     TRIAL {len(rows)+1}"
            prompt = "Weigh the tube before the next aspiration."
            action = "Start next trial"
        else:
            step = f"TRIAL {len(rows) or 1}     /     STEP {phase+1} OF 3"
            prompt = ("Place the tube with liquid on the balance.",
                      f"Aspirate {volume} µL from the tube.",
                      f"Dispense {volume} µL back into the tube.")[phase]
            action = "Ready" if phase else "Measure"
        self.step.configure(text=step)
        self.prompt.configure(text=prompt)
        self.update_instruction()
        self.ready.configure(text=action)
        for j,(card,header,reading) in enumerate(self.cards):
            bg = "#e0f5ee" if j==phase and not done else WHITE
            for widget in (card,header,reading):
                widget.configure(bg=bg)
            reading.configure(text="—" if row[j+1] is None else f"{row[j+1]:.5f} g")
        for widget,index,unit,spec in zip(self.metrics,(7,8,6),("g/mL","g/mL","mg"),(".5f",".5f",".2f")):
            widget.configure(text="—" if row[index] is None else f"{row[index]:{spec}} {unit}")
        gain = row[-1]=="Mass gain"
        message = ("Mass gain flagged. The final weight exceeds the initial weight. Review this trial."
                   if gain else "Loss % is the share of aspirated mass that did not return. It can include tip retention and evaporation."
                   if done else "Density = mass change (mg) ÷ entered volume (µL). Both estimates assume the full volume was transferred.")
        self.status.configure(text=message,fg=ALERT if gain else MUTED)
        self.trials.delete(*self.trials.get_children())
        for r in rows:
            values = [r[0],*[fmt(x) for x in r[1:4]],fmt(r[4],".2f"),fmt(r[5],".2f"),
                      fmt(r[7]),fmt(r[8]),fmt(r[9],".3%"),r[-1]]
            self.trials.insert("","end",values=values,tags=(r[-1],))
        self.trials.yview_moveto(1)
        summary = "Trial history"
        if self.run:
            out, back, combined = self.run.stats()
            if out[0]:
                unit = "trial" if out[0] == 1 else "trials"
                summary = (f"Combined mean   {combined[1]:.5f} g/mL    •    {out[0]} {unit}\n"
                           f"Out mean   {out[1]:.5f}    /    Back mean   {back[1]:.5f} g/mL")
        self.summary.configure(text=summary)
        if not self.run:
            self.notice.configure(text="Enter a reagent name and volume. Room temperature and humidity are optional.",fg=MUTED)

    def new(self):
        self.run = self.directory = None
        self.port = scale.preferred(self.preference,scale.ports())
        self.show_port()
        self.name.set("")
        self.temperature.set("")
        self.humidity.set("")
        self.refresh()
        self.name_entry.focus_set()

    def resume(self, file=None):
        if not file:
            file = filedialog.askopenfilename(initialdir=self.folder if self.folder.exists() else self.folder.parent,
                                              title="Open a saved session.json",filetypes=[("Density run","session.json")])
            self.voice.block()
        if not file:
            return
        try:
            directory = Path(file).parent
            run = Run.load(directory)
        except (ValueError, OSError, KeyError, TypeError) as err:
            messagebox.showerror("Cannot open run",str(err))
            return
        self.directory,self.run = directory,run
        if run.phase:
            self.port = run.active[-1].get("port",PORT)
        else:
            self.port = scale.preferred(self.preference,scale.ports())
        self.show_port()
        self.name.set(run.name)
        self.volume.set(format(run.volume,".12g"))
        self.temperature.set("" if run.temperature_c is None else format(run.temperature_c,".12g"))
        self.humidity.set("" if run.humidity_rh is None else format(run.humidity_rh,".12g"))
        self.refresh()
        self.report()

    def show_folder(self):
        os.startfile(self.directory)

    def report(self):
        try:
            export(self.run,self.directory)
        except Exception as exc:
            self.notice.configure(text=f"Session saved. Close the Excel file and click Save Excel to retry. {str(exc)[:95]}",fg=ALERT)
            return
        self.notice.configure(text=f"Saved   •   Runs  /  {self.directory.name}  /  Density.xlsx",fg=GREEN)

    def commit(self, updated):
        if self.run:
            directory = self.directory
            if Run.load(directory)!=self.run:
                raise ValueError("Run changed elsewhere. Reopen the saved session.")
        else:
            slug = "".join(c if c.isalnum() else "_" for c in updated.name[:32])
            directory = self.folder/(datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f_")+slug)
            directory.mkdir(parents=True)
        updated.save(directory)
        self.directory,self.run = directory,updated
        self.refresh()
        self.report()

    def undo(self):
        last = self.run.active[-1]
        confirmed = messagebox.askyesno("Repeat last reading",
                f"Undo trial {last['trial']} · {last['phase']} ({last['g']:.5f} g)?\n"
                "Restore the tube to that step before measuring again. The log keeps the original.")
        self.voice.block()
        if confirmed:
            try:
                updated = deepcopy(self.run)
                updated.undo()
                self.commit(updated)
            except (ValueError,OSError) as err:
                messagebox.showerror("Cannot undo",str(err))

    def request(self):
        if self.busy or self.settings:
            return
        try:
            if self.run:
                pending = deepcopy(self.run)
            else:
                try:
                    volume = float(self.volume.get().strip().replace(",","."))
                except ValueError:
                    raise ValueError("Enter the pipette volume in µL.") from None
                pending = Run(self.name.get(),volume,
                              temperature_c=optional_number(self.temperature.get(),"room temperature"),
                              humidity_rh=optional_number(self.humidity.get(),"humidity"))
        except ValueError as exc:
            self.status.configure(text=str(exc),fg=ALERT)
            return
        if not self.port:
            self.open_scale()
            return
        if pending.phase and pending.active[-1].get("port",PORT)!=self.port:
            self.status.configure(text="Reopen the saved session to restore its measurement port.",fg=ALERT)
            return
        self.busy = True
        self.voice.block()
        self.controls()
        self.ready.configure(text="Waiting…")
        self.status.configure(text="Waiting up to 30 seconds for a stable reading. Leave the tube in place.",fg=GREEN)

        def worker():
            try:
                self.queue.put(self.reader() if self.reader is not None else weigh(self.port))
            except Exception as exc:
                self.queue.put(exc)
        Thread(target=worker,daemon=True).start()
        self.root.after(80,self.poll,pending)

    def poll(self,pending):
        try:
            result = self.queue.get_nowait()
        except Empty:
            self.root.after(80,self.poll,pending)
            return
        self.busy = False
        self.voice.block()
        try:
            if isinstance(result,Exception):
                raise result
            pending.record(*result, port=self.port)
            self.commit(pending)
            # Allow speech beginning as soon as the fresh reading is saved.
            # Commands started before this point remain ineligible.
            self.voice.block(delay=0)
        except (ValueError,OSError) as err:
            self.refresh()
            self.status.configure(text=f"Not recorded. {err} Check this step before retrying.",fg=ALERT)

    def close(self):
        if self.settings:
            self.settings.close()
            return
        if self.busy:
            self.status.configure(text="Wait for this measurement to finish before closing.",fg=ALERT)
            return
        self.voice.stop()
        self.root.destroy()


if __name__=="__main__":
    root = tk.Tk()
    app = App(root)
    root.mainloop()
