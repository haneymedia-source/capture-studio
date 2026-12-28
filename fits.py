# The Start file asks each Python on this computer to run this. One that prints "fits" can run Capture Studio.
import platform
import sys
if (3, 11) <= sys.version_info[:2] <= (3, 14) and platform.machine() == "AMD64":
    print("fits")
