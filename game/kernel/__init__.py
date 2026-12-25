"""Engine core of the simulation (ETS-20-E01): time, orders, state blocks, saves, randomness, ledgers, jobs, modules.

This package knows no country, good, planet, law, scenario file or window. It imports the standard library, NumPy, Numba,
msgpack and zstandard only, never another ``game`` package (``tests/test_e01_boundaries.py`` runs it with everything else
blocked). The game connects its content through the contracts here:

    modules   ModuleSpec, ModuleSet      what a content module is, its versions, what it needs, what it may write
    blocks    StateBlock, BlockSet       saved and hashed parts of the state that exist only while a module is on
    week      WeekStep, WeekPlan         the fixed order of the weekly tick and where a module's own step goes in
    orders    OrderDesk, OrderSheet      one way in for every order, of the player and of the AI
    saves     SaveKind, SaveDesk         which envelope a game is saved in and which one a file is opened by
    records   module records             the generic saved record of a new module: version, accounts, stock, data
    migrate   migrate_record             version steps of a module's record
    guard     WriteGuard                 a module's step can change only what its module declared
    catalog   Catalog                    permanent ids of definitions (goods, laws, scenarios, ...)
    packs     read_pack                  definitions from a data file, without code
    triggers  holds, date_alone          conditions as data; one that a date alone fulfils is found
    jobs      run_jobs                   independent work, committed in one fixed order
    rng, ids, canon, clock               SplitMix64, permanent numbers, canonical bytes, time measurement
"""

KERNEL_API = 1  # raised when a contract below changes in a way that an existing module must be adapted to
