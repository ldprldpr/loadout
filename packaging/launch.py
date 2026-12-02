"""PyInstaller entry point (the package uses relative imports, so it can't be the entry script itself)."""
from loadout.__main__ import main

raise SystemExit(main())
