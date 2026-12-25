# downloadImages

Download images and videos from a camera card to one or more destinations.
macOS and Windows are supported.

## Graphical interface

Run `downloadImages --gui` to open the graphical interface. Python must include
Tkinter. Add one or more existing destination directories, choose the desired
options, and select **Start download**. The output area shows progress and
prompts; enter a response and select **Send** when prompted. Wait for the
download to finish before closing the window.

The GUI saves the tag, description, and destinations when a download is
started or the window is closed. These fields are restored the next time the GUI opens. Use
`downloadImages --gui --no-restore-state` to start with defaults for one
invocation; fields entered in that invocation are still saved. Settings are
stored in `~/Library/Application Support/downloadImages/settings.json` on
macOS and `%APPDATA%\downloadImages\settings.json` on Windows.

## Command line

Existing command-line usage is unchanged, for example:

```
downloadImages --tag "Trip" --description "Photos" /path/to/destination
```

Use `downloadImages --help` for all options. Command-line downloads do not
read or update GUI settings.
