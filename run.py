"""Launch from any current working directory, including via the Windows wrapper."""
from ozonparser.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
