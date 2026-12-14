"""Run the paper engine with ``python -m younit.paper``.

Same as the ``younit-paper`` command. Use this form if your antivirus blocks
``younit-paper.exe``: it starts the engine through Python, without the .exe.
"""

from younit.paper.engine import main

if __name__ == "__main__":
    raise SystemExit(main())
