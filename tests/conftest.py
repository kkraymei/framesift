import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# The tests check Chinese text; the default would follow the machine that runs them.
os.environ["FRAMESHIFT_LANGUAGE"] = "zh"
