"""Control loop (NASIM alarm -> spray decision). PROPOSAL pending the supervisor.

    clib     the firmware's pv_ctrl_logic.c and pv_pump_logic.c compiled on the PC (ctypes)
    design   the randomized arm sequence recomputed from the logged seed
    sim      the loop in the digital twin (SYNTHETIC): python -m control.sim
    analyze  per event and per arm: python -m control.analyze [folder --real]
"""
