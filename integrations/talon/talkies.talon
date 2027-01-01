# Put your absolute executable path in a separate .talon settings file.
# These commands are available in Talon's command mode.
mode: command
-
talkies start dictation: user.talkies_control("start")
talkies finish dictation: user.talkies_control("stop")
talkies pause recording: user.talkies_control("pause")
talkies resume recording: user.talkies_control("resume")
talkies cancel recording: user.talkies_control("cancel")
talkies undo paste: user.talkies_control("undo")
talkies exact next: user.talkies_control("exact")
talkies everyday next: user.talkies_control("everyday")
talkies clear next mode: user.talkies_control("clear")
talkies next heading: user.talkies_control("next")
talkies previous heading: user.talkies_control("back")
