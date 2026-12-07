import os, shutil

top = "/sys$sysdevice/mike"
for name in sorted(os.listdir(top)):
    if name.lower().startswith("ghclone"):
        p = top + "/" + name
        try:
            shutil.rmtree(p)
            print("removed", p)
        except Exception as e:
            print("FAIL", p, type(e).__name__, e)
try:
    shutil.rmtree("/sys$sysdevice/mike/gh/__pycache__")
    print("removed pycache")
except Exception as e:
    print("pycache:", type(e).__name__, e)
print("remaining gh:", [n for n in sorted(os.listdir(top)) if n.lower().startswith("ghclone")])
print("gh dir:", sorted(os.listdir(top + "/gh")))
