#!/bin/zsh
cd -- "${0:A:h}"
python3 onedrive_pal.py copy --run
print "Process ended. Logs and resumable state are in .runtime/."
read "onedrive_pal_close?Press Return to close this window."
