"""Console entry point for the Chrome and Firefox native messaging host."""
import sys

from ozonparser.native_excel import main

if __name__ == "__main__":
    if sys.argv[1:] in (["--register"], ["--unregister"]):
        from ozonparser.native_install import main as configure
        raise SystemExit(configure(sys.argv[1:]))
    main()
