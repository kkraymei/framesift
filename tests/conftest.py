import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# The tests check Chinese text; the default would follow the machine that runs them.
os.environ["FRAMESIFT_LANGUAGE"] = "zh"

# Tests replace parts of the scanner, which a child process would not see. test_scanprocess.py uses it.
os.environ["FRAMESIFT_SCAN_PROCESS"] = "0"
