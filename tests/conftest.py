import os

# Tests must never download the public board list.
os.environ.setdefault("CAREEROS_AUTO_SEED", "0")
