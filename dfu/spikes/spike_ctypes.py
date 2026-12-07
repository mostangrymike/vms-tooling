import ctypes
for libname in ("DECCRTL", "LIBRTL"):
    try:
        lib = ctypes.CDLL(libname)
    except Exception as e:
        print(libname, "LOAD EXC", type(e).__name__, str(e)[:120])
        continue
    print(libname, "loaded")
    for name in ("open", "_open", "OPEN", "stat", "sys$qio", "_sys$qio", "SYS$QIO", "sys$getfileattr"):
        try:
            fn = getattr(lib, name)
            print(" ", name, "FOUND")
        except AttributeError:
            print(" ", name, "missing")
