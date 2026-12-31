# Scribbles
![Static Badge](https://img.shields.io/badge/version-0.13.0-blue)

Scribbles is a small desktop whiteboard app that animates typed text as if a hand were writing it with a marker.

I made it for personal use, but if you stumble across it, that's cool too. I used to pay for a subscription but I got tired of paying $20 per month for something I don't use that often. (I don't mind paying for software but I'm pretty tired of everything being a subscription!)

## Requirements
* Python 3.10+
* [uv](https://docs.astral.sh/uv/)

## Installing
Clone the repo and run `uv sync` from the project directory.

Then just run it:

```shell
uv run scribble
```

You can also run `python -m scribble` with the project environment active.

## Use

Choose **File > New** (or press **Ctrl+N**), type your text, and select **Write on board**. The hand follows each character as it is revealed in the selected font; long text wraps and the board can be scrolled. When writing finishes, the marker moves to the visible board's bottom-right corner and stays there while you scroll or resize the preview window.

Use **Settings > Font:** to choose from the Google fonts "Architects Daughter", "Coming Soon", "Covered By Your Grace", "Fuzzy Bubbles", "Handlee", or "Permanent Marker". The default is "Architects Daughter"; the selected font is used in both the preview and exported videos.

Use **Settings > Show hand?** to hide or show the hand in both the board preview and exported MP4. The option is checked by default.

Use **Settings > Zoom out at end?** to control whether exported MP4s zoom out to show all messages after writing. The option is checked by default; when unchecked, the video ends on the last written view.

Use **Settings > Extra seconds at end:** to hold the final exported video view for an additional 0–9 seconds. The default is 0 seconds.

Use **Settings > Video aspect ratio:** to choose 16:9 or 4:3 for exported MP4s. The default is 16:9; the export viewport expands as needed to contain the current board without stretching or cropping it.

Settings, including the selected font and the most recently used `.scrib` folder, are loaded from `.settings` in the project directory when the app starts and saved when you exit. Load and Save dialogs open in that folder when it still exists; successful `.scrib` opens and saves update it. If the file is missing, the defaults are used and the file is created the next time you exit.

Use Markdown-style `*italic*` or `_italic_` and `**bold**` or `__bold__` in the editor; combined formatting such as `***bold italic***` is supported. Unmatched markers are written literally, and prefix a marker with a backslash (for example, `\*` or `\_`) to write it literally. The original notation is preserved when documents are saved.

Wrap text in `[code]` and `[/code]` to render it in the bundled Myna Nerd Font inside a thin, rounded black outline in both the preview and exported video. Code spans preserve Markdown and all other directives literally, including video cues, spaces and tabs; an opening `[code]` without a matching `[/code]` applies to the end of the document.

Use **File > Save** to save the input as a UTF-8 `.scrib` file; the first save asks for a filename and location. **File > Save As...** always asks for a new filename, and **File > Load...** opens an existing `.scrib` file in the text editor. After writing text on the board, choose **File > Edit** to reopen the last submitted source; canceling the editor leaves the current board unchanged. If the editor is already open, **Edit** raises it without replacing the current draft. Select **Write on board** to animate loaded text.

Choose **File > Export as MP4...** to save a replay of the writing, including the marker movement, as an H.264 MPEG-4 video. Export replays the complete document from the beginning and follows long text vertically. Starting another document cancels the current on-screen animation. Blank documents leave the board clear and cannot be exported.

Use `[left]`, `[center]`, or `[right]` to set the alignment for all following text; left alignment is the default. A cue after text has started begins a new line, and the alignment applies to wrapped lines too. Centered and right-aligned lines in exported videos use the selected video aspect ratio's viewport width. For video panning, put `[pan up]`, `[pan down]`, `[pan left]`, or `[pan right]` at the start of a line before a text block. A pan cue may also be followed by text on the same line. Pan and alignment directive text appears instantly in the live board preview in the bundled monospace font, without the handwriting animation, but is not written into the exported video.

Use `[pause]` to hold the current video frame for one second, or `[pause 2]`, `[pause 3]`, etc. for the specified number of seconds. Pause cues can appear inline or on their own line, including between sections. Pause cues are removed from the live board preview and only affect exported video; pan cues also control exported video panning, while alignment cues affect both preview and video. Ordinary bracketed text with an unrecognized or invalid cue is written as entered.