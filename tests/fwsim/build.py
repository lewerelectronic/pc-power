# Convert the real .ino to .cpp the same way PlatformIO does, then compile it with the host mocks.
# Needs: g++, OpenSSL headers (libssl-dev), PlatformIO (pip install platformio), git.
# ArduinoJson 7.4.2 is taken from $ARDUINOJSON_SRC, firmware/lib/ArduinoJson, or cloned into .deps/ on first run.
import subprocess, os, importlib.util
import platformio
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
INO = os.path.join(ROOT, "firmware", "PCPowerSwitch", "PCPowerSwitch.ino")

def arduinojson():
    for c in (os.environ.get("ARDUINOJSON_SRC"), os.path.join(ROOT, "firmware", "lib", "ArduinoJson", "src"),
              os.path.join(HERE, ".deps", "ArduinoJson", "src")):
        if c and os.path.exists(os.path.join(c, "ArduinoJson.h")):
            return c
    dst = os.path.join(HERE, ".deps", "ArduinoJson")
    subprocess.check_call(["git", "clone", "-q", "--depth", "1", "--branch", "v7.4.2",
                           "https://github.com/bblanchon/ArduinoJson.git", dst])
    return os.path.join(dst, "src")

spec = importlib.util.spec_from_file_location(
    "pioino", os.path.join(os.path.dirname(platformio.__file__), "builder", "tools", "pioino.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
conv = m.InoToCPPConverter(None)
conv._main_ino = INO
src = "#include <Arduino.h>\n" + '# 1 "%s"\n' % INO + open(INO, encoding="utf-8").read()
open(HERE + "/fw_in.cpp", "w", encoding="utf-8").write(src)
subprocess.check_call(["g++", "-o", HERE + "/fw_pre.cpp", "-x", "c++", "-fpreprocessed", "-dD", "-E", HERE + "/fw_in.cpp"])
c = open(HERE + "/fw_pre.cpp", encoding="utf-8").read()
c = conv._join_multiline_strings(c)
open(HERE + "/fw.cpp", "w", encoding="utf-8").write(conv.append_prototypes(c))
flags = ["-std=gnu++17", "-O1", "-g", "-Wall", "-Wno-unused-function", "-I", HERE + "/mock", "-I", arduinojson(),
         "-DUPDATE_SIGN", "-DARDUINOJSON_ENABLE_STD_STRING=1", "-DARDUINOJSON_ENABLE_STD_STREAM=1", "-DARDUINOJSON_ENABLE_PROGMEM=0"]
subprocess.check_call(["g++", *flags, "-c", HERE + "/fw.cpp", "-o", HERE + "/fw.o"])
subprocess.check_call(["g++", *flags, "-c", HERE + "/sim.cpp", "-o", HERE + "/sim.o"])
subprocess.check_call(["g++", HERE + "/fw.o", HERE + "/sim.o", "-o", HERE + "/sim", "-lcrypto"])
print("built", HERE + "/sim")
