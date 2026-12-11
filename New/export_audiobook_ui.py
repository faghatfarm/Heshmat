"""Heshbil Reader - the Export Audiobook window.

A separate settings page with six sections (content, format, voice, Smart Reading, output
location, progress). The engine is in audiobook_export.py; this file only collects the
choices, checks them, starts the background job and shows its progress.
"""
import os
import queue
import re
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import audiobook_export as ae


# ----------------------------------------------------------------------------- plain helpers (no Tk)
def build_selection(mode, page_from, page_to, chapter_from, chapter_to):
    """Turn the form fields into a Selection. Raises ValueError with a readable message."""
    selection = ae.Selection(mode=mode)
    if mode == ae.MODE_PAGES:
        try:
            selection.page_from = int(str(page_from).strip())
            selection.page_to = int(str(page_to).strip())
        except ValueError:
            raise ValueError("Please enter the first and the last page as whole numbers.")
    elif mode == ae.MODE_CHAPTERS:
        if chapter_from is None or chapter_to is None or chapter_from < 0 or chapter_to < 0:
            raise ValueError("Please choose both a starting and an ending chapter.")
        selection.chapter_from, selection.chapter_to = int(chapter_from), int(chapter_to)
    return selection


def chapter_choice_labels(toc):
    """The book's real contents entries, indented by level (never invented titles)."""
    labels = []
    for title, _kind, _target, level in toc or []:
        labels.append("    " * max(0, int(level) - 1) + (str(title).strip() or "(untitled)"))
    return labels


def voice_choice_labels(voices):
    labels = []
    for v in voices:
        suffix = "  (online)" if v.engine == "edge" else ""
        if not v.ready:
            suffix += "  \u2013 not installed"
        labels.append(f"{v.label}{suffix}")
    return labels


def default_folder(saved):
    if saved and os.path.isdir(saved):
        return saved
    home = Path.home()
    for name in ("Music", "Documents"):
        if (home / name).is_dir():
            return str(home / name)
    return str(home)


def swap_extension(path, fmt):
    base, ext = os.path.splitext(path)
    return base + "." + fmt if ext.lower() in (".mp3", ".wav") else path


def missing_pages_message(missing):
    shown = ae.format_pages(missing)
    return (f"{len(missing)} page(s) in your selection have no text yet (they probably need OCR): {shown}.\n\n"
            "If you continue, those pages are LEFT OUT of the audiobook.\n\n"
            "Continue without them?  (Choose No to cancel, run OCR on them in the main window, then export.)")


def plan_summary(plan, fmt, voice_text, persian_count, persian_label):
    first, last = plan.first_page + 1, plan.last_page + 1
    where = f"page {first}" if first == last else f"pages {first}-{last}"
    lines = [f"{plan.paragraph_count} paragraphs, about {plan.total_chars:,} characters ({where}).",
             f"Estimated length: about {ae.format_duration(ae.estimate_seconds(plan))}. Format: {ae.FORMAT_LABELS[fmt]}.",
             f"Voice: {voice_text}"]
    if persian_count:
        lines.append(f"{persian_count} Persian paragraph(s) will be read with {persian_label} (online).")
    return "\n".join(lines)


def estimated_wav_bytes(plan):
    return int(ae.estimate_seconds(plan) * ae.SAMPLE_RATE * 2)


# ----------------------------------------------------------------------------- the window
class ExportAudiobookWindow:
    def __init__(self, reader, ctx, on_closed=None):
        self.reader, self.ctx, self.on_closed = reader, ctx, on_closed
        self.prefs = ae.load_export_settings(reader.settings)
        self.job = None
        self._poll_job = None
        self._closing = False
        self._last_path = ""
        self._applied_range_suffix = ""
        self._estimated_audio_seconds = 0.0
        self._export_started_at = None
        self._scroll_bindtag = f"ExportScroll_{id(self)}"
        palette = reader.palette()
        self.win = tk.Toplevel(reader.root)
        self.win.title(f"Export Audiobook \u2013 {ctx.title}")
        self.win.configure(bg=palette["bg"])
        screen_h = max(640, int(self.win.winfo_screenheight()) - 100)
        window_h = min(820, screen_h)
        self.win.geometry(f"760x{window_h}+90+40")
        self.win.minsize(640, min(640, window_h))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style()
        style.configure("Export.TLabelframe", background=palette.get("panel", palette["bg"]))
        style.configure("Export.TLabelframe.Label", background=palette.get("panel", palette["bg"]),
                        foreground=palette.get("head", palette.get("fg", "#000000")), font=("Segoe UI", 10, "bold"))

        # Put every export section in a vertically scrollable canvas. The scrollbar
        # remains visible and the mouse wheel works over the controls as well.
        shell = ttk.Frame(self.win)
        shell.pack(fill="both", expand=True)
        canvas = tk.Canvas(shell, bg=palette["bg"], highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(shell, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        outer = ttk.Frame(canvas, padding=12)
        self._scroll_canvas = canvas
        self._scroll_inner = outer
        self._scroll_window = canvas.create_window((0, 0), window=outer, anchor="nw")
        outer.bind("<Configure>", self._update_scroll_region)
        canvas.bind("<Configure>", self._resize_scroll_content)

        self.outer = outer
        self._section_content(outer)
        self._section_format(outer)
        self._section_voice(outer)
        self._section_smart(outer)
        self._section_output(outer)
        self._section_progress(outer)
        self._install_scroll_wheel(outer)
        self._update_mode_controls()
        self._update_routing()
        self.win.after(250, self._check_mp3)

    # ---- scroll helpers
    def _update_scroll_region(self, _event=None):
        try:
            self._scroll_canvas.configure(scrollregion=self._scroll_canvas.bbox("all"))
        except tk.TclError:
            pass

    def _resize_scroll_content(self, event):
        try:
            self._scroll_canvas.itemconfigure(self._scroll_window, width=event.width)
        except tk.TclError:
            pass

    def _install_scroll_wheel(self, root_widget):
        """Use a private bindtag so wheel events scroll this window only."""
        def visit(widget):
            try:
                tags = list(widget.bindtags())
                if self._scroll_bindtag not in tags:
                    tags.insert(1, self._scroll_bindtag)
                    widget.bindtags(tuple(tags))
                for child in widget.winfo_children():
                    visit(child)
            except tk.TclError:
                pass
        visit(root_widget)
        self.win.bind_class(self._scroll_bindtag, "<MouseWheel>", self._on_mousewheel)
        self.win.bind_class(self._scroll_bindtag, "<Button-4>", self._on_mousewheel)
        self.win.bind_class(self._scroll_bindtag, "<Button-5>", self._on_mousewheel)

    def _on_mousewheel(self, event):
        try:
            if getattr(event, "num", None) == 4:
                amount = -3
            elif getattr(event, "num", None) == 5:
                amount = 3
            else:
                delta = int(getattr(event, "delta", 0) or 0)
                amount = -int(delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
            if amount:
                self._scroll_canvas.yview_scroll(amount, "units")
        except tk.TclError:
            pass
        return "break"

    # ---- helpers
    def _frame(self, parent, title):
        frame = ttk.LabelFrame(parent, text=title, padding=(10, 6), style="Export.TLabelframe")
        frame.pack(fill="x", pady=(0, 8))
        return frame

    # ---- 1. content
    def _section_content(self, parent):
        box = self._frame(parent, "1. Content selection")
        self.mode_var = tk.StringVar(value=ae.MODE_ENTIRE)
        self.page_from_var, self.page_to_var = tk.StringVar(value="1"), tk.StringVar(value=str(self.ctx.total_pages))
        unit = "page" if self.ctx.kind == "pdf" else "page (of the text view)"
        ttk.Radiobutton(box, text="Entire book", value=ae.MODE_ENTIRE, variable=self.mode_var,
                        command=self._update_mode_controls).grid(row=0, column=0, columnspan=6, sticky="w")
        ttk.Radiobutton(box, text="Page range", value=ae.MODE_PAGES, variable=self.mode_var,
                        command=self._update_mode_controls).grid(row=1, column=0, sticky="w")
        ttk.Label(box, text=f"from {unit}").grid(row=1, column=1, sticky="e", padx=(10, 4))
        self.page_from_entry = ttk.Entry(box, width=7, textvariable=self.page_from_var)
        self.page_from_entry.grid(row=1, column=2)
        ttk.Label(box, text="to").grid(row=1, column=3, padx=4)
        self.page_to_entry = ttk.Entry(box, width=7, textvariable=self.page_to_var)
        self.page_to_entry.grid(row=1, column=4)
        ttk.Label(box, text=f"(1\u2013{self.ctx.total_pages})").grid(row=1, column=5, padx=6, sticky="w")
        self.chapters_ok = bool(self.ctx.toc)
        self.chapter_radio = ttk.Radiobutton(box, text="Chapters", value=ae.MODE_CHAPTERS, variable=self.mode_var,
                                             command=self._update_mode_controls)
        self.chapter_radio.grid(row=2, column=0, sticky="w", pady=(4, 0))
        labels = chapter_choice_labels(self.ctx.toc)
        self.chapter_labels = labels
        ttk.Label(box, text="from").grid(row=2, column=1, sticky="e", padx=(10, 4), pady=(4, 0))
        self.chapter_from = ttk.Combobox(box, values=labels, state="readonly", width=34)
        self.chapter_from.grid(row=2, column=2, columnspan=4, sticky="we", pady=(4, 0))
        ttk.Label(box, text="to").grid(row=3, column=1, sticky="e", padx=(10, 4), pady=(4, 0))
        self.chapter_to = ttk.Combobox(box, values=labels, state="readonly", width=34)
        self.chapter_to.grid(row=3, column=2, columnspan=4, sticky="we", pady=(4, 0))
        if labels:
            self.chapter_from.current(0)
            self.chapter_to.current(0)
        self.chapter_note = ttk.Label(box, wraplength=640, justify="left", style="Muted.TLabel")
        self.chapter_note.grid(row=4, column=0, columnspan=6, sticky="w", pady=(4, 0))
        if self.chapters_ok:
            self.chapter_note.config(text="The chosen chapters and everything between them are exported; "
                                          "sub-chapters of the last chapter are included.")
        else:
            self.chapter_note.config(text="This book has no usable table of contents, so chapter selection is not "
                                          "available. Use Entire book or Page range instead.")
            self.chapter_radio.state(["disabled"])
        box.columnconfigure(2, weight=1)

    def _update_mode_controls(self):
        mode = self.mode_var.get()
        for widget in (self.page_from_entry, self.page_to_entry):
            widget.state(["!disabled"] if mode == ae.MODE_PAGES else ["disabled"])
        for widget in (self.chapter_from, self.chapter_to):
            widget.state(["!disabled", "readonly"] if (mode == ae.MODE_CHAPTERS and self.chapters_ok) else ["disabled"])

    # ---- 2. format
    def _section_format(self, parent):
        box = self._frame(parent, "2. Audio format")
        self.format_var = tk.StringVar(value=self.prefs["format"])
        for col, fmt in enumerate((ae.FORMAT_MP3, ae.FORMAT_WAV)):
            ttk.Radiobutton(box, text=ae.FORMAT_LABELS[fmt], value=fmt, variable=self.format_var,
                            command=self._on_format_changed).grid(row=0, column=col, sticky="w", padx=(0, 24))
        self.format_note = ttk.Label(box, text="Checking the MP3 encoder \u2026", style="Muted.TLabel", wraplength=640, justify="left")
        self.format_note.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(box, text="The result is ONE continuous audio file for everything you selected.",
                  style="Muted.TLabel").grid(row=2, column=0, columnspan=2, sticky="w")

    def _check_mp3(self):
        ok, text = ae.mp3_support_message()
        self.mp3_ok = ok
        self.format_note.config(text=text if self.format_var.get() == ae.FORMAT_MP3 or not ok else
                                "WAV is uncompressed 16-bit PCM (large files).")

    def _on_format_changed(self):
        self.path_var.set(swap_extension(self.path_var.get(), self.format_var.get()))
        self._check_mp3()

    # ---- 3. voice
    def _section_voice(self, parent):
        box = self._frame(parent, "3. Voice")
        self.voice_labels = voice_choice_labels(self.ctx.voices)
        keys = [v.key for v in self.ctx.voices]
        wanted = self.prefs["voice"] if self.prefs["voice"] in keys else self.ctx.default_voice
        self.voice_combo = ttk.Combobox(box, values=self.voice_labels, state="readonly", width=48)
        self.voice_combo.grid(row=0, column=0, sticky="w")
        self.voice_combo.current(keys.index(wanted) if wanted in keys else 0)
        self.voice_combo.bind("<<ComboboxSelected>>", lambda _e: self._update_routing())
        self.routing_label = ttk.Label(box, wraplength=640, justify="left", style="Muted.TLabel")
        self.routing_label.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Label(box, text="This choice does not change the voice you use for listening.",
                  style="Muted.TLabel").grid(row=2, column=0, columnspan=3, sticky="w")
        ttk.Label(box, text="Export volume").grid(row=3, column=0, sticky="w", pady=(8, 2))
        self.volume_var = tk.DoubleVar(value=float(self.prefs.get("volume", 100)))
        self.volume_scale = ttk.Scale(box, from_=0, to=100, variable=self.volume_var,
                                      command=self._on_volume_changed)
        self.volume_scale.grid(row=3, column=1, sticky="ew", padx=(10, 8), pady=(8, 2))
        self.volume_label = ttk.Label(box, text=f"{int(round(self.volume_var.get()))}%", width=5, anchor="e")
        self.volume_label.grid(row=3, column=2, sticky="e", pady=(8, 2))
        ttk.Label(box, text="Changes the saved audiobook's loudness only; live playback volume is unchanged.",
                  style="Muted.TLabel").grid(row=4, column=0, columnspan=3, sticky="w", pady=(2, 0))
        box.columnconfigure(1, weight=1)

    def _on_volume_changed(self, raw_value=None):
        try:
            value = max(0, min(100, int(round(float(raw_value if raw_value is not None else self.volume_var.get())))))
            self.volume_var.set(value)
            self.volume_label.config(text=f"{value}%")
        except (TypeError, ValueError, tk.TclError):
            pass

    def selected_voice_key(self):
        index = self.voice_combo.current()
        return self.ctx.voices[index].key if 0 <= index < len(self.ctx.voices) else self.ctx.default_voice

    def _update_routing(self):
        try:
            engine = self.ctx.make_engine(self.selected_voice_key())
            self.routing_label.config(text=engine.description)
        except ae.ExportError as exc:
            self.routing_label.config(text=f"\u26a0 {exc}")

    # ---- 4. Smart Reading (own settings)
    def _section_smart(self, parent):
        box = self._frame(parent, "4. Smart Reading settings (this audiobook only)")
        smart = self.prefs["smart"]
        self.smart_enabled = tk.BooleanVar(value=smart["enabled"])
        ttk.Checkbutton(box, text="Enable Smart Reading", variable=self.smart_enabled,
                        command=self._update_smart_controls).grid(row=0, column=0, columnspan=3, sticky="w")
        self.pause_vars, self.smart_widgets = {}, []
        for row, (key, label) in enumerate(ae.PAUSE_FIELDS, start=1):
            ttk.Label(box, text=label).grid(row=row, column=0, sticky="w", pady=1)
            var = tk.StringVar(value=f"{smart[key]:g}")
            entry = ttk.Entry(box, width=6, textvariable=var)
            entry.grid(row=row, column=1, padx=8)
            ttk.Label(box, text="seconds").grid(row=row, column=2, sticky="w")
            self.pause_vars[key] = var
            self.smart_widgets.append(entry)
        row = len(ae.PAUSE_FIELDS) + 1
        ttk.Label(box, text="A paragraph counts as long from").grid(row=row, column=0, sticky="w", pady=1)
        self.chars_var = tk.StringVar(value=str(smart["long_paragraph_chars"]))
        chars_entry = ttk.Entry(box, width=6, textvariable=self.chars_var)
        chars_entry.grid(row=row, column=1, padx=8)
        ttk.Label(box, text="characters").grid(row=row, column=2, sticky="w")
        self.smart_widgets.append(chars_entry)
        self.reset_button = ttk.Button(box, text="Reset to defaults", command=self._reset_smart)
        self.reset_button.grid(row=row + 1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(box, text="These values are saved separately. They never change the Smart Reading you use while listening.",
                  style="Muted.TLabel", wraplength=640, justify="left").grid(row=row + 2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        box.columnconfigure(0, weight=1)
        self._update_smart_controls()

    def _update_smart_controls(self):
        state = ["!disabled"] if self.smart_enabled.get() else ["disabled"]
        for widget in self.smart_widgets:
            widget.state(state)

    def _reset_smart(self):
        defaults = ae.SMART_DEFAULTS
        self.smart_enabled.set(defaults["enabled"])
        for key, var in self.pause_vars.items():
            var.set(f"{defaults[key]:g}")
        self.chars_var.set(str(defaults["long_paragraph_chars"]))
        self._update_smart_controls()

    def read_smart(self):
        """Validated Smart Reading values (raises ValueError). Disabled = keep the typed values but export without pauses."""
        values = ae.parse_smart_form(self.smart_enabled.get(), {k: v.get() for k, v in self.pause_vars.items()},
                                     self.chars_var.get())
        return values

    # ---- 5. output
    def _section_output(self, parent):
        box = self._frame(parent, "5. Output location")
        folder = default_folder(self.prefs["folder"])
        self.path_var = tk.StringVar(value=os.path.join(folder, ae.default_file_name(self.ctx.title, self.prefs["format"])))
        entry = ttk.Entry(box, textvariable=self.path_var)
        entry.grid(row=0, column=0, sticky="we")
        self.browse_button = ttk.Button(box, text="Save as \u2026", command=self.browse)
        self.browse_button.grid(row=0, column=1, padx=(8, 0))
        self.path_entry = entry
        box.columnconfigure(0, weight=1)

    def browse(self):
        fmt = self.format_var.get()
        current = self.path_var.get()
        chosen = filedialog.asksaveasfilename(
            parent=self.win, title="Save audiobook as", defaultextension="." + fmt,
            initialdir=os.path.dirname(current) or default_folder(""), initialfile=os.path.basename(current),
            filetypes=[(ae.FORMAT_LABELS[fmt], "*." + fmt)])
        if chosen:
            self.path_var.set(swap_extension(chosen, fmt) if not chosen.lower().endswith("." + fmt) else chosen)

    # ---- 6. progress
    def _section_progress(self, parent):
        box = self._frame(parent, "6. Export")
        row = ttk.Frame(box)
        row.pack(fill="x")
        self.export_button = ttk.Button(row, text="Export audiobook", command=self.start_export)
        self.export_button.pack(side="left")
        self.cancel_button = ttk.Button(row, text="Cancel", command=self.cancel_export)
        self.cancel_button.pack(side="left", padx=8)
        self.cancel_button.state(["disabled"])
        self.open_button = ttk.Button(row, text="Open folder", command=self.open_folder)
        self.open_button.pack(side="right")
        self.open_button.state(["disabled"])
        self.bar = ttk.Progressbar(box, orient="horizontal", mode="determinate", maximum=100)
        self.bar.pack(fill="x", pady=(8, 2))
        self.percent_label = ttk.Label(box, text="0 %", wraplength=680, justify="left")
        self.percent_label.pack(anchor="w")
        self.stage_label = ttk.Label(box, text="Status: Ready to export.", wraplength=680, justify="left")
        self.stage_label.pack(anchor="w", pady=(2, 0))
        self.now_label = ttk.Label(box, text="Nothing is being processed.", wraplength=680, justify="left")
        self.now_label.pack(anchor="w", pady=(2, 0))
        self.status_label = ttk.Label(box, text="Choose what to export, then press Export.", wraplength=680, justify="left")
        self.status_label.pack(anchor="w", pady=(4, 0))

    def _set_busy(self, busy):
        state = ["disabled"] if busy else ["!disabled"]
        for widget in (self.export_button, self.browse_button, self.path_entry, self.reset_button,
                       self.voice_combo, self.volume_scale):
            try:
                widget.state(state)
            except Exception:
                pass
        self.cancel_button.state(["!disabled"] if busy else ["disabled"])
        if not busy:
            self._update_mode_controls()

    # ---- output file naming
    @staticmethod
    def _safe_name_part(value, limit=44):
        text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value or ""))
        text = re.sub(r"\s+", "_", text.strip())
        text = re.sub(r"_+", "_", text).strip(" ._-")
        return (text or "Chapter")[:limit].rstrip(" ._-")

    def _selection_filename_suffix(self, selection):
        if selection.mode == ae.MODE_ENTIRE:
            return "_full_book"
        if selection.mode == ae.MODE_PAGES:
            return f"_page{int(selection.page_from)}_{int(selection.page_to)}"

        start_i, end_i = int(selection.chapter_from), int(selection.chapter_to)
        start_title = self.chapter_labels[start_i].strip() if 0 <= start_i < len(self.chapter_labels) else "Chapter"
        end_title = self.chapter_labels[end_i].strip() if 0 <= end_i < len(self.chapter_labels) else start_title
        start_match = re.match(r"^chapter\s+(\d+)\b", start_title, re.IGNORECASE)
        end_match = re.match(r"^chapter\s+(\d+)\b", end_title, re.IGNORECASE)
        if start_match and end_match:
            first_num, last_num = start_match.group(1), end_match.group(1)
            range_text = first_num if first_num == last_num else f"{first_num}_{last_num}"
            return f"_Chapter_{range_text}"
        if start_i == end_i:
            return "_Chapter_" + self._safe_name_part(start_title)
        return ("_Chapter_" + self._safe_name_part(start_title, 32) + "_" +
                self._safe_name_part(end_title, 32))

    def _voice_filename_suffix(self, voice_key):
        choice = next((voice for voice in self.ctx.voices if voice.key == voice_key), None)
        if choice is None:
            label = str(voice_key or "Voice")
        elif str(choice.key).casefold() == "edge_guy":
            label = "Guy"
        else:
            label = str(choice.label or choice.key).split("·", 1)[0].strip()
        return "_" + self._safe_name_part(label, 24)

    def _apply_selection_filename(self, selection, fmt, voice_key=None):
        path = self.path_var.get().strip().strip('"')
        if not path:
            return path
        root, ext = os.path.splitext(path)
        # Remove the suffix Heshbil added on the previous attempt before
        # applying the currently selected range, so repeated exports never
        # accumulate duplicate page/chapter labels.
        if self._applied_range_suffix and root.endswith(self._applied_range_suffix):
            root = root[:-len(self._applied_range_suffix)]
        suffix = self._selection_filename_suffix(selection)
        if voice_key:
            suffix += self._voice_filename_suffix(voice_key)
        # Keep the user's base name, but always use the selected output format.
        new_path = root.rstrip(" _-") + suffix + "." + fmt
        self._applied_range_suffix = suffix
        self.path_var.set(new_path)
        return new_path

    # ---- starting
    def start_export(self):
        if self.job is not None and self.job.is_running():
            return
        if getattr(self.reader, "playing", False) or getattr(self.reader, "paused", False):
            messagebox.showinfo("Export Audiobook", "Narration is playing. Press Stop in the main window first: exporting "
                                "uses the same voices and cannot run at the same time.", parent=self.win)
            self.status_label.config(text="Press Stop in the main window, then export.")
            return
        try:
            selection = build_selection(self.mode_var.get(), self.page_from_var.get(), self.page_to_var.get(),
                                        self.chapter_from.current(), self.chapter_to.current())
            smart = self.read_smart()
            fmt = self.format_var.get()
            voice_key = self.selected_voice_key()
            engine = self.ctx.make_engine(voice_key)
            ready, why = (self.ctx.text_ready() if self.ctx.text_ready else (True, ""))
            if not ready:
                raise ae.ExportError(why)
            if fmt == ae.FORMAT_MP3 and not ae.pick_mp3_backend():
                raise ae.ExportError(ae.mp3_support_message()[1])
            plan = self.ctx.make_plan(selection, smart)
        except (ValueError, ae.ExportError) as exc:
            messagebox.showerror("Export Audiobook", str(exc), parent=self.win)
            self.status_label.config(text=str(exc))
            return
        if plan.missing_pages and not messagebox.askyesno("Pages need OCR", missing_pages_message(plan.missing_pages), parent=self.win):
            self.status_label.config(text="Cancelled. Run OCR on the pages that have no text, then export again.")
            return
        if not plan.paragraphs:
            messagebox.showerror("Export Audiobook", "There is no readable text in the chosen part of the book.", parent=self.win)
            return
        if fmt == ae.FORMAT_WAV and estimated_wav_bytes(plan) > ae.WAV_MAX_BYTES * 0.95:
            messagebox.showerror("Export Audiobook", "This selection would be larger than the 4 GB limit of WAV files. "
                                 "Choose MP3, or export fewer pages or chapters.", parent=self.win)
            return
        volume_percent = max(0, min(100, int(round(self.volume_var.get()))))
        self._apply_selection_filename(selection, fmt, voice_key)
        try:
            out_path = self._check_output(fmt)
        except ae.ExportError as exc:
            messagebox.showerror("Export Audiobook", str(exc), parent=self.win)
            self.status_label.config(text=str(exc))
            return
        persian = ae.count_matching(plan.paragraphs, self.ctx.is_rtl_paragraph)
        self.status_label.config(text=plan_summary(plan, fmt, engine.description.splitlines()[0], persian,
                                                   self.ctx.persian_voice_label))
        self.reader.save_export_prefs({"format": fmt, "voice": voice_key,
                                       "folder": os.path.dirname(out_path),
                                       "volume": volume_percent, "smart": smart})
        self.reader._export_active = True
        self._last_path = out_path
        self._estimated_audio_seconds = max(0.0, ae.estimate_seconds(plan))
        self._export_started_at = time.monotonic()
        self.job = ae.ExportJob(plan, out_path, fmt, engine,
                                chapter_of=self.ctx.chapter_labeler(),
                                volume=volume_percent / 100.0)
        self.bar.configure(value=0)
        self.percent_label.config(text=f"0 %  ·  Estimated audio: {ae.format_duration(self._estimated_audio_seconds)}")
        self.stage_label.config(text="Status: Preparing the audio file…")
        self.now_label.config(text="The first sentence may take a few seconds to generate.")
        self.open_button.state(["disabled"])
        self._set_busy(True)
        self.job.start()
        self._poll_job = self.win.after(120, self._poll)

    def _check_output(self, fmt):
        path = self.path_var.get().strip().strip('"')
        if not path:
            raise ae.ExportError("Please choose where to save the audiobook.")
        if not path.lower().endswith("." + fmt):
            path = swap_extension(path, fmt) if os.path.splitext(path)[1].lower() in (".mp3", ".wav") else path + "." + fmt
            self.path_var.set(path)
        folder = os.path.dirname(os.path.abspath(path))
        if not os.path.isdir(folder):
            raise ae.ExportError(f"The folder does not exist:\n{folder}")
        if os.path.isdir(path):
            raise ae.ExportError("The save location is a folder. Please type a file name.")
        if os.path.exists(path) and not messagebox.askyesno("Replace file?", f"'{os.path.basename(path)}' already exists. Replace it?\n\n"
                                                            "(The old file stays untouched until the new one is complete.)", parent=self.win):
            raise ae.ExportError("Cancelled: the existing file was not replaced.")
        return path

    # ---- running
    def _poll(self):
        self._poll_job = None
        job = self.job
        finished_event = None
        while True:
            try:
                kind, payload = job.events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                self._show_progress(payload)
            elif kind == "status":
                self.stage_label.config(text=f"Status: {payload}")
            else:
                finished_event = (kind, payload)
        if finished_event is not None:
            self._finish(*finished_event)
            return
        if job.finished.is_set() and job.events.empty():
            self._finish("error", job.error or "The export stopped unexpectedly.")
            return
        self._poll_job = self.win.after(120, self._poll)

    def _show_progress(self, p):
        fraction = min(1.0, max(0.0, float(p.fraction)))
        percent = int(fraction * 100)
        self.bar.configure(value=percent)
        total_audio = max(0.0, float(self._estimated_audio_seconds))
        remaining_audio = max(0.0, total_audio * (1.0 - fraction))
        progress_text = (f"{percent} % complete  ·  {ae.format_duration(p.seconds)} audio created  ·  "
                         f"about {ae.format_duration(remaining_audio)} audio remaining "
                         f"(estimated total: {ae.format_duration(total_audio)})")
        elapsed = max(0.0, time.monotonic() - (self._export_started_at or time.monotonic()))
        if fraction >= 0.03 and elapsed > 0:
            remaining_wall = elapsed * (1.0 - fraction) / fraction
            progress_text += f"  ·  approx. {ae.format_duration(remaining_wall)} until finished"
        else:
            progress_text += "  ·  estimating finish time…"
        self.percent_label.config(text=progress_text)
        where = p.page_label + (f"  ·  {p.chapter}" if p.chapter else "")
        self.now_label.config(text=f"Currently generating: {where}")

    def _finish(self, kind, payload):
        self.reader._export_active = False
        self._set_busy(False)
        if kind == "done":
            self.bar.configure(value=100)
            self.percent_label.config(text="100 % complete  ·  Audiobook saved successfully")
            self.stage_label.config(text="Status: Complete.")
            self.now_label.config(text="Finished.")
            text = (f"Saved: {payload.path}\n{ae.format_duration(payload.seconds)} \u00b7 {payload.size_bytes / 1048576:.1f} MB \u00b7 "
                    f"{ae.FORMAT_LABELS[payload.fmt]}" + (f" \u00b7 {payload.bitrate_note}" if payload.bitrate_note else ""))
            if payload.missing_pages:
                text += f"\nLeft out (no text): pages {ae.format_pages(payload.missing_pages)}."
            self.status_label.config(text=text)
            self.open_button.state(["!disabled"])
            messagebox.showinfo("Export finished", text, parent=self.win)
        elif kind == "cancelled":
            self.stage_label.config(text="Status: Cancelled.")
            self.now_label.config(text="Cancelled.")
            self.status_label.config(text="Export cancelled. No audiobook file was saved and the temporary file was removed.")
        else:
            self.stage_label.config(text="Status: Export failed.")
            self.now_label.config(text="Export failed.")
            self.status_label.config(text=f"Export failed: {payload}\nNo audiobook file was saved.")
            messagebox.showerror("Export failed", f"{payload}\n\nNo audiobook file was saved.", parent=self.win)
        self.job = None
        if self._closing:
            self._destroy()

    def cancel_export(self):
        if self.job is not None and self.job.is_running():
            self.job.request_cancel()
            self.cancel_button.state(["disabled"])
            self.stage_label.config(text="Status: Cancelling export…")
            self.now_label.config(text="Cancelling… (finishing the sentence currently being generated)")

    def open_folder(self):
        folder = os.path.dirname(self._last_path) if self._last_path else ""
        try:
            if folder and sys.platform == "win32":
                os.startfile(folder)  # noqa: S606 (Windows only)
        except Exception as exc:
            self.status_label.config(text=f"Could not open the folder: {exc}")

    # ---- closing
    def close(self):
        if self.job is not None and self.job.is_running():
            if not messagebox.askyesno("Export Audiobook", "An export is running. Cancel it and close this window?", parent=self.win):
                return
            self._closing = True
            self.cancel_export()
            return
        self._destroy()

    def shutdown(self, wait=15.0):
        """Called when Heshbil itself closes: stop the export and clean up."""
        if self.job is not None and self.job.is_running():
            self.job.request_cancel()
            self.job.wait(wait)
        self.reader._export_active = False

    def _destroy(self):
        try:
            self.win.unbind_class(self._scroll_bindtag, "<MouseWheel>")
            self.win.unbind_class(self._scroll_bindtag, "<Button-4>")
            self.win.unbind_class(self._scroll_bindtag, "<Button-5>")
        except tk.TclError:
            pass
        if self._poll_job is not None:
            try:
                self.win.after_cancel(self._poll_job)
            except Exception:
                pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self.on_closed:
            self.on_closed()
