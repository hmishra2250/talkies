# Pictures with spoken instructions

`talkies visual` makes a local HTML file with a PNG, an instruction and optional rectangle marks. Use it to explain a UI problem to a coding agent or keep a slide beside the part of a meeting that discusses it. Open the resulting file and review the picture and text before giving it to another person or an agent.

On a Mac, select a region of the screen deliberately. Escape cancels the selection.

```sh
talkies visual --capture --instruction "Move this button beside search" --output issue.html
```

To use words you already dictated, find their ID with `talkies history` and pass `--dictation` instead of `--instruction`.

```sh
talkies visual --image cropped.png --dictation 17 --mark 20,40,160,90 --output issue.html
```

Each `--mark` gives a rectangle's left, top, width and height in pixels of the original image. Repeat it to mark several areas. You can also crop or annotate a screenshot in your desktop's image editor and pass that PNG with `--image`. Other desktops use this file input.

For a saved meeting, choose its ID and the time in seconds. The packet includes complete transcript lines overlapping the next 30 seconds. It refuses a meeting whose edited words no longer have matching timed lines.

```sh
talkies visual --image slide.png --meeting 42 --at 125 --output decision.html
```

Add `--ocr` on a Mac to include text read from the picture by Apple's Vision, on this computer. The text is visible in the packet and searchable with the browser's Find command. OCR requires the installed helper or Xcode Command Line Tools to build it. A failed or empty OCR result stops the command so the output cannot imply that the picture's text was read successfully. Omit `--ocr` to keep just the picture.

The output must be a new `.html` file. It embeds the selected PNG and writes with owner-only file permissions. Existing files are preserved. Private meetings and dictations are refused, so turn off **Private** first if one belongs in a packet. The packet is an ordinary unencrypted file, and the original PNG's metadata remains part of it. Keep it somewhere appropriate for that content.

Packets stay outside Talkies history, meeting timelines, search, assistant requests, automatic deliveries and takeout. Deleting a meeting does not delete a packet you exported. Delete the packet yourself when it is no longer needed. This first workflow provides deliberate screenshot selection, rectangle marks and a timed meeting reference. It does not record a screen video, draw freehand or attach a picture inside the Talkies window.
