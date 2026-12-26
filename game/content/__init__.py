"""The parts EarthtoSpace is made of, registered with the engine core (ETS-20-E01).

``game.kernel`` knows how a game runs; the packages beside this one (economy, politics, population, space, diplomacy, history,
geo) hold the rules. Here, and only here, the two are put together: one list per kind of contract, in the order that is part of
the game's behaviour.

    blocks     which optional parts the state can carry, in the order of the state hash
    saves      which envelopes exist, in the orders that decide how a file is written and opened
    starts     which settings a new game can be started with, in the order they are switched on
    week       the weekly tick, step by step
    orders     which function handles which order
    scenarios  the scenarios a new game can be started from
    host       what the game offers to a content module: ids, week steps, permissions, ledgers
    modules    content modules in a running game; ledger, readers and module_saves are what they work with
"""
