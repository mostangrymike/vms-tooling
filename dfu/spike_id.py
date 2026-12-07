with open("/sys$sysdevice/mike/lynxtest/test.html", "w") as f:
    f.write("<html><head><title>TestPage</title></head><body><h1>HelloLynx</h1><p>BodyTextHere</p></body></html>\n")
print("wrote test.html")
