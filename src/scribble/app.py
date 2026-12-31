import math
import queue
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk

from .animation import StrokeAnimator
from .export import VIDEO_ASPECT_RATIOS, export_animation_mp4
from .fonts import FONT_NAMES
from .layout import CODE_BORDER_RADIUS, DocumentLayout, Point, TextLayout, layout_document
from .settings import AppSettings, SETTINGS_PATH, load_settings, save_settings
from .style import (
    HAND_IMAGE,
    HAND_PARK_DELAY_MS,
    HAND_PARK_MARGIN,
    HAND_PARK_STEPS,
    HAND_SCALE,
    HAND_TIP,
)


_BOARD_COLOR = "#fbfcfd"
_WINDOW_TITLE = "Scribble — Marker Board Writer"


def _rounded_rectangle_points(bounds: tuple[float, float, float, float]) -> tuple[float, ...]:
    left, top, right, bottom = bounds
    radius = min(CODE_BORDER_RADIUS, max(0.0, (right - left) / 2), max(0.0, (bottom - top) / 2))
    corners = (
        (right - radius, top + radius, -90, 0),
        (right - radius, bottom - radius, 0, 90),
        (left + radius, bottom - radius, 90, 180),
        (left + radius, top + radius, 180, 270),
    )
    points = tuple(
        (
            center_x + radius * math.cos(math.radians(start + (end - start) * step / 4)),
            center_y + radius * math.sin(math.radians(start + (end - start) * step / 4)),
        )
        for center_x, center_y, start, end in corners
        for step in range(5)
    )
    points += (points[0],)
    return tuple(coordinate for point in points for coordinate in point)


class ScribbleApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(_WINDOW_TITLE)
        self.root.minsize(680, 460)
        self.root.geometry("940x680")
        self._document_path: Path | None = None
        self._source_text = ""
        self._editor_dialog: tk.Toplevel | None = None
        self._editor_text: tk.Text | None = None
        self._editor_path: Path | None = None
        self._editor_original_text = ""
        self._settings_path = SETTINGS_PATH
        try:
            settings = load_settings(self._settings_path)
        except (OSError, UnicodeError) as error:
            messagebox.showerror(
                "Settings Error",
                f"Could not load settings from {self._settings_path}:\n{error}",
                parent=self.root,
            )
            settings = AppSettings()
        self._last_folder = Path(settings.last_folder) if settings.last_folder is not None else None
        self._show_hand_var = tk.BooleanVar(master=self.root, value=settings.show_hand)
        self._zoom_out_at_end_var = tk.BooleanVar(master=self.root, value=settings.zoom_out_at_end)
        self._extra_seconds_at_end_var = tk.IntVar(master=self.root, value=settings.extra_seconds_at_end)
        self._aspect_ratio_var = tk.StringVar(master=self.root, value=settings.aspect_ratio)
        self._font_var = tk.StringVar(master=self.root, value=settings.font)
        self._board_source_text = ""
        self._hand_present = False
        self._build_menu()
        self.root.protocol("WM_DELETE_WINDOW", self._exit_application)

        board = ttk.Frame(root, padding=12)
        board.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(
            board,
            background=_BOARD_COLOR,
            highlightthickness=1,
            highlightbackground="#d8e0e5",
        )
        self._hand_parked = False
        self._parking_after_id: str | None = None
        self._parking_step = 0
        self._parking_origin: tuple[float, float] | None = None
        self._export_events: queue.Queue[tuple[Path, str | None]] = queue.Queue()
        self._exporting = False

        scrollbar = ttk.Scrollbar(board, orient="vertical", command=self._scroll_board)
        self._scrollbar = scrollbar
        self.canvas.configure(yscrollcommand=self._scrollbar_changed)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self._glyph_items: dict[int, int] = {}
        self._code_region_items: dict[int, int] = {}
        self._tk_glyph_images: dict[int, ImageTk.PhotoImage] = {}
        self._current_layout: TextLayout | None = None
        self._current_document: DocumentLayout | None = None
        self._hand_image = self._load_hand_image()
        self._hand_item = self.canvas.create_image(0, 0, anchor="nw", image=self._hand_image, state="hidden")
        self._hint_item = self.canvas.create_text(
            0,
            0,
            text="Choose File > New to write something.",
            fill="#687985",
            font=("Segoe UI", 14),
        )
        self.animator = StrokeAnimator(
            self.root.after,
            self.root.after_cancel,
            self._draw_segment,
            self._move_hand,
            self._animation_complete,
        )
        self.root.bind_all("<Control-n>", lambda _event: self.new_document())
        self.root.bind_all("<Control-o>", lambda _event: self.load_document())
        self.root.bind_all("<Control-s>", lambda _event: self.save_document())
        self.root.bind_all("<Control-Shift-S>", lambda _event: self.save_as_document())
        self.root.bind("<Configure>", self._center_hint)
        self.canvas.bind("<Configure>", self._canvas_resized)
        self.canvas.configure(scrollregion=(0, 0, 940, 680))
        self._center_hint()
        self._export_poll_id = self.root.after(100, self._poll_export_results)

    def _build_menu(self) -> None:
        menu_bar = tk.Menu(self.root)
        self._file_menu = tk.Menu(menu_bar, tearoff=False)
        self._file_menu.add_command(label="New", accelerator="Ctrl+N", command=self.new_document)
        self._file_menu.add_command(label="Edit", command=self.edit_document)
        self._file_menu.add_command(label="Load...", accelerator="Ctrl+O", command=self.load_document)
        self._file_menu.add_command(label="Save", accelerator="Ctrl+S", command=self.save_document)
        self._file_menu.add_command(label="Save As...", accelerator="Ctrl+Shift+S", command=self.save_as_document)
        self._file_menu.add_separator()
        self._file_menu.add_command(label="Export as MP4...", command=self.export_document)
        self._export_menu_index = self._file_menu.index("end")
        self._file_menu.add_separator()
        self._file_menu.add_command(label="Exit", command=self._exit_application)
        menu_bar.add_cascade(label="File", menu=self._file_menu)
        self._settings_menu = tk.Menu(menu_bar, tearoff=False)
        self._settings_menu.add_checkbutton(
            label="Show hand?",
            variable=self._show_hand_var,
            command=self._update_hand_visibility,
        )
        self._settings_menu.add_checkbutton(
            label="Zoom out at end?",
            variable=self._zoom_out_at_end_var,
        )
        self._extra_seconds_menu = tk.Menu(self._settings_menu, tearoff=False)
        for seconds in range(10):
            self._extra_seconds_menu.add_radiobutton(
                label=str(seconds),
                variable=self._extra_seconds_at_end_var,
                value=seconds,
            )
        self._settings_menu.add_cascade(label="Extra seconds at end:", menu=self._extra_seconds_menu)
        self._aspect_ratio_menu = tk.Menu(self._settings_menu, tearoff=False)
        for aspect_ratio in VIDEO_ASPECT_RATIOS:
            self._aspect_ratio_menu.add_radiobutton(
                label=aspect_ratio,
                variable=self._aspect_ratio_var,
                value=aspect_ratio,
            )
        self._settings_menu.add_cascade(label="Video aspect ratio:", menu=self._aspect_ratio_menu)
        self._font_menu = tk.Menu(self._settings_menu, tearoff=False)
        for font_name in FONT_NAMES:
            self._font_menu.add_radiobutton(
                label=font_name,
                variable=self._font_var,
                value=font_name,
                command=self._font_changed,
            )
        self._settings_menu.add_cascade(label="Font:", menu=self._font_menu)
        menu_bar.add_cascade(label="Settings", menu=self._settings_menu)
        self.root.configure(menu=menu_bar)

    def _exit_application(self) -> None:
        settings = AppSettings(
            show_hand=self._show_hand_var.get(),
            zoom_out_at_end=self._zoom_out_at_end_var.get(),
            extra_seconds_at_end=self._extra_seconds_at_end_var.get(),
            aspect_ratio=self._aspect_ratio_var.get(),
            font=self._font_var.get(),
            last_folder=str(self._last_folder) if self._last_folder is not None else None,
        )
        try:
            save_settings(settings, self._settings_path)
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror(
                "Settings Error",
                f"Could not save settings to {self._settings_path}:\n{error}",
                parent=self.root,
            )
            return
        self.root.destroy()

    def _load_hand_image(self) -> tk.PhotoImage:
        image = tk.PhotoImage(master=self.root, file=str(HAND_IMAGE))
        return image.subsample(HAND_SCALE, HAND_SCALE)

    def _center_hint(self, _event: tk.Event | None = None) -> None:
        if not hasattr(self, "_hint_item") or self._hint_item is None:
            return
        self.canvas.coords(
            self._hint_item,
            max(20, self.canvas.winfo_width() / 2),
            max(20, self.canvas.winfo_height() / 2),
        )

    def _canvas_resized(self, _event: tk.Event | None = None) -> None:
        self._center_hint()
        self._position_parked_hand()

    def _scroll_board(self, *args: str) -> None:
        self.canvas.yview(*args)
        self._position_parked_hand()

    def _scrollbar_changed(self, first: str, last: str) -> None:
        self._scrollbar.set(first, last)
        self._position_parked_hand()

    def _update_hand_visibility(self) -> None:
        state = "normal" if self._hand_present and self._show_hand_var.get() else "hidden"
        self.canvas.itemconfigure(self._hand_item, state=state)
        if state == "normal":
            self.canvas.tag_raise(self._hand_item)

    def _font_changed(self) -> None:
        if self._board_source_text.strip():
            self.start_document(self._board_source_text)

    def new_document(self) -> None:
        self._show_document_editor("", None, "New document")

    def edit_document(self) -> None:
        dialog = self._editor_dialog
        if self._editor_text is not None and dialog is not None and dialog.winfo_exists():
            dialog.deiconify()
            dialog.lift()
            self._editor_text.focus_set()
            return

        title = f"Edit {self._document_path.name}" if self._document_path is not None else "Edit document"
        self._show_document_editor(self._source_text, self._document_path, title)

    def _show_document_editor(self, text: str, path: Path | None, title: str) -> None:
        dialog = self._editor_dialog
        if dialog is None or not dialog.winfo_exists():
            dialog = tk.Toplevel(self.root)
            dialog.transient(self.root)
            dialog.minsize(420, 260)
            dialog.columnconfigure(0, weight=1)
            dialog.rowconfigure(0, weight=1)

            text_input = tk.Text(dialog, wrap="word", width=58, height=12, undo=True)
            text_input.grid(row=0, column=0, columnspan=2, padx=12, pady=(12, 8), sticky="nsew")
            ttk.Label(
                dialog,
                text=(
                    "Markdown: *italic*, **bold**, or ***both***; escape literal markers with \\* or \\_. "
                    "Code: wrap text in [code] and [/code] to use the Myna Nerd Font. "
                    "Alignment: [left], [center], or [right] applies to following text. "
                    "Optional video cues: start a line with [pan up], [pan down], [pan left], or [pan right] to pan; "
                    "use [pause] or [pause 2] to pause for seconds."
                ),
                wraplength=480,
            ).grid(row=1, column=0, columnspan=2, padx=12, pady=(0, 8), sticky="w")
            ttk.Button(
                dialog,
                text="Write on board",
                command=lambda: self._submit_document(dialog, text_input),
            ).grid(row=2, column=0, padx=12, pady=(0, 12), sticky="e")
            ttk.Button(dialog, text="Cancel", command=self._close_document_editor).grid(
                row=2, column=1, padx=(0, 12), pady=(0, 12), sticky="e"
            )
            dialog.bind("<Control-Return>", lambda _event: self._submit_document(dialog, text_input))
            dialog.protocol("WM_DELETE_WINDOW", self._close_document_editor)
            self._editor_dialog = dialog
            self._editor_text = text_input

        assert self._editor_text is not None
        self._editor_text.delete("1.0", "end")
        self._editor_text.insert("1.0", text)
        self._editor_text.edit_modified(False)
        self._editor_path = path
        self._editor_original_text = text
        dialog.title(title)
        dialog.deiconify()
        dialog.lift()
        self._editor_text.focus_set()

    def _editor_value(self) -> str:
        if self._editor_text is None:
            return self._source_text
        if not self._editor_text.edit_modified():
            return self._editor_original_text
        return self._editor_text.get("1.0", "end-1c")

    def _close_document_editor(self) -> None:
        dialog = self._editor_dialog
        self._editor_dialog = None
        self._editor_text = None
        self._editor_path = None
        self._editor_original_text = ""
        if dialog is not None and dialog.winfo_exists():
            dialog.destroy()

    def load_document(self) -> None:
        options: dict[str, str] = {}
        initial_folder = self._existing_last_folder()
        if initial_folder is not None:
            options["initialdir"] = str(initial_folder)
        selected_path = filedialog.askopenfilename(
            parent=self.root,
            title="Load document",
            filetypes=(("Scribble documents", "*.scrib"),),
            **options,
        )
        if not selected_path:
            return
        source = Path(selected_path)
        try:
            with source.open("r", encoding="utf-8", newline="") as document_file:
                text = document_file.read()
        except (OSError, UnicodeError) as error:
            messagebox.showerror("Load failed", f"Could not load {source}:\n{error}", parent=self.root)
            return
        if source.suffix.lower() == ".scrib":
            self._remember_document_folder(source)
        self._show_document_editor(text, source, f"Edit {source.name}")

    def save_document(self) -> None:
        self._save_document(save_as=False)

    def save_as_document(self) -> None:
        self._save_document(save_as=True)

    def _save_document(self, *, save_as: bool) -> None:
        editor_is_open = self._editor_text is not None
        text = self._editor_value()
        destination = self._editor_path if editor_is_open else self._document_path
        if save_as or destination is None:
            options: dict[str, str] = {}
            if destination is not None:
                options["initialfile"] = destination.name
            initial_folder = self._existing_last_folder()
            if initial_folder is not None:
                options["initialdir"] = str(initial_folder)
            elif destination is not None:
                options["initialdir"] = str(destination.parent)
            selected_path = filedialog.asksaveasfilename(
                parent=self.root,
                title="Save document",
                defaultextension=".scrib",
                filetypes=(("Scribble documents", "*.scrib"),),
                **options,
            )
            if not selected_path:
                return
            destination = Path(selected_path)
        assert destination is not None
        if destination.suffix.lower() != ".scrib":
            destination = destination.with_suffix(".scrib")
        try:
            with destination.open("w", encoding="utf-8", newline="") as document_file:
                document_file.write(text)
        except (OSError, UnicodeError) as error:
            messagebox.showerror("Save failed", f"Could not save {destination}:\n{error}", parent=self.root)
            return

        self._remember_document_folder(destination)
        self._source_text = text
        self._document_path = destination
        if editor_is_open:
            self._editor_path = destination
            self._editor_original_text = text
            assert self._editor_text is not None
            self._editor_text.edit_modified(False)

    def _existing_last_folder(self) -> Path | None:
        if self._last_folder is not None and self._last_folder.is_dir():
            return self._last_folder
        return None

    def _remember_document_folder(self, path: Path) -> None:
        self._last_folder = path.parent.resolve()

    def _submit_document(self, dialog: tk.Toplevel, text_input: tk.Text) -> None:
        text = self._editor_value()
        self._source_text = text
        self._document_path = self._editor_path
        self.start_document(text)
        self._close_document_editor()

    def start_document(self, text: str) -> None:
        self._board_source_text = text
        self.animator.cancel()
        self._cancel_hand_parking()
        self.canvas.delete("all")
        self.canvas.yview_moveto(0)
        self._glyph_items.clear()
        self._code_region_items.clear()
        self._tk_glyph_images.clear()
        self._current_layout = None
        self._current_document = None
        self._hand_present = False
        self._hand_item = self.canvas.create_image(0, 0, anchor="nw", image=self._hand_image, state="hidden")
        self._hint_item = self.canvas.create_text(
            0,
            0,
            text="Nothing to write yet. Choose File > New to begin.",
            fill="#687985",
            font=("Segoe UI", 14),
        )
        if not text.strip():
            self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), self.canvas.winfo_height()))
            self._center_hint()
            return

        usable_width = max(220, self.canvas.winfo_width() - 190)
        document = layout_document(text, usable_width, font_name=self._font_var.get(), show_directives=True)
        layout = document.preview_with_directives or document.preview
        if not layout.glyphs:
            self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), self.canvas.winfo_height()))
            self._center_hint()
            return
        self._current_document = document
        self._write_layout(layout)

    def _write_layout(self, layout: TextLayout) -> None:
        self.canvas.delete(self._hint_item)
        self._hint_item = None
        self._current_layout = layout
        width = max(self.canvas.winfo_width(), layout.width + 180)
        height = max(self.canvas.winfo_height(), layout.height + 180)
        self.canvas.configure(scrollregion=(0, 0, width, height))
        self.animator.start(layout.strokes)

    def _draw_segment(
        self,
        stroke_index: int,
        _segment_index: int,
        _start: Point,
        _end: Point,
        progress: float,
    ) -> None:
        if self._current_layout is None:
            return

        for region_index, region in enumerate(self._current_layout.code_regions):
            if region.start_glyph_index == stroke_index and region_index not in self._code_region_items:
                self._code_region_items[region_index] = self.canvas.create_line(
                    *_rounded_rectangle_points(region.bounds),
                    fill="#000000",
                    width=1,
                    joinstyle=tk.ROUND,
                    tags=("code-border",),
                )

        glyph = self._current_layout.glyphs[stroke_index]
        crop_width = max(1, math.ceil(glyph.image.width * progress))
        image = ImageTk.PhotoImage(
            glyph.image.crop((0, 0, crop_width, glyph.image.height)),
            master=self.root,
        )
        item = self._glyph_items.get(stroke_index)
        if item is None:
            item = self.canvas.create_image(glyph.x, glyph.y, anchor="nw", image=image)
            self._glyph_items[stroke_index] = item
        else:
            self.canvas.itemconfigure(item, image=image)
        self._tk_glyph_images[stroke_index] = image

    def _move_hand(self, x: float, y: float) -> None:
        self.canvas.coords(self._hand_item, x - HAND_TIP[0], y - HAND_TIP[1])
        self._hand_present = True
        self._update_hand_visibility()

    def _animation_complete(self) -> None:
        if not self._hand_present:
            return
        self._parking_origin = tuple(self.canvas.coords(self._hand_item))
        self._parking_step = 0
        self._animate_hand_parking()

    def _cancel_hand_parking(self) -> None:
        if self._parking_after_id is not None:
            self.root.after_cancel(self._parking_after_id)
            self._parking_after_id = None
        self._parking_origin = None
        self._parking_step = 0
        self._hand_parked = False

    def _parking_target(self) -> tuple[float, float]:
        return (
            self.canvas.canvasx(self.canvas.winfo_width()) - self._hand_image.width() - HAND_PARK_MARGIN,
            self.canvas.canvasy(self.canvas.winfo_height()) - self._hand_image.height() - HAND_PARK_MARGIN,
        )

    def _animate_hand_parking(self) -> None:
        if self._parking_origin is None:
            return
        self._parking_step += 1
        progress = min(1.0, self._parking_step / HAND_PARK_STEPS)
        target_x, target_y = self._parking_target()
        start_x, start_y = self._parking_origin
        self.canvas.coords(
            self._hand_item,
            start_x + (target_x - start_x) * progress,
            start_y + (target_y - start_y) * progress,
        )
        self.canvas.tag_raise(self._hand_item)
        if self._parking_step < HAND_PARK_STEPS:
            self._parking_after_id = self.root.after(HAND_PARK_DELAY_MS, self._animate_hand_parking)
        else:
            self._parking_after_id = None
            self._parking_origin = None
            self._hand_parked = True
            self._position_parked_hand()

    def _position_parked_hand(self) -> None:
        if not self._hand_parked:
            return
        x, y = self._parking_target()
        self.canvas.coords(self._hand_item, x, y)

    def export_document(self) -> None:
        document = self._current_document
        if document is None or not document.preview.glyphs:
            messagebox.showwarning("Nothing to export", "Write some text on the board before exporting.", parent=self.root)
            return
        if self._exporting:
            return

        selected_path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Export animation",
            defaultextension=".mp4",
            filetypes=(("MPEG-4 video", "*.mp4"),),
        )
        if not selected_path:
            return
        destination = Path(selected_path)
        if destination.suffix.lower() != ".mp4":
            destination = destination.with_suffix(".mp4")

        size = (max(2, self.canvas.winfo_width()), max(2, self.canvas.winfo_height()))
        show_hand = self._show_hand_var.get()
        zoom_out_at_end = self._zoom_out_at_end_var.get()
        extra_seconds_at_end = self._extra_seconds_at_end_var.get()
        aspect_ratio = self._aspect_ratio_var.get()
        self._exporting = True
        self._file_menu.entryconfigure(self._export_menu_index, state="disabled")
        self.root.title(f"{_WINDOW_TITLE} — Exporting")

        def export_in_background() -> None:
            try:
                export_animation_mp4(
                    document,
                    size,
                    destination,
                    show_hand=show_hand,
                    zoom_out_at_end=zoom_out_at_end,
                    extra_seconds_at_end=extra_seconds_at_end,
                    aspect_ratio=aspect_ratio,
                )
            except Exception as error:
                self._export_events.put((destination, f"{type(error).__name__}: {error}"))
            else:
                self._export_events.put((destination, None))

        threading.Thread(target=export_in_background, daemon=True).start()

    def _poll_export_results(self) -> None:
        while True:
            try:
                destination, error = self._export_events.get_nowait()
            except queue.Empty:
                break
            self._exporting = False
            self.root.title(_WINDOW_TITLE)
            self._file_menu.entryconfigure(self._export_menu_index, state="normal")
            if error is None:
                messagebox.showinfo("Export complete", f"The animation was saved to:\n{destination}", parent=self.root)
            else:
                messagebox.showerror("Export failed", error, parent=self.root)
        self._export_poll_id = self.root.after(100, self._poll_export_results)


def run() -> None:
    root = tk.Tk()
    ScribbleApp(root)
    root.mainloop()