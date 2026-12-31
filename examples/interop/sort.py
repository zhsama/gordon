"""Pass the path to a Gordan shared library as the only argument."""

from ctypes import CDLL, POINTER, byref, c_char_p, c_int64, c_size_t
from pathlib import Path
import sys

library = CDLL(str(Path(sys.argv[1]).resolve()))
sort = library.gordan_vec_sort
sort.argtypes = [POINTER(c_int64), c_size_t]
sort.restype = c_char_p
find = library.gordan_vec_binary_search
find.argtypes = [POINTER(c_int64), c_size_t, c_int64, POINTER(c_int64)]
find.restype = c_char_p

values = (c_int64 * 5)(5, -8, 12, 5, 1)
first = c_int64()
error = sort(values, len(values))
if error is None:
    error = find(values, len(values), 5, byref(first))
if error is not None:
    raise SystemExit(error.decode("utf-8", errors="replace"))
print(*values)
print(first.value)
