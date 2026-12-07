import os
base = "/sys$sysdevice/sys0/syscommon/gnv/x86"
hits = []
count = 0
for dirpath, _dn, filenames in os.walk(base):
    for fn in filenames:
        count += 1
        if "curs" in fn.lower() or "termcap" in fn.lower() or "terminfo" in fn.lower():
            hits.append(os.path.join(dirpath, fn))
print("gnv files scanned:", count)
for h in hits[:30]:
    print(h)
