"""One maths thread per process for the whole suite.

The detectors are scored one row at a time. With the default settings LightGBM and OpenBLAS
start a thread per core for every row and then wait for each other: the suite took 8 min 46 s
of wall time with 4 workers, 4 min 37 s with one thread each, with the same results
(2026-12-22, 4-core Linux container). Set before numpy and lightgbm are imported; a value
already in the environment wins.
"""
import os

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")
