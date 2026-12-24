import math
import sys
import types

# pyrekordbox imports NumPy for the waveforms of the analysis files, which
# Syncbox never reads: the app does without its 7 MB. A use that would come with
# a new version fails on a missing attribute, in the tests that write.
_numpy = types.ModuleType("numpy")
_numpy.inf = math.inf
_numpy.typing = types.ModuleType("numpy.typing")
_stand_in = {"numpy": _numpy, "numpy.typing": _numpy.typing}
sys.modules.update(_stand_in)
import pyrekordbox  # noqa: E402, F401

for _name in _stand_in:
    del sys.modules[_name]
