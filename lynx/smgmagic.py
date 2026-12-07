import os
base = "/sys$sysdevice/sys0/syscommon/sysexe"
hits = []
for n in os.listdir(base):
    ln = n.lower()
    if "socket" in ln or ("tcpip" in ln and "shr" in ln) or "ucx" in ln:
        hits.append(n)
print("hits:", hits[:25])
lib = "/sys$sysdevice/sys0/syscommon/syslib"
hits2 = [n for n in os.listdir(lib) if "socket" in n.lower() or "tcpip" in n.lower()]
print("syslib hits:", hits2[:25])
