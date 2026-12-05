"""The machine folder: state shared by every project on this machine (core/slots keeps its slots
there). It is $KEEPDAG_MACHINE_DIR when set and not empty, else ~/.keepdag/machine (core/userdir: ~ is
the user's home from the user database (pwd), never $HOME: an agent or adapter under a swapped HOME
still counts in the same folder). devloop passes the resolved folder to every child as
KEEPDAG_MACHINE_DIR. Computing it creates nothing (userdir's one-time move of the old folder aside)."""

import os

from . import userdir

ENV = "KEEPDAG_MACHINE_DIR"


def folder():
    env = os.environ.get(ENV)
    if env:
        return os.path.abspath(env)
    return os.path.join(userdir.folder(), "machine")
