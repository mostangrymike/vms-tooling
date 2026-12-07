import os
base = "/sys$sysdevice/mike/dfu"
print("listdir:", [n for n in os.listdir(base) if "VERTEST" in n.upper()])
for n in sorted(os.listdir(base)):
    if "VERTEST" in n.upper():
        st = os.stat(os.path.join(base, n))
        print(n, "size", st.st_size, "ino", st.st_ino)
print("glob:", __import__("glob").glob(base + "/vertest*"))
