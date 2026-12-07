import os

base = "/sys$sysdevice/mike/dfu"
frag = os.path.join(base, "fragtest.bin")
# chunk 1
with open(frag, "wb") as f:
    f.write(b"A" * 4096)
# filler files to occupy following blocks
for i in range(60):
    with open(os.path.join(base, "filler%03d.bin" % i), "wb") as f:
        f.write(b"F" * 4096)
# append more chunks interleaved with fillers
for round in range(4):
    with open(frag, "ab") as f:
        f.write(b"B" * 4096)
    for i in range(20):
        p = os.path.join(base, "filler%03d.bin" % (60 + round * 20 + i))
        with open(p, "wb") as f:
            f.write(b"F" * 4096)
st = os.stat(frag)
print("fragtest size", st.st_size, "blocks", getattr(st, "st_blocks", None))
# contiguous control: fresh copy via read/write
ctrl = os.path.join(base, "ctrltest.bin")
with open(frag, "rb") as f:
    data = f.read()
with open(ctrl, "wb") as f:
    f.write(data)
st2 = os.stat(ctrl)
print("ctrltest size", st2.st_size, "blocks", getattr(st2, "st_blocks", None))

# raw directory file read attempt
dirpath = "/sys$sysdevice/mike/dfu.dir"
try:
    with open(dirpath, "rb") as f:
        raw = f.read(200)
    print("dirfile bytes repr:", repr(raw[:200]))
except Exception as e:
    print("dirfile EXC:", type(e).__name__, e)
