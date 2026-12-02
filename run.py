"""Start Loadout: runs the HTTPS server and shows the link + pairing code.

    python run.py              # with the PC window (QR code, pairing code, approvals)
    python run.py --headless   # terminal only: prints the link and code, approve phones with y/n
"""
from loadout.__main__ import main

raise SystemExit(main())
