"""The randomized design, recomputed on the PC from the logged seed. PROPOSAL.

The ESP32 gives event k the arm at position pos of block b, where the order of block b is
ctrl_block_order(seed, b) in firmware/libraries/PvDaq/src/pv_ctrl_logic.c. This file repeats
that function bit for bit, so anyone can check from the logged seed alone that the arms in
the events file are the ones the design dictated (tests/test_ctrl_logic.py compares both).

    python -m control.design 12345 0 30 50 70 100     prints the first blocks of that design
"""
import sys

GOLDEN = 0x9E3779B9
MASK = 0xFFFFFFFF


def mix32(x):
    """lowbias32 (C. Wellons, 2018): the same integer hash as the firmware."""
    x &= MASK
    x ^= x >> 16
    x = (x * 0x7FEB352D) & MASK
    x ^= x >> 15
    x = (x * 0x846CA68B) & MASK
    x ^= x >> 16
    return x


def block_order(seed, block, n):
    """Arm indices of block `block`, in the order the firmware uses them."""
    state = mix32((seed ^ mix32((block + GOLDEN) & MASK)) & MASK)
    order = list(range(n))
    for i in range(n - 1, 0, -1):
        state = mix32((state + GOLDEN) & MASK)
        j = state % (i + 1)
        order[i], order[j] = order[j], order[i]
    return order


def sequence(seed, arms, n_events):
    """(block, position, arm duty) of the first n_events events of a design."""
    out = []
    for k in range(n_events):
        b, pos = divmod(k, len(arms))
        out.append((b, pos, arms[block_order(seed, b, len(arms))[pos]]))
    return out


def main(argv):
    seed, arms = int(argv[0]), [int(a) for a in argv[1:]] or [0, 30, 50, 70, 100]
    for b in range(4):
        print(f"block {b}: " + " ".join(f"{arms[i]:>3}" for i in block_order(seed, b, len(arms))))


if __name__ == "__main__":
    main(sys.argv[1:])
