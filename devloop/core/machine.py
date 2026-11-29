"""The machine folder: state shared by every project on this machine (core/slots keeps its slots
there). It is $AC_MACHINE_DIR when set and not empty, else ~/.agent-control/machine, where ~ is the
user's home from the user database (pwd), never $HOME: an agent or adapter under a swapped HOME
still counts in the same folder. devloop passes the resolved folder to every child as
AC_MACHINE_DIR. Computing it creates nothing."""

import os

from .accounts import real_home

ENV = "AC_MACHINE_DIR"


def folder():
    env = os.environ.get(ENV)
    if env:
        return os.path.abspath(env)
    return os.path.join(real_home(), ".agent-control", "machine")
